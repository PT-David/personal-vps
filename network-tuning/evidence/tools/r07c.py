#!/usr/bin/env python3
"""Recompute R07-C Windows, TW receipt, auth, and VPS evidence offline."""

import argparse
from collections import Counter, defaultdict
import csv
import io
import json
import math
from pathlib import Path
import re
import runpy
from statistics import median
from zipfile import ZipFile


WORK = Path(__file__).resolve().parents[1]
PHASES = ('A1', 'C1', 'C2', 'A2', 'C-load', 'A-load')
PAIRS = (('A1', 'C1'), ('A2', 'C2'))


def load_dependencies(r07b=None, r07=None):
    def choose(explicit, round_name):
        primary = WORK / round_name / 'analyze.py'
        archive = WORK / 'evidence-handoff-repo/network-tuning/evidence/tools' / f'{round_name}.py'
        return runpy.run_path(str(explicit or (primary if primary.is_file() else archive)))

    base, vps = choose(r07b, 'r07b'), choose(r07, 'r07')
    if not {'analyze', 'read_windows', 'read_target', 'progress_rows', 'window_evidence'}.issubset(base) or 'vps_interval' not in vps:
        raise ValueError('Selected analyzers lack the required R07-B or R07 functions.')
    return base, vps


def label(value):
    return str(value or '').removeprefix('HY2-')


def candidate_phases(rows):
    groups = defaultdict(list)
    for row in rows:
        if label(row.get('phase')) in PHASES:
            groups[label(row['phase'])].append(row)

    def values(records, field):
        return sorted({row[field] for row in records if row.get(field) not in (None, '')})

    def unique(records, field):
        found = values(records, field)
        return found[0] if len(found) == 1 else None

    return {
        phase: {
            'role': unique(group, 'role'), 'phase_start_utc': unique(group, 'phase_start_utc'),
            'confirmed_utc': unique(group, 'confirmed_utc'), 'phase_end_utc': unique(group, 'phase_end_utc'),
            'configured_up_mbps': unique(group, 'configured_up_mbps'),
            'configured_down_mbps': unique(group, 'configured_down_mbps'),
            'configured_up_values': values(group, 'configured_up_mbps'),
            'configured_down_values': values(group, 'configured_down_mbps'),
            'config_witness': values(group, 'config_witness'), 'observed_congestion': values(group, 'observed_congestion'),
            'observed_brutal_up': values(group, 'observed_brutal_up'), 'observed_brutal_down': values(group, 'observed_brutal_down'),
            'events': dict(Counter(row.get('event') for row in group)),
        } for phase, group in groups.items()
    }


