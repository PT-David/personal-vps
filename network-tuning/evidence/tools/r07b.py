#!/usr/bin/env python3
"""Recompute R07-B mixed-load evidence from the Windows ZIP and TW JSONL."""

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import io
import json
import math
from pathlib import Path
import re
from statistics import median
from zipfile import ZipFile


NANO = 1_000_000_000
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
ISO = re.compile(r'([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]{1,9}))?(Z|[+-][0-9]{2}:[0-9]{2})')
FIXED_GROUPS = {'down': ('download',), 'up': ('upload',), 'up_small': ('upload',), 'mixed': ('upload', 'download')}
WINDOWS_CSV = ('requests.csv', 'groups.csv', 'series.csv', 'routes.csv', 'preflight.csv')


def stamp(value):
    match = ISO.fullmatch(value) if isinstance(value, str) else None
    if not match:
        return None
    whole, fraction, zone = match.groups()
    try:
        elapsed = datetime.fromisoformat(whole + zone.replace('Z', '+00:00')) - EPOCH
    except ValueError:
        return None
    return (elapsed.days * 86400 + elapsed.seconds) * NANO + int((fraction or '').ljust(9, '0'))


def number(value):
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if math.isfinite(parsed) and parsed >= 0 else None


def integer(value):
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return int(value) if isinstance(value, str) and re.fullmatch(r'[0-9]{1,16}', value) else None


def window(row, first='start_utc', last='end_utc', offset=0):
    start, end = stamp(row.get(first)), stamp(row.get(last))
    return (start + offset, end + offset) if start is not None and end is not None and start < end else None


def intersection(a, b):
    return max(a[0], b[0]), min(a[1], b[1])


def width(span):
    return max(0, span[1] - span[0]) if span else 0


def contains(outer, inner):
    return outer[0] <= inner[0] < inner[1] <= outer[1]


def mbps(byte_count, seconds):
    return round(byte_count * 8 / seconds / 1e6, 6) if byte_count is not None and seconds and seconds > 0 else None


def stats(values):
    known = [value for value in values if value is not None]
    if not known:
        return {'n': 0}
    return {'n': len(known), 'min': min(known), 'median': median(known), 'max': max(known)}


@dataclass(frozen=True)
class Progress:
    start: int
    end: int
    amount: int
    cumulative: int | None = None

    @property
    def span(self):
        return self.start, self.end


def merge(spans):
    output = []
    for begin, end in sorted(spans):
        if begin >= end:
            continue
        if output and begin <= output[-1][1]:
            output[-1] = output[-1][0], max(output[-1][1], end)
        else:
            output.append((begin, end))
    return output


def window_evidence(samples, scope):
    touched = [sample for sample in samples if scope and width(intersection(sample.span, scope))]
    positive = [sample for sample in touched if sample.amount > 0]
    bounded = [sample for sample in positive if contains(scope, sample.span)]
    return {
        'sample_rows_touching': len(touched), 'positive_rows_touching': len(positive),
        'positive_rows_wholly_inside': len(bounded), 'bytes_wholly_inside': sum(item.amount for item in bounded),
    }


