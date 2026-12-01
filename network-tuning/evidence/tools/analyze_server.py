#!/usr/bin/env python3
"""Summarize private R02 server logs, optional Windows groups, and host counters."""

import argparse
import csv
import json
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median


TARGETS = ('CS', 'YT', 'TW')
TESTS = {
    'idle_rtt', 'idle_small', 'single_down', 'parallel_down', 'single_up',
    'parallel_up', 'pacing_down', 'own_load_down', 'own_load_up',
}
UNLIMITED = (2**32 - 1, 2**64 - 1)
TCP_COUNTERS = ('bytes_sent', 'bytes_retrans', 'bytes_acked', 'bytes_received',
                'busy_us', 'rwnd_limited_us', 'sndbuf_limited_us')
NIC_COUNTERS = ('rx_bytes', 'tx_bytes', 'rx_dropped', 'tx_dropped', 'rx_errors',
                'tx_errors', 'rx_missed_errors')
QDISC_COUNTERS = ('bytes', 'packets', 'drops', 'requeues', 'overlimits')
QDISC_KINDS = ('fq', 'fq_codel', 'mq', 'noqueue', 'pfifo_fast', 'cake', 'htb')


def timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return result if result.tzinfo is not None else None


def number(value):
    if type(value) in (float, int) and math.isfinite(value):
        return value
    return None