def correlate_negotiation(phases, events, base, offset_ms, cs_samples=(), cs_offset_ms=0, tuple_slack_ms=1500):
    stamp = base['stamp']
    cs_offset = round(cs_offset_ms * 1_000_000)
    slack = round(tuple_slack_ms * 1_000_000)
    scopes = {phase: base['window'](data, 'phase_start_utc', 'phase_end_utc') for phase, data in phases.items()}
    seen_cs = defaultdict(list)
    cs_frames = {item['frame'] for item in cs_samples if isinstance(item.get('frame'), str) and item['frame']}
    for sample in cs_samples:
        frame, aliases = sample.get('frame'), sample.get('sessions')
        when = stamp(sample.get('sample_utc'))
        if isinstance(frame, str) and frame and sample.get('kind') == 'sample' and when is not None and isinstance(aliases, list):
            keys = {value for value in aliases if isinstance(value, str) and re.fullmatch(r'[0-9a-f]{16}', value)}
            for alias in keys:
                seen_cs[frame, alias].append((when + cs_offset, len(keys) - 1))

    order = [(stamp(row.get('utc')), row) for row in events if isinstance(row, dict)]
    seen, active, session_ids = set(), set(), {}
    memberships = defaultdict(list)
    for when, row in sorted(((when, row) for when, row in order if when is not None), key=lambda pair: pair[0]):
        event = row.get('event')
        if event not in {'connected', 'disconnected'} or row.get('session') is None:
            continue
        frame = row.get('frame') if isinstance(row.get('frame'), str) else None
        session = frame, str(row['session'])
        tx = base['integer'](row.get('tx_readback'))
        key = when, event, session, tx
        if key in seen:
            continue
        seen.add(key)
        if event == 'disconnected':
            active.discard(session)
            continue
        ordinal = session_ids.setdefault(session, len(session_ids) + 1)
        adjusted = when + round(offset_ms * 1_000_000)
        possible = [phase for phase, scope in scopes.items() if scope and scope[0] <= adjusted < scope[1]]
        for phase in possible:
            configured = base['number'](phases[phase]['configured_down_mbps'])
            # The pinned Xray 26.10.10 parses an `mbps` field using 2^20 bits per second.
            expected = int(configured * (1 << 20)) // 8 if configured is not None else None
            confirmed = stamp(phases[phase]['confirmed_utc'])
            lower, upper = scopes[phase]
            nearby = {(sampled, others) for sampled, others in seen_cs[session]
                      if lower <= sampled < upper and abs(sampled - adjusted) <= slack}
            before = sum(sampled < adjusted for sampled, _ in nearby)
            after = sum(sampled > adjusted for sampled, _ in nearby)
            simultaneous = len(nearby) - before - after
            memberships[phase].append({
                'tw_utc': row['utc'], 'session_ordinal': ordinal, 'server_tx_readback_bytes_s': tx,
                'expected_xray_down_advertisement_bytes_s': expected,
                'tx_matches_configured_down': tx == expected if tx is not None and expected is not None else None,
                'timing': ('before_confirmation' if adjusted < confirmed else 'at_or_after_confirmation')
                          if confirmed is not None else 'confirmation_unavailable',
                'possible_phases': sorted(possible), 'other_sessions_observed_active': bool(active - {session}),
                'cs_tuple_support': {
                    'status': ('same_masked_tuple_brackets_auth' if before and after else 'same_masked_tuple_near_auth')
                              if nearby else ('no_nearby_same_tuple_sample' if frame in cs_frames else
                                              'no_matching_keyed_frame' if cs_samples else 'cs_capture_unavailable'),
                    'observations_before': before, 'observations_after': after, 'same_timestamp_observations': simultaneous,
                    'other_tuples_in_nearby_samples': any(others for _, others in nearby),
                    'alias_seen_before_phase': any(sampled < lower for sampled, _ in seen_cs[session]) if frame in cs_frames else None,
                },
            })
        active.add(session)
    result = {}
    for phase in phases:
        observations = memberships[phase]
        if not scopes[phase]:
            status = 'phase_window_missing'
        elif len(observations) > 1:
            status = 'multiple_timing_candidates_unbound'
        elif observations and len(observations[0]['possible_phases']) > 1:
            status = 'overlapping_phase_windows_unbound'
        else:
            status = 'one_timing_candidate_unbound' if observations else 'no_timing_candidate'
        result[phase] = {'status': status, 'session_binding_verified': False, 'events': observations}
    return result