def overlap_evidence(upload, download, scope):
    def positive_spans(samples):
        return merge(intersection(item.span, scope) for item in samples if scope and item.amount)

    left, right = positive_spans(upload), positive_spans(download)
    shared = merge(intersection(a, b) for a in left for b in right)
    seconds = sum(width(span) for span in shared) / NANO

    def direction(samples):
        positive = [item for item in samples if item.amount]
        touched = [item for item in positive if any(width(intersection(span, item.span)) for span in shared)]
        whole = [item for item in touched if any(contains(span, item.span) for span in shared)]
        byte_count = sum(item.amount for item in whole)
        return {'positive_sample_rows_touching_scope': sum(bool(scope and width(intersection(scope, item.span))) for item in positive),
                'bytes_wholly_in_overlap': byte_count,
                'bytes_in_overlapping_samples': sum(item.amount for item in touched),
                'rate_lower_bound_mbps': mbps(byte_count, seconds) if whole else None}

    def whole_sample_seconds(samples):
        return {item.start // NANO for item in samples if scope and item.amount and contains(scope, item.span)
                and item.start // NANO == (item.end - 1) // NANO}

    if scope is None:
        support = 'shared_process_window_unavailable'
    elif not width(scope):
        support = 'no_shared_process_time'
    elif not left or not right:
        support = 'missing_positive_samples_for_one_or_both_directions'
    elif shared:
        support = 'overlapping_positive_observation_spans'
    else:
        support = 'disjoint_positive_observation_spans'
    return {
        'sample_support': support,
        'scope_s': width(scope) / NANO if scope else None,
        'positive_span_overlap_s': seconds,
        'fully_covered_whole_utc_seconds': sum(max(0, end // NANO - (begin + NANO - 1) // NANO) for begin, end in shared),
        'whole_utc_seconds_with_both_samples_inside': len(whole_sample_seconds(upload) & whole_sample_seconds(download)),
        'upload': direction(upload), 'download': direction(download),
    }


def read_windows(path):
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or any('/' in name or '\\' in name for name in names):
            raise ValueError('Unexpected Windows archive paths.')
        if any(member.file_size > 7_000_000 for member in archive.infolist()) or archive.testzip():
            raise ValueError('Damaged or oversized Windows archive.')
        manifest = json.loads(archive.read('run.json').decode('utf-8-sig'))
        tables = {}
        for name in WINDOWS_CSV:
            if name not in names:
                continue
            reader = csv.DictReader(io.StringIO(archive.read(name).decode('utf-8-sig'), newline=''), strict=True)
            rows = list(reader)
            if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames) or any(
                None in row or None in row.values() for row in rows
            ):
                raise ValueError(f'Invalid Windows table {name}.')
            tables[name] = rows
    return manifest, tables


def read_target(path):
    rows, invalid = [], 0
    if path.is_file():
        with path.open(encoding='utf-8-sig') as source:
            for line in source:
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    row = None
                if isinstance(row, dict):
                    rows.append(row)
                else:
                    invalid += 1
    return rows, invalid


def unique_trials(rows):
    trials, counts = {}, Counter(row['trial'] for row in rows if row.get('trial'))
    for row in rows:
        trial = row.get('trial')
        if trial and counts[trial] == 1:
            trials[trial] = row
    return trials, sorted(trial for trial, count in counts.items() if count > 1)


def progress_rows(rows, source, offset=0):
    groups = defaultdict(list)
    issues = Counter()
    for row in rows:
        if source == 'upload':
            if row.get('kind') != 'upload_progress':
                continue
            previous, current, cumulative = 'previous_utc', 'utc', 'received_bytes'
        else:
            if row.get('direction') != 'download':
                continue
            previous, current, cumulative = 'from_utc', 'utc', 'bytes_after'
        scope = window(row, previous, current, offset)
        delta, total = integer(row.get('delta_bytes')), integer(row.get(cumulative))
        before = integer(row.get('bytes_before'))
        maximum = integer(row.get('requested_bytes'))
        trial = row.get('trial')
        if (not trial or not scope or delta is None or total is None or delta > total
                or (maximum is not None and total > maximum) or (before is not None and total - before != delta)):
            issues['invalid'] += 1
            continue
        groups[trial].append(Progress(*scope, delta, total))
    accepted = {}
    for trial, values in groups.items():
        previous = None
        accepted[trial] = kept = []
        for item in sorted(values, key=lambda item: item.span):
            if item == previous:
                issues['duplicate'] += 1
                continue
            if previous and (item.start < previous.end or item.cumulative - item.amount < previous.cumulative):
                issues['overlapping_or_regressing'] += 1
                continue
            kept.append(item)
            previous = item
    return accepted, dict(issues)


def bulk_report(row, target, upload, download):
    direction, trial = row['direction'], row['trial']
    requested = integer(row.get('requested_bytes'))
    target_scope = bool(requested and target and target.get('kind') == direction and integer(target.get('requested_bytes')) == requested)
    target_bytes = integer(target.get('received_bytes' if direction == 'upload' else 'transferred_bytes')) if target_scope else None
    windows_bytes = integer(row.get('windows_received_bytes'))
    destination_bytes = target_bytes if direction == 'upload' else windows_bytes if row.get('http') == '200' else None
    upload_receipt = direction != 'upload' or (
        destination_bytes is not None and str(row.get('receipt_trial_matches')).lower() == 'true'
        and integer(row.get('server_received_bytes')) == destination_bytes
    )
    checks = {
        'windows_not_complete': row.get('status') != 'ok',
        'target_scope_unconfirmed': not target_scope,
        'target_not_complete': target_scope and target.get('outcome') != 'complete',
        'exact_object_bytes_unconfirmed': requested is None or target_bytes != requested or destination_bytes != requested,
        'upload_receipt_unconfirmed': not upload_receipt,
    }
    issues = [key for key, present in checks.items() if present]
    complete = not issues
    elapsed = number(row.get('total_s'))
    observed_mbps = mbps(destination_bytes, elapsed)
    samples = (upload if direction == 'upload' else download).get(trial, ())
    return {
        'trial': trial, 'status': row.get('status'), 'http': row.get('http'), 'complete': complete, 'completion_issues': issues,
        'start_utc': row.get('start_utc'), 'end_utc': row.get('end_utc'), 'seconds': elapsed,
        'requested_bytes': requested, 'destination_bytes': destination_bytes, 'target_bytes': target_bytes,
        'windows_sent_bytes': integer(row.get('windows_sent_bytes')),
        'windows_received_bytes': windows_bytes,
        'windows_response_file_bytes': integer(row.get('response_file_bytes')),
        'assigned_upload_cap_bytes_s': integer(row.get('assigned_upload_cap_bytes_s')),
        'target_upload_body_seconds': number(target.get('elapsed_ms')) / 1000
            if target_scope and direction == 'upload' and number(target.get('elapsed_ms')) is not None else None,
        'target_match': target_scope, 'target_outcome': target.get('outcome') if target else None,
        'windows_upload_receipt_match': upload_receipt if direction == 'upload' else None,
        'progress_cumulative_bytes_observed': max((item.cumulative for item in samples), default=None),
        'complete_mbps': observed_mbps if complete else None,
        'incomplete_observed_mbps': observed_mbps if not complete else None,
    }


def parent_row(rows, trial, direction, group):
    row = rows.get(trial)
    return row if row and row.get('direction') == direction and all(
        row.get(key) == group.get(key) for key in ('run', 'arm', 'protocol', 'group')
    ) else None


def probe_report(probe, parents, uploaded, downloaded):
    ttfb, request_scope = number(probe.get('ttfb_s')), window(probe)
    ttfb_scope = None
    if ttfb and request_scope and round(ttfb * NANO) <= width(request_scope):
        ttfb_scope = request_scope[0], request_scope[0] + round(ttfb * NANO)
    directions = FIXED_GROUPS[probe['group']]
    timelines = {'upload': uploaded, 'download': downloaded}
    parent_spans = {role: window(parents.get(role) or {}) for role in directions}
    evidence = {}
    for name, scope in (('ttfb', ttfb_scope), ('request', request_scope)):
        evidence[name] = {}
        for role in directions:
            parent_span = parent_spans[role]
            eligible = intersection(scope, parent_span) if scope and parent_span else None
            evidence[name][role] = window_evidence(timelines[role], eligible)
        if len(directions) == 2 and all(parent_spans.values()) and scope:
            both = intersection(intersection(parent_spans['upload'], parent_spans['download']), scope)
            evidence[name]['shared_activity'] = overlap_evidence(uploaded, downloaded, both)
    ttfb_checks = [evidence['ttfb'][role] for role in directions]
    if not all(parent_spans.values()):
        support = 'parent_timing_unavailable'
    elif request_scope and any(request_scope[0] >= parent_spans[role][1] for role in directions):
        support = 'late_start_after_parent'
    elif not ttfb_scope:
        support = 'ttfb_window_unavailable'
    elif all(check['positive_rows_wholly_inside'] for check in ttfb_checks):
        joint = evidence['ttfb'].get('shared_activity')
        if joint and not all(joint[role]['bytes_wholly_in_overlap'] for role in directions):
            support = 'both_directions_in_ttfb_without_confirmed_shared_bytes'
        else:
            support = 'confirmed_progress_in_ttfb_window'
    elif any(check['positive_rows_touching'] for check in ttfb_checks):
        support = 'overlapping_samples_unconfirmed'
    else:
        support = 'no_positive_sample_support'
    return {'trial': probe.get('trial'), 'status': probe.get('status'), 'ttfb_s': ttfb,
            'total_s': number(probe.get('total_s')), 'coverage': support,
            'start_utc': probe.get('start_utc'), 'end_utc': probe.get('end_utc'), 'evidence': evidence,
            'windows_upload_process_overlap_ms': number(probe.get('upload_process_overlap_ms')),
            'windows_download_process_overlap_ms': number(probe.get('download_process_overlap_ms')),
            'windows_sampled_download_overlap_bytes': integer(probe.get('sampled_download_overlap_bytes'))}


def analyze(windows, target, offset_ms=0, severe_bytes=20_000_000, limits=None):
    manifest, tables = read_windows(windows)
    source_rows, invalid_target = read_target(target)
    requests, groups = tables.get('requests.csv', []), tables.get('groups.csv', [])
    by_trial, duplicate_windows = unique_trials(requests)
    terminal = [row for row in source_rows if row.get('kind') in {'upload', 'download', 'ping'}]
    by_target, duplicate_target = unique_trials(terminal)
    upload, upload_issues = progress_rows(source_rows, 'upload', round(offset_ms * 1_000_000))
    download, download_issues = progress_rows(tables.get('series.csv', []), 'download')
    limits = limits if limits is not None else {'VLESS': 4, 'HY2': 5}
    output = []
    for group in groups:
        label = group.get('group')
        if label not in FIXED_GROUPS:
            continue
        parents = {role: parent_row(by_trial, group.get(f'{role}_trial'), role, group) for role in FIXED_GROUPS[label]}
        bulk = {role: bulk_report(row, by_target.get(row['trial']), upload, download) if row else None
                for role, row in parents.items()}
        uplink = upload.get(group.get('upload_trial'), []) if parents.get('upload') else []
        down_parent = parents.get('download')
        downlink = download.get(group.get('download_trial'), []) if down_parent and down_parent.get('http') == '200' else []
        group_scope = window(group)
        parent_scopes = [window(row) for row in parents.values() if row]
        shared = intersection(parent_scopes[0], parent_scopes[1]) if len(parent_scopes) == 2 and all(parent_scopes) else None
        scoped_overlap = intersection(shared, group_scope) if shared and group_scope else None
        probes = []
        if label in {'up_small', 'mixed'}:
            for row in requests:
                if row.get('request') != 'small_loaded' or any(row.get(key) != group.get(key) for key in ('run', 'arm', 'protocol', 'group')):
                    continue
                probe_parents = {role: parents[role] if row.get(f'parent_{role}_trial') == group.get(f'{role}_trial') else None
                                 for role in parents}
                probes.append(probe_report(row, probe_parents, uplink, downlink))
        threshold = limits.get(group.get('protocol'))
        down = bulk.get('download') or {}
        severe_eligible = bool(threshold is not None and down.get('complete') and down.get('requested_bytes') == severe_bytes
                               and down.get('complete_mbps') is not None)
        group_wall = width(group_scope) / NANO if group_scope else None
        destinations = [report.get('destination_bytes') for report in bulk.values() if report]
        sum_mbps = mbps(sum(destinations), group_wall) if len(destinations) == len(bulk) and None not in destinations else None
        output.append({
            **{name: group.get(name) for name in ('run', 'arm', 'protocol', 'group', 'start_utc', 'end_utc')},
            'bulk': bulk, 'parent_process_overlap_s': width(shared) / NANO if shared else None,
            'group_wall_s': group_wall,
            'destination_mbps_over_group_wall': {role: mbps(report['destination_bytes'], group_wall)
                                                 if report else None for role, report in bulk.items()},
            'destination_sum_mbps_over_group_wall': sum_mbps,
            'windows_reported_process_overlap_ms': number(group.get('mixed_process_overlap_ms')),
            'shared_activity': overlap_evidence(uplink, downlink, scoped_overlap) if label == 'mixed' else None,
            'short_requests': probes, 'short_coverage': dict(Counter(probe['coverage'] for probe in probes)),
            'short_status': dict(Counter(probe['status'] for probe in probes)),
            'short_ttfb_confirmed_s': stats(p['ttfb_s'] for p in probes if p['status'] == 'ok' and p['coverage'] == 'confirmed_progress_in_ttfb_window'),
            'short_total_confirmed_s': stats(p['total_s'] for p in probes if p['status'] == 'ok' and p['coverage'] == 'confirmed_progress_in_ttfb_window'),
            'short_ttfb_other_ok_s': stats(p['ttfb_s'] for p in probes if p['status'] == 'ok' and p['coverage'] != 'confirmed_progress_in_ttfb_window'),
            'severe_download': {'eligible': severe_eligible, 'threshold_mbps': threshold,
                                'flag': down['complete_mbps'] <= threshold if severe_eligible else None},
        })

    arms = defaultdict(list)
    for group in output:
        arms[group['run'], group['arm'], group['protocol']].append(group)
    if manifest.get('mode') != 'quick':
        for arm in str(manifest.get('sequence') or '').split():
            protocol = arm.split('-', 1)[0]
            if protocol in {'HY2', 'VLESS'}:
                arms.setdefault((manifest.get('run'), arm, protocol), [])
    expected_groups = {'mixed'} if manifest.get('mode') == 'vless_limit' else FIXED_GROUPS.keys()
    coverage = []
    for (_, arm, protocol), by_arm in arms.items():
        counts = Counter(group['group'] for group in by_arm)
        coverage.append({'arm': arm, 'protocol': protocol, 'groups': dict(counts), 'missing_groups': sorted(expected_groups - counts.keys())})
        for mixed in (group for group in by_arm if group['group'] == 'mixed'):
            relative = {}
            for role, solo_label in (('download', 'down'), ('upload', 'up')):
                solo = [group['bulk'].get(role) for group in by_arm if group['group'] == solo_label]
                baseline = solo[0] if len(solo) == 1 else None
                measured = mixed['bulk'].get(role)
                comparable = bool(baseline and measured and baseline['complete'] and measured['complete']
                                  and measured['requested_bytes'] == baseline['requested_bytes']
                                  and baseline['complete_mbps'] and measured['complete_mbps'] is not None)
                ratio = measured['complete_mbps'] / baseline['complete_mbps'] if comparable else None
                relative[role] = {'comparable': comparable, 'solo_mbps': baseline['complete_mbps'] if baseline else None,
                                  'mixed_mbps': measured['complete_mbps'] if measured else None,
                                  'mixed_relative_to_solo_pct': round(100 * ratio, 3) if ratio is not None else None}
            mixed['relative_to_solo'] = relative
    return {
        'manifest': manifest, 'group_coverage': coverage, 'groups': output,
        'qualification_requests': [{field: row.get(field) for field in ('arm', 'protocol', 'group', 'trial', 'request', 'status',
                                                                     'http', 'ttfb_s', 'total_s', 'requested_bytes', 'windows_received_bytes', 'cf_colo')}
                                   for row in requests if row.get('group') in {'route', 'quick'}],
        'windows_missing_files': sorted(set(WINDOWS_CSV) - tables.keys()),
        'windows_request_status': dict(Counter(row.get('status') for row in requests)),
        'target_log_present': target.is_file(), 'target_invalid_jsonl_rows': invalid_target,
        'target_event_counts': dict(Counter(row.get('kind') for row in source_rows)),
        'duplicate_windows_trials_excluded': duplicate_windows, 'duplicate_target_trials_excluded': duplicate_target,
        'upload_progress_issues': upload_issues, 'download_progress_issues': download_issues,
        'severe_object_bytes': severe_bytes, 'tw_timestamp_offset_ms': offset_ms,
        'interpretation': {
            'receipts': 'Download rates use Windows bytes from HTTP 200 responses. Upload rates use matching TW bytes. Incomplete rates and unverified response-file bytes are separate. Completion requires a matching TW terminal record and successful Windows evidence.',
            'shared_activity': 'An overlap joins positive observation intervals, conditional on recorded UTC and the applied TW offset. Deltas are allocated only when their complete observation interval lies in the shared span.',
            'seconds': 'A fully covered UTC second lies inside the shared observation span. The same-second sample count requires a full positive interval from each side in that second. Neither measure gives packet-level simultaneity.',
            'short': 'A confirmed short request has a complete positive sample in its TTFB wait for each required direction. For mixed, both byte deltas must also lie inside the shared positive observation span. Whole request coverage is reported separately.',
            'severity': 'Thresholds apply only to a complete downstream test of the configured comparable byte size. A matched mixed-to-solo rate uses complete, equal-size transfers in the same arm.',
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('windows_zip', type=Path)
    parser.add_argument('target_log', type=Path)
    parser.add_argument('--tw-offset-ms', type=float, default=0, help='Add this measured offset to TW timestamps')
    parser.add_argument('--severe-object-bytes', type=int, default=20_000_000)
    parser.add_argument('--vless-severe', type=float, default=4)
    parser.add_argument('--hy2-severe', type=float, default=5)
    args = parser.parse_args()
    if not math.isfinite(args.tw_offset_ms) or args.severe_object_bytes <= 0 or any(
        number(value) is None or value <= 0 for value in (args.vless_severe, args.hy2_severe)
    ):
        parser.error('Invalid timing offset, object size, or rate threshold.')
    report = analyze(args.windows_zip, args.target_log, args.tw_offset_ms, args.severe_object_bytes,
                     {'VLESS': args.vless_severe, 'HY2': args.hy2_severe})
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