def integer(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def real(value):
    try:
        return number(float(value))
    except (TypeError, ValueError):
        return None


def describe(values):
    items = sorted(value for value in values if value is not None)
    if not items:
        return {'n': 0}
    return {
        'n': len(items), 'min': round(items[0], 6),
        'median': round(median(items), 6), 'p90': round(items[math.ceil(len(items) * .9) - 1], 6),
        'max': round(items[-1], 6),
    }


def divide(part, whole, scale=1):
    if part is None or whole is None or whole <= 0:
        return None
    return round(scale * part / whole, 6)


def counter_delta(before, after, key):
    a, b = number(before.get(key)), number(after.get(key))
    return b - a if a is not None and b is not None and b >= a else None


def counters(before, after, keys):
    return {key: counter_delta(before, after, key) for key in keys}


def jsonl(path):
    rows = []
    skipped = 0
    with Path(path).open(encoding='utf-8-sig') as stream:
        for line in stream:
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except ValueError:
                skipped += 1
                continue
            if not isinstance(item, dict) or timestamp(item.get('utc')) is None:
                skipped += 1
                continue
            item['_when'] = timestamp(item['utc'])
            rows.append(item)
    return rows, skipped


def bounds(begin, end):
    return {'start_utc': begin.isoformat(), 'end_utc': end.isoformat(),
            'span_seconds': round((end - begin).total_seconds(), 6)}


def pacing_valid(cap, pacing):
    return pacing in UNLIMITED if cap == 0 else pacing == cap * 125000


def readback(cap, raw):
    if cap == 0 and raw in UNLIMITED:
        return 'unbounded'
    return raw


@dataclass
class Connection:
    start: dict
    samples: list = field(default_factory=list)
    end: dict = field(default_factory=dict)
    group: tuple = ()
    match_status: str = 'not_requested'
    concurrent: bool = False

    def info(self, event):
        fields = event.get('tcp_info')
        return fields if isinstance(fields, dict) else {}

    def checks(self, expected_cc):
        control = self.start
        end = self.end
        size = control.get('requested_bytes')
        mode = control.get('mode')
        cap = control.get('cap_mbps')
        cc = control.get('cc')
        initial, final = self.info(control), self.info(end)
        acked = counter_delta(initial, final, 'bytes_acked')
        kernel_pacer = final.get('max_pacing_rate_Bps')
        checks = {
            'end_complete': end.get('outcome') == 'complete',
            'exact_bytes': type(size) is int and end.get('transferred_bytes') == size,
            'tcp_payload_acked': (acked >= size if acked is not None and type(size) is int and mode == 'down' else None),
            'cc_expected': cc in ('bbr', 'cubic') and cc == expected_cc and end.get('cc') == cc,
            'pacing_readback': type(cap) is int and cap in (0, 2, 5, 10) and
                               pacing_valid(cap, control.get('pacing_Bps')) and
                               end.get('pacing_Bps') == control.get('pacing_Bps'),
            'tcp_info_pacing': pacing_valid(cap, kernel_pacer) if type(cap) is int and kernel_pacer is not None else None,
        }
        return checks

    def is_valid_data(self, expected_cc):
        return self.start.get('mode') in ('down', 'up') and False not in self.checks(expected_cc).values()


def parse_runs(rows):
    runs = []
    current = None
    for event in rows:
        name = event.get('event')
        if name == 'ready' or current is None:
            current = {'ready': event if name == 'ready' else {}, 'connections': {}, 'finish': {}, 'unpaired': 0}
            runs.append(current)
        if name == 'finish':
            current['finish'] = event
            continue
        key = event.get('id')
        if type(key) is not int or name not in ('start', 'sample', 'end'):
            continue
        if name == 'start' and key not in current['connections']:
            current['connections'][key] = Connection(event)
            continue
        conn = current['connections'].get(key)
        if conn is None or name == 'start' or conn.end or event['_when'] < conn.start['_when']:
            current['unpaired'] += 1
        elif name == 'sample':
            conn.samples.append(event)
        else:
            conn.end = event
    return runs


@dataclass
class WindowsGroup:
    key: tuple
    data: list = field(default_factory=list)
    probes: list = field(default_factory=list)

    @property
    def signature(self):
        sample = self.data[0]
        return self.key[0], sample['mode'], sample['size'], sample['cap']

    @property
    def window(self):
        return min(row['start'] for row in self.data), max(row['end'] for row in self.data)

    def report(self):
        _, test, repetition, begin = self.key
        rates = {row['mbps'] for row in self.data if row['mbps'] is not None}
        okay = [row for row in self.data if row['ok']]
        return {
            'test': test, 'repetition': repetition, 'group_start_utc': begin.isoformat(),
            'window': bounds(*self.window), 'data_streams': len(self.data),
            'valid_client_streams': len(okay), 'group_mbps': next(iter(rates)) if len(rates) == 1 else None,
            'idle_ping_rtt_ms': describe(value for value, overlap in self.probes if not overlap),
            'overlap_ping_rtt_ms': describe(value for value, overlap in self.probes if overlap),
        }


def windows_groups(path, offset):
    if not path:
        return {}
    groups = {}
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            target, test = row.get('endpoint'), row.get('test')
            repetition = integer(row.get('repetition'))
            group_start = timestamp(row.get('group_start_utc'))
            if target not in TARGETS or test not in TESTS or repetition is None or group_start is None:
                continue
            key = target, test, repetition, group_start + offset
            group = groups.setdefault(key, WindowsGroup(key))
            mode = row.get('operation')
            if mode == 'ping' and row.get('ping_number') and row.get('result') == 'ok':
                value = real(row.get('ping_rtt_ms'))
                overlap = (row.get('ping_overlaps_payload') or '').strip().lower()
                if overlap in ('true', 'false') and value is not None:
                    group.probes.append((value, overlap == 'true'))
            if mode not in ('down', 'up'):
                continue
            start, end = timestamp(row.get('start_utc')), timestamp(row.get('end_utc'))
            size, cap = integer(row.get('bytes_expected')), integer(row.get('requested_pacing_mbps'))
            if start is None or end is None or end < start or size is None or cap not in (0, 2, 5, 10):
                continue
            cc = row.get('expected_cc')
            ok = (row.get('result') == 'ok' and integer(row.get('bytes_observed')) == size and
                  cc in ('bbr', 'cubic') and row.get('observed_cc') == cc and
                  pacing_valid(cap, integer(row.get('observed_pacing_bytes_s'))))
            group.data.append({'start': start + offset, 'end': end + offset, 'mode': mode, 'size': size,
                               'cap': cap, 'ok': ok, 'mbps': real(row.get('group_mbps'))})
    return {key: group for key, group in groups.items() if group.data}


def associate(conn, target, groups, slack):
    if conn.start.get('source') != 0:
        conn.match_status = 'reference_source'
        return
    if not conn.end:
        conn.match_status = 'server_end_missing'
        return
    start, end = conn.start['_when'], conn.end['_when']
    signature = target, conn.start.get('mode'), conn.start.get('requested_bytes'), conn.start.get('cap_mbps')
    strict, nearby = [], []
    for group in groups.values():
        if group.signature != signature:
            continue
        begin, finish = group.window
        if begin <= start <= finish and end >= begin:
            strict.append(group.key)
        elif begin - slack <= start <= finish + slack and end >= begin - slack:
            nearby.append(group.key)
    choices = strict or nearby
    if len(choices) == 1:
        conn.group = choices[0]
        conn.match_status = 'matched' if strict else 'matched_with_slack'
    else:
        conn.match_status = 'ambiguous' if choices else 'no_matching_group'


def tx_metrics(connections, point):
    """Summarize instantaneous values per socket, and counters once per socket."""
    values = defaultdict(list)
    coverage = Counter()
    retransmitted = sent = 0
    for conn in connections:
        rows = conn.samples if point == 'in_transfer' else [conn.end]
        infos = [conn.info(row) for row in rows if conn.info(row)]
        if not infos:
            continue
        coverage['connections'] += 1
        coverage['snapshots'] += len(infos)
        for key, source, factor in (
                ('rtt_ms', 'rtt_us', .001), ('min_rtt_ms', 'min_rtt_us', .001),
                ('snd_cwnd_segments', 'snd_cwnd', 1), ('delivery_mbps', 'delivery_rate_Bps', .000008),
                ('pacing_mbps', 'pacing_rate_Bps', .000008)):
            observed = [item[source] * factor for item in infos if number(item.get(source)) is not None and
                        item[source] > 0 and item[source] not in UNLIMITED and
                        (source != 'min_rtt_us' or item[source] != 2**32 - 1)]
            if observed:
                values[key].append(median(observed))
        flags = [item['app_limited'] for item in infos if type(item.get('app_limited')) is bool]
        if flags:
            values['app_limited_pct_of_snapshots'].append(100 * sum(flags) / len(flags))
        delta = counters(conn.info(conn.start), infos[-1], TCP_COUNTERS)
        tx, retrans = delta['bytes_sent'], delta['bytes_retrans']
        if tx is not None and retrans is not None and tx > 0:
            sent += tx
            retransmitted += retrans
            coverage['retransmission_denominators'] += 1
            values['retransmitted_pct_per_connection'].append(100 * retrans / tx)
        for key in ('busy', 'rwnd_limited', 'sndbuf_limited'):
            delta_us = delta[key + '_us']
            if delta_us is not None:
                values[key + '_ms'].append(delta_us / 1000)
            if key != 'busy':
                values[key + '_pct_of_busy'].append(divide(delta_us, delta['busy_us'], 100))
    return {
        'connections_with_info': coverage['connections'], 'snapshots': coverage['snapshots'],
        'connections_with_retrans_denominator': coverage['retransmission_denominators'],
        'tcp_sent_bytes': sent if coverage['retransmission_denominators'] else None,
        'tcp_retransmitted_bytes': retransmitted if coverage['retransmission_denominators'] else None,
        'retransmitted_pct_of_sent': divide(retransmitted, sent, 100),
        **{key: describe(observed) for key, observed in sorted(values.items())},
    }


def summarize_data(connections):
    start, end = min(c.start['_when'] for c in connections), max(c.end['_when'] for c in connections)
    elapsed = [number(c.end.get('elapsed_ms')) for c in connections]
    return {
        'connections': len(connections), 'window': bounds(start, end),
        'payload_bytes': sum(c.end['transferred_bytes'] for c in connections),
        'server_completion_ms': describe(elapsed),
        'server_completion_mbps': describe(divide(c.end['transferred_bytes'], ms, .008)
                                           for c, ms in zip(connections, elapsed)),
        'observed_pacing_readback': list(dict.fromkeys(
            readback(c.start['cap_mbps'], c.start['pacing_Bps']) for c in connections)),
        'in_transfer': tx_metrics(connections, 'in_transfer'), 'end': tx_metrics(connections, 'end'),
    }


def source_name(target, index):
    if index == 0:
        return 'Windows'
    if target == 'YT' and index in (1, 2):
        return 'TW reference' if index == 1 else 'CS reference'
    return 'Other configured source'


def run_report(run, target, run_number, groups, matching, slack):
    ready, finished = run['ready'], run['finish']
    cc = ready.get('cc', 'bbr')
    if cc not in ('bbr', 'cubic'):
        cc = 'unknown'
    connections = list(run['connections'].values())
    data = [conn for conn in connections if conn.start.get('mode') in ('up', 'down')]
    exact = [conn for conn in data if conn.is_valid_data(cc)]
    by_condition = defaultdict(list)
    by_windows = defaultdict(list)
    for conn in exact:
        source = conn.start.get('source')
        conn.concurrent = any(other is not conn and other.start.get('source') == source and
                              other.start['_when'] < conn.end['_when'] and other.end['_when'] > conn.start['_when']
                              for other in data if other.end)
        key = source_name(target, source), conn.start['mode'], conn.start['requested_bytes'], conn.start['cap_mbps'], conn.concurrent
        by_condition[key].append(conn)
    if matching:
        for conn in data:
            associate(conn, target, groups, slack)
        for conn in exact:
            if conn.group:
                by_windows[conn.group].append(conn)
    checks = [conn.checks(cc) for conn in data]
    issues = {key: sum(row[key] is False for row in checks) for key in checks[0]} if checks else {}
    unavailable = {key: sum(row[key] is None for row in checks) for key in checks[0]} if checks else {}
    windows_stats = {'match_status': dict(sorted(Counter(conn.match_status for conn in data).items())),
                     'matched_data_connections': sum(bool(conn.group) for conn in data),
                     'valid_matched_data_connections': sum(len(bucket) for bucket in by_windows.values())}
    windows_workloads = []
    for key, bucket in sorted(by_windows.items()):
        summary = summarize_data(bucket)
        client = groups[key].report()
        _, mode, size, cap = groups[key].signature
        windows_workloads.append({'mode': mode, 'bytes_per_connection': size, 'cap_mbps': cap,
                                  'client': client, 'server': summary,
                                  'matching_counts_agree': client['valid_client_streams'] == summary['connections']})
    windows_stats['workloads'] = windows_workloads
    conditions = [{'source': source, 'mode': mode, 'bytes_per_connection': size, 'cap_mbps': cap,
                   'overlaps_another_data_connection': concurrent, **summarize_data(bucket)}
                  for (source, mode, size, cap, concurrent), bucket in sorted(by_condition.items())]
    activity = None
    windows_data = [conn for conn in data if conn.start.get('source') == 0 and conn.end]
    if windows_data:
        activity = (min(c.start['_when'] for c in windows_data), max(c.end['_when'] for c in windows_data))
    pings = [conn for conn in connections if conn.start.get('mode') == 'ping']
    report = {
        'target': target, 'run': run_number, 'cc': cc,
        'ready_utc': ready['_when'].isoformat() if ready else None,
        'finish_utc': finished['_when'].isoformat() if finished else None,
        'all_data_connections': len(data), 'valid_data_connections': len(exact),
        'data_check_failures': issues, 'data_checks_unavailable': unavailable,
        'unpaired_log_events': run['unpaired'],
        'ping_connections': len(pings),
        'successful_ping_probes': sum(integer(c.end.get('probes')) or 0 for c in pings
                                      if c.end.get('outcome') == 'complete'),
        'listener_reserved_bytes': number(finished.get('reserved_bytes')),
        'windows': windows_stats if matching else None, 'conditions': conditions,
    }
    return report, activity


def windows_pacing_pairs(reports):
    experiments = []
    for report in reports:
        if report['target'] != 'YT' or not report['windows']:
            continue
        rounds = defaultdict(lambda: defaultdict(list))
        for workload in report['windows']['workloads']:
            client = workload['client']
            if (client['test'] == 'pacing_down' and workload['matching_counts_agree'] and
                    client['valid_client_streams'] == client['data_streams']):
                key = client['repetition'], workload['bytes_per_connection']
                rounds[key][workload['cap_mbps']].append(workload)
        for (rep, size), caps in sorted(rounds.items()):
            if len(caps[0]) != 1:
                continue
            baseline = caps[0][0]
            for cap, candidates in sorted(caps.items()):
                if not cap or len(candidates) != 1:
                    continue
                candidate = candidates[0]
                base_mbps, candidate_mbps = baseline['client']['group_mbps'], candidate['client']['group_mbps']
                experiments.append({
                    'run': report['run'], 'repetition': rep, 'bytes_per_connection': size, 'cap_mbps': cap,
                    'uncapped': baseline['server'], 'capped': candidate['server'],
                    'uncapped_windows': baseline['client'], 'capped_windows': candidate['client'],
                    'client_mbps_delta': round(candidate_mbps - base_mbps, 6)
                    if base_mbps is not None and candidate_mbps is not None else None,
                })
    return experiments


def server_pacing_comparisons(reports):
    comparisons = []
    for report in reports:
        if report['target'] != 'YT':
            continue
        grouped = defaultdict(dict)
        for condition in report['conditions']:
            if condition['mode'] == 'down':
                key = (condition['source'], condition['bytes_per_connection'],
                       condition['overlaps_another_data_connection'])
                grouped[key][condition['cap_mbps']] = condition
        for (source, size, concurrent), caps in sorted(grouped.items()):
            if 0 not in caps:
                continue
            for cap, values in sorted(caps.items()):
                if not cap:
                    continue
                comparison = {'run': report['run'], 'source': source, 'bytes_per_connection': size,
                              'overlaps_another_data_connection': concurrent, 'cap_mbps': cap}
                for label, condition in (('uncapped', caps[0]), ('capped', values)):
                    comparison[label] = {
                        'connections': condition['connections'], 'window': condition['window'],
                        'server_completion_mbps': condition['server_completion_mbps'],
                        'retransmitted_pct_of_sent': condition['end']['retransmitted_pct_of_sent'],
                    }
                comparisons.append(comparison)
    return comparisons


def collect_delta(pairs, names):
    report = {}
    for key in names:
        values = [counter_delta(before, after, key) for before, after in pairs]
        usable = [value for value in values if value is not None]
        report[key] = {'delta': sum(usable) if usable else None, 'observed_intervals': len(usable),
                       'missing_or_reset_intervals': len(pairs) - len(usable)}
    return report


def cpu_summary(pairs):
    intervals = []
    for before, after in pairs:
        a, b = before.get('cpu_jiffies'), after.get('cpu_jiffies')
        if not isinstance(a, list) or not isinstance(b, list) or min(len(a), len(b)) < 8:
            continue
        if any(type(value) is not int for value in a[:8] + b[:8]):
            continue
        delta = [y - x for x, y in zip(a[:8], b[:8])]
        if min(delta) >= 0 and sum(delta) > 0:
            total = sum(delta)
            busy = sum(delta[i] for i in (0, 1, 2, 5, 6))
            intervals.append((total, busy, delta[7], delta[4]))
    total = sum(row[0] for row in intervals)
    return {
        'observed_intervals': len(intervals), 'missing_or_reset_intervals': len(pairs) - len(intervals),
        'busy_pct': divide(sum(row[1] for row in intervals), total, 100),
        'steal_pct': divide(sum(row[2] for row in intervals), total, 100),
        'iowait_pct': divide(sum(row[3] for row in intervals), total, 100),
        'busy_pct_by_interval': describe(divide(row[1], row[0], 100) for row in intervals),
        'steal_pct_by_interval': describe(divide(row[2], row[0], 100) for row in intervals),
    }


def qdisc_at(row):
    qdiscs = row.get('qdisc')
    if not isinstance(qdiscs, list):
        return {}
    return {(item.get('kind'), item.get('handle')): item for item in qdiscs if isinstance(item, dict) and
            isinstance(item.get('kind'), str) and isinstance(item.get('handle'), str)}


def qdisc_summary(points):
    series = [qdisc_at(row) for row in points]
    keys = sorted({key for snapshot in series for key in snapshot})
    summary = []
    for key in keys:
        def usable(before, after):
            if key not in before or key not in after:
                return {}, {}
            prior, latter = before[key], after[key]
            if any(number(prior.get(name)) is not None and number(latter.get(name)) is not None and
                   latter[name] < prior[name] for name in QDISC_COUNTERS):
                return {}, {}
            return prior, latter
        summary.append({
            'kind': key[0] if key[0] in QDISC_KINDS else 'other',
            'deltas': collect_delta([usable(a, b) for a, b in zip(series, series[1:])], QDISC_COUNTERS),
            'backlog': describe(number(row[key].get('backlog')) for row in series if key in row),
        })
    return summary


def resource_window(rows, requested=None):
    if not rows:
        return None
    if requested:
        start, end = requested
        if start > rows[-1]['_when'] or end < rows[0]['_when']:
            return {'requested': bounds(start, end), 'coverage': 'none'}
        first = max((i for i, row in enumerate(rows) if row['_when'] <= start), default=0)
        last = next((i for i, row in enumerate(rows) if row['_when'] >= end), len(rows) - 1)
        available = rows[first:last + 1]
    else:
        available = rows
    begin, finish = available[0]['_when'], available[-1]['_when']
    report = {'actual': bounds(begin, finish), 'samples': len(available)}
    if requested:
        report['requested'] = bounds(start, end)
        report['coverage'] = 'bracketed' if begin <= start <= end <= finish and len(available) > 1 else 'partial'
    raw = list(zip(available, available[1:]))
    report['largest_sample_gap_seconds'] = max(((b['_when'] - a['_when']).total_seconds() for a, b in raw), default=None)
    report['cpu'] = cpu_summary(raw)
    nic_pairs = [(a.get('nic') or {}, b.get('nic') or {}) for a, b in raw]
    report['nic_deltas'] = collect_delta(nic_pairs, NIC_COUNTERS)
    report['qdisc'] = qdisc_summary(available)
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--measure', action='append', default=[], metavar='TARGET=JSONL')
    cli.add_argument('--resources', nargs='+', action='extend', default=[], metavar='JSONL')
    cli.add_argument('--windows', metavar='CSV')
    cli.add_argument('--match-slack', type=float, default=2, metavar='SECONDS')
    cli.add_argument('--windows-clock-offset', type=float, default=0, metavar='SECONDS',
                     help='seconds to add to Windows UTC values for matching')
    args = cli.parse_args()
    if not args.measure and not args.resources:
        cli.error('provide at least one --measure or --resources file')
    if not 0 <= args.match_slack <= 30 or not -1800 <= args.windows_clock_offset <= 1800:
        cli.error('matching slack or clock offset is outside its allowed range')
    offset = timedelta(seconds=args.windows_clock_offset)
    slack = timedelta(seconds=args.match_slack)
    groups = windows_groups(args.windows, offset)
    run_reports = []
    activity = defaultdict(list)
    run_numbers = Counter()
    skipped = Counter()
    for specification in args.measure:
        target, sep, path = specification.partition('=')
        if target not in TARGETS or not sep or not path:
            cli.error('--measure requires a known target label and path')
        rows, invalid = jsonl(path)
        skipped['measure'] += invalid
        for run in parse_runs(rows):
            run_numbers[target] += 1
            report, window = run_report(run, target, run_numbers[target], groups, bool(args.windows), slack)
            run_reports.append(report)
            if window:
                activity[target].append(window)
    resources = defaultdict(dict)
    for path in args.resources:
        rows, invalid = jsonl(path)
        skipped['resources'] += invalid
        for row in rows:
            target = row.get('target')
            if target in TARGETS:
                resources[target][row['_when']] = row
            else:
                skipped['resources'] += 1
    resource_report = {}
    for target, by_time in sorted(resources.items()):
        ordered = [by_time[when] for when in sorted(by_time)]
        resource_report[target] = {'capture': resource_window(ordered),
                                   'server_observed_windows_activity': [resource_window(ordered, window)
                                                                         for window in activity[target]]}
        client_windows = [group.window for group in groups.values() if group.key[0] == target]
        if client_windows:
            window = (min(w[0] for w in client_windows), max(w[1] for w in client_windows))
            resource_report[target]['client_activity'] = resource_window(ordered, window)
    report = {
        'methods': {
            'windows_matching': 'Group-level match by target, direction, requested bytes, paced rate, source and UTC; ambiguous links omitted.',
            'windows_clock_offset_seconds': args.windows_clock_offset,
            'windows_match_slack_seconds': args.match_slack,
            'server_pacing_comparisons': 'Pooled observations by run, source, payload size and socket overlap; Windows pairs retain exact workload repetitions.',
            'tcp_info': 'Instantaneous values summarize each socket first. Cumulative counters are last snapshot minus start and weighted once per socket.',
            'retransmission_scope': 'Server transmission only; for uploads this principally measures control bytes.',
            'resource_scope': 'Whole-host counters. Active windows use actual bracketing samples and may include background work.',
            'cpu_busy': 'User, nice, system, IRQ and softirq jiffies divided by all eight reported CPU-state jiffy deltas.',
        },
        'skipped_invalid_jsonl_rows': dict(skipped), 'runs': run_reports,
        'yt_windows_pacing_pairs': windows_pacing_pairs(run_reports),
        'yt_server_pacing_comparisons': server_pacing_comparisons(run_reports),
        'resources': resource_report,
    }
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