def seconds_report(samples, scope, base):
    nano, merge, intersect, width = (base[key] for key in ('NANO', 'merge', 'intersection', 'width'))
    if not scope or not 0 < width(scope) <= 900 * nano:
        return {'status': 'test_window_unavailable'}
    inside = [sample for sample in samples if width(intersect(sample.span, scope))]
    coverage = merge(intersect(row.span, scope) for row in inside)
    zeros = merge(intersect(row.span, scope) for row in inside if not row.amount)
    counts = Counter()
    rates = []
    for second in range((scope[0] + nano - 1) // nano, scope[1] // nano):
        span = second * nano, (second + 1) * nano
        wholly = sum(row.amount for row in inside if base['contains'](span, row.span))
        covered = any(base['contains'](piece, span) for piece in coverage)
        if any(base['contains'](piece, span) for piece in zeros):
            counts['zero_growth_seconds'] += 1
            rates.append(0)
        elif wholly:
            counts['confirmed_growth_seconds'] += 1
            rates.append(base['mbps'](wholly, 1))
        elif covered:
            counts['fully_observed_but_bytes_unlocated_seconds'] += 1
        else:
            counts['missing_sample_coverage_seconds'] += 1
    fields = ('zero_growth_seconds', 'confirmed_growth_seconds', 'fully_observed_but_bytes_unlocated_seconds', 'missing_sample_coverage_seconds')
    return {
        'status': 'observed' if inside else 'no_sample_support',
        'whole_seconds': sum(counts.values()), **{key: counts[key] for key in fields},
        'longest_contiguous_zero_growth_s': max((width(item) for item in zeros), default=0) / nano if inside else None,
        'bounded_one_second_mbps_lower_bounds': base['stats'](rates),
    }


def read_candidate(windows):
    with ZipFile(windows) as archive:
        if 'candidate.csv' not in archive.namelist():
            return []
        text = archive.read('candidate.csv').decode('utf-8-sig')
    return list(csv.DictReader(io.StringIO(text, newline=''), strict=True))


def read_negotiation(path):
    if not path.is_file():
        return [], False
    text = path.read_text(encoding='utf-8-sig')
    if not text.strip():
        return [], True
    try:
        records = json.loads(text)
    except json.JSONDecodeError:
        records = [json.loads(line) for line in text.splitlines() if line.strip()]
    if isinstance(records, dict):
        records = records.get('events', [records] if 'event' in records else [])
    if not isinstance(records, list):
        raise ValueError('Negotiation evidence should contain an event list.')
    return records, True


def matched_exit(routes, phase):
    direct = [row for row in routes if label(row.get('arm')) == phase and row.get('protocol') == 'HY2']
    if not direct and phase == 'C2':
        inherited = matched_exit(routes, 'C1')
        return {'support': 'C1_witness_reused', 'verified': inherited['verified']}
    if not direct:
        return {'support': 'unavailable', 'verified': None}
    same = [str(row.get('matches_first_exit')).lower() for row in direct]
    status = [row.get('route_status') for row in direct]
    if any(flag == 'false' for flag in same) or 'trace_other_country' in status:
        return {'support': 'observed_exit_disagreement', 'verified': False}
    valid = len(direct) == 1 and direct[0].get('route_status') == 'trace_tw' and same[0] == 'true'
    return {'support': 'direct_witness' if valid else 'incomplete_witness', 'verified': True if valid else None}


def compare_down(groups, phases, routes, manifest, base):
    def pick(arm):
        found = [group for group in groups if label(group.get('arm')) == arm and group.get('group') == 'down']
        return found[0]['bulk'].get('download') if len(found) == 1 else None

    pairs = []
    for control, candidate in PAIRS:
        a, c = pick(control), pick(candidate)
        rates = [row.get('complete_mbps') if row else None for row in (a, c)]
        same_object = bool(a and c and a['requested_bytes'] and a['requested_bytes'] == c['requested_bytes'])
        witnesses = {phase: matched_exit(routes, phase) for phase in (control, candidate)}
        supported = same_object and all(rate is not None for rate in rates) and rates[0] > 0
        pct = round(100 * (rates[1] / rates[0] - 1), 3) if supported else None
        pairs.append({'control': control, 'candidate': candidate, 'same_requested_object_bytes': same_object,
                      'control_complete_mbps': rates[0], 'candidate_complete_mbps': rates[1], 'candidate_change_pct': pct,
                      'exit_witness': witnesses, 'both_exit_witnesses_match': all(point['verified'] is True for point in witnesses.values())})
    settings = [(base['number'](phases.get(phase, {}).get('configured_up_mbps')),
                 base['number'](phases.get(phase, {}).get('configured_down_mbps'))) for phase in ('A1', 'C1', 'C2', 'A2')]
    repeated_settings = all(None not in setting for setting in settings) and settings[0] == settings[3] and settings[1] == settings[2]
    screen_settings = repeated_settings and settings[0] == (0, 0) and settings[1] in {(0, 5), (0, 7)}
    tun_off = str(manifest.get('tun_off_confirmed')).lower() == 'true'
    deltas = [pair['candidate_change_pct'] for pair in pairs if pair['candidate_change_pct'] is not None]
    comparable = screen_settings and tun_off and len(deltas) == 2 and all(pair['both_exit_witnesses_match'] for pair in pairs)
    return {'pairs': pairs, 'settings_repeat': repeated_settings, 'comparable_screen': comparable,
            'recorded_settings_fit_screen': screen_settings, 'tun_off_user_confirmed': tun_off,
            'median_complete_candidate_change_pct': median(deltas) if comparable else None,
            'both_complete_pairs_at_least_20_pct': all(value >= 20 for value in deltas) if comparable else None}


def vps_report(rows, scope, timeline, base, vps, offset):
    if not scope:
        return {'points': None, 'status': 'group_window_unavailable'}
    stamp = base['stamp']
    selected = [(stamp(row.get('sample_utc')), row) for row in rows if row.get('type') == 'sample']
    selected = sorted(((when, row) for when, row in selected if when is not None and scope[0] <= when + offset <= scope[1]),
                      key=lambda pair: pair[0])
    if not selected:
        return {'points': 0, 'status': 'no_samples_in_group_window'}
    first, last = selected[0], selected[-1]
    counters = vps['vps_interval']([row for _, row in selected], first[1]['sample_utc'], last[1]['sample_utc'])
    interval = first[0] + offset, last[0] + offset
    counters['status'] = 'measured' if len(selected) >= 2 and first[0] < last[0] else 'insufficient_bracketing_samples'
    counters['application_progress_in_counter_span'] = {
        direction: base['window_evidence'](samples, interval) for direction, samples in timeline.items()
    }
    return counters


def analyze(windows, target, negotiation, vps_dir, base, vps, tw_offset_ms=0, cs_correlation=None, cs_offset_ms=0, tuple_slack_ms=1500):
    manifest, tables = base['read_windows'](windows)
    if manifest.get('mode') != 'r07c':
        raise ValueError('Expected an R07-C Windows archive.')
    core = base['analyze'](windows, target, offset_ms=tw_offset_ms, limits={})
    core.pop('group_coverage', None)
    rows = read_candidate(windows)
    phases = candidate_phases(rows)
    auth, auth_present = read_negotiation(negotiation)
    cs_samples, cs_invalid = base['read_target'](cs_correlation) if cs_correlation else ([], 0)
    source, _ = base['read_target'](target)
    offset = round(tw_offset_ms * 1_000_000)
    up, _ = base['progress_rows'](source, 'upload', offset)
    down, _ = base['progress_rows'](tables.get('series.csv', []), 'download')
    requests_by_trial, _ = base['unique_trials'](tables.get('requests.csv', []))
    logs = {host: vps['series'](vps_dir / f'{host}.jsonl') for host in ('CS', 'TW')}
    actual = Counter((label(group.get('arm')), group.get('group')) for group in core['groups'])
    expected = {(phase, 'down') for phase in PHASES[:4]}
    if any(phase.endswith('-load') for phase in phases) or any(phase.endswith('-load') for phase, _ in actual):
        expected.update((phase, group) for phase in ('A-load', 'C-load') for group in ('up_small', 'mixed'))

    for group in core['groups']:
        timeline = {}
        for direction, report in group['bulk'].items():
            if not report:
                continue
            rows_by_trial = up if direction == 'upload' else down if report.get('http') == '200' else {}
            timeline[direction] = rows_by_trial.get(report['trial'], [])
            request_row = requests_by_trial.get(report['trial'], {})
            report['ttfb_s'] = base['number'](request_row.get('ttfb_s'))
            report['seconds'] = seconds_report(timeline[direction], base['window'](report), base)
        bytes_observed = {role: row['destination_bytes'] for role, row in group['bulk'].items()
                          if row and row['destination_bytes'] is not None}
        whole_bytes = sum(bytes_observed.values()) if bytes_observed else None
        group['application_wall_total'] = {'bytes_observed': whole_bytes, 'directions_with_observed_bytes': sorted(bytes_observed),
                                           'all_transfers_complete': all(row and row['complete'] for row in group['bulk'].values()),
                                           'observed_mbps': base['mbps'](whole_bytes, group['group_wall_s'])}
        group['vps_interface_windows'] = {host: vps_report(log, base['window'](group), timeline, base, vps,
                                                         offset if host == 'TW' else round(cs_offset_ms * 1_000_000))
                                         for host, log in logs.items()}
    run_scope = base['window'](manifest, 'start_utc', 'finish_utc')
    core.update({
        'candidate_phases': phases, 'candidate_evidence_rows': len(rows),
        'phase_group_coverage': [{'phase': phase, 'group': group, 'records': actual[phase, group]}
                                 for phase, group in sorted(expected | actual.keys())],
        'downstream_screen': compare_down(core['groups'], phases, tables.get('routes.csv', []), manifest, base),
        'negotiation_file_present': auth_present,
        'vps_sampler_files_present': {host: (vps_dir / f'{host}.jsonl').is_file() for host in logs},
        'run_vps_interface_windows': {
            host: vps_report(log, run_scope, {}, base, vps,
                             offset if host == 'TW' else round(cs_offset_ms * 1_000_000))
            for host, log in logs.items()
        },
        'cs_tuple_witness': {'file_present': bool(cs_correlation and cs_correlation.is_file()), 'invalid_rows': cs_invalid,
                             'event_counts': dict(Counter(row.get('kind') for row in cs_samples)),
                             'cs_timestamp_offset_ms': cs_offset_ms, 'near_auth_window_ms': tuple_slack_ms},
        'tw_negotiation_candidates': correlate_negotiation(phases, auth, base, tw_offset_ms, cs_samples, cs_offset_ms, tuple_slack_ms),
        'restoration_records': [{name: row.get(name) for name in ('event', 'utc', 'status', 'tun_expected')}
                                for row in rows if row.get('phase') == 'Restore'],
    })
    core['interpretation'].update({
        'negotiation': 'A connected TW event is a timing candidate even when one event matches one phase. Other existing, concurrent, or already authenticated sessions and clock offsets can prevent binding. Tx is a downstream setting readback in bytes/s, not goodput, uplink, or independent proof of the algorithm. The expected advertised rate uses the 2^20-bit mbps unit in Xray 26.10.10, commit 701af60772cda123492f86e383e1fdba066614a9.',
        'tuple_witness': 'An equal masked tuple around a TW event corroborates CS/TW transport identity when both files use the same capture key and scope. Bracketing applies the configured UTC offsets. It does not establish the Windows process or node identity, even for a single timing candidate.',
        'seconds': 'Whole UTC seconds count supported zero growth only when zero-delta observations cover the complete second. Positive bytes must lie in complete sample spans inside a bucket. Coverage gaps and unlocated bytes stay explicit.',
        'interface_windows': 'Interface and host counters include all activity in the sampled span. Application progress is aligned to that span where available. Interface totals are reported separately from application bytes and do not establish protocol overhead.',
        'combined_wall_rate': 'The observed sum divides known destination application bytes by the entire Windows group wall time, which can include short probes ending after a bulk direction. Missing directions stay explicit.',
        'comparison': 'The A1/C1 and A2/C2 downstream comparisons use the same requested size and full live receipts. Repeated screen flags also require consistent recorded settings and the available same-exit witnesses. The two-pair screen is not a retained configuration decision.',
    })
    return core


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('windows_zip', 'target_jsonl', 'negotiation_json', 'vps_dir'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--r07b-analyzer', type=Path, help='Path to the frozen R07-B analyzer or archived r07b.py')
    parser.add_argument('--r07-analyzer', type=Path, help='Path to the R07 analyzer or archived r07.py')
    parser.add_argument('--tw-offset-ms', type=float, default=0, help='Measured offset added to TW timestamps')
    parser.add_argument('--cs-offset-ms', type=float, default=0, help='Measured offset added to CS timestamps')
    parser.add_argument('--cs-correlation', type=Path, help='Optional CS masked tuple witness JSONL')
    parser.add_argument('--tuple-slack-ms', type=float, default=1500, help='Maximum CS sample distance from a TW authentication event')
    args = parser.parse_args()
    if not all(math.isfinite(value) for value in (args.tw_offset_ms, args.cs_offset_ms, args.tuple_slack_ms)) or not 0 <= args.tuple_slack_ms <= 15000:
        parser.error('Specify finite timing offsets and a tuple window from 0 to 15000 ms.')
    base, vps = load_dependencies(args.r07b_analyzer, args.r07_analyzer)
    print(json.dumps(analyze(args.windows_zip, args.target_jsonl, args.negotiation_json, args.vps_dir, base, vps,
                             args.tw_offset_ms, args.cs_correlation, args.cs_offset_ms, args.tuple_slack_ms),
                     ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
