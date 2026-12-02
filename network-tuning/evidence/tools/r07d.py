#!/usr/bin/env python3
"""Read R07-D Windows, TW receipts, and gated-session evidence offline."""

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import re
import runpy


WORK = Path(__file__).resolve().parents[1]
PHASES = ('VerifyC', 'A1', 'B1', 'B2', 'A2', 'C-load', 'B-load', 'A-load')
PAIRS = (('A1', 'B1'), ('A2', 'B2'))
XRAY = 'xray_26_10_10'
XRAY_TX = 917504
GATE_TRIAL = re.compile(r'r07d-([0-9a-f]{8})-(verifyc|a1)-([0-9]{13})-([0-9]{13})-(b7|b0|other|unknown)-[0-9]{3}')
SAFE_CODE = re.compile(r'[a-z][a-z0-9_+]{0,70}')


def load_tools(r07c=None, r07b=None, r07=None):
    archived = WORK / 'evidence-handoff-repo/network-tuning/evidence/tools/r07c.py'
    source = WORK / 'r07c/analyze.py'
    old = runpy.run_path(str(r07c or (source if source.is_file() else archived)))
    base, vps = old['load_dependencies'](r07b, r07)
    # Each runpy load owns its own globals. Extend the schema in memory while the source files stay frozen.
    kinds = {**base['FIXED_GROUPS'], 'down_small': ('download',)}
    for name in ('analyze', 'probe_report'):
        base[name].__globals__['FIXED_GROUPS'] = kinds
    old['candidate_phases'].__globals__['PHASES'] = PHASES
    return old, base, vps


def gate_results(manifest, requests, target_trials, decision_path, implementation, base, tw_offset_ms=0):
    document = json.loads(decision_path.read_text(encoding='utf-8-sig')) if decision_path and decision_path.is_file() else {}
    records = document.get('decisions', [])
    report = {}
    for phase, runtime, xray_expected in (('verifyc', 'b7', XRAY_TX), ('a1', 'b0', 0)):
        polls = []
        for row in requests:
            if row.get('group') != 'gate' or row.get('request') != 'gate_poll':
                continue
            marker = GATE_TRIAL.fullmatch(row.get('trial', ''))
            if marker and marker[2] == phase and str(row.get('arm')).lower() == phase:
                polls.append((marker, row))
        tags = {marker[1] for marker, _ in polls}
        matching = [row for row in records if isinstance(row, dict) and row.get('phase') == phase and row.get('tag') in tags]
        decision = matching[0] if len(matching) == 1 and len(tags) == 1 else {}
        expected = xray_expected if implementation == XRAY else base['integer'](decision.get('expected_tx_bytes_s'))
        observed = base['integer'](decision.get('observed_tx_bytes_s'))
        permitted = []
        for marker, row in polls:
            receipt = target_trials.get(row['trial'], {})
            same = (row.get('status') == 'ok' and row.get('http') == '200' and base['integer'](row.get('requested_bytes')) == 16
                    and base['integer'](row.get('windows_received_bytes')) == 16 and receipt.get('kind') == 'gate'
                    and base['integer'](receipt.get('status')) == 200 and receipt.get('outcome') == 'complete'
                    and base['integer'](receipt.get('requested_bytes')) == base['integer'](receipt.get('transferred_bytes')) == 16)
            if same:
                permitted.append((marker, row))
        decision_utc = base['stamp'](decision.get('utc'))
        auth_utc = base['stamp'](decision.get('auth_utc'))
        aligned_auth = auth_utc + round(tw_offset_ms * 1_000_000) if auth_utc is not None else None
        timed = False
        for marker, row in permitted:
            end = base['stamp'](row.get('end_utc'))
            if None not in (aligned_auth, decision_utc, end) and marker[5] == runtime:
                prompt = int(marker[3]) * 1_000_000
                confirmed = int(marker[4]) * 1_000_000
                timed |= prompt <= aligned_auth <= decision_utc <= end and prompt <= confirmed <= end
        checked = (decision.get('decision') == 'permit' and decision.get('implementation') == implementation
                   and decision.get('runtime_fields') == runtime and expected is not None
                   and expected == observed == base['integer'](decision.get('expected_tx_bytes_s'))
                   and decision.get('cs_tuple_support') == 'unique_fresh_matched'
                   and decision.get('identity_basis') == 'timing+fresh_cs_tw_tuple+expected_tx' and timed)
        recorded = str(manifest.get(f'{phase}_gate') or '').lower()
        if len(matching) > 1 or len(tags) > 1 or (checked and recorded == 'declined'):
            status = 'ambiguous'
        elif checked:
            status = 'verified'
        elif decision.get('decision') == 'decline' or recorded == 'declined':
            status = 'declined'
        elif not polls and recorded not in {'permitted', 'timed_out', 'transport_error'}:
            status = 'skipped'
        else:
            status = 'partial'

        def code(field):
            value = decision.get(field)
            return value if isinstance(value, str) and SAFE_CODE.fullmatch(value) else None

        report[phase] = {
            'status': status, 'windows_gate': recorded if SAFE_CODE.fullmatch(recorded) else None,
            'windows_polls': len(polls), 'joint_http200_acknowledgments': len(permitted), 'matching_decisions': len(matching),
            'server_decision': code('decision'), 'runtime_fields': code('runtime_fields'),
            'expected_tx_bytes_s': expected, 'observed_tx_bytes_s': observed,
            'cs_tuple_support': code('cs_tuple_support'), 'identity_basis': code('identity_basis'),
            'windows_process_identity_verified': False,
            'auth_utc': decision.get('auth_utc') if auth_utc is not None else None,
            'decision_utc': decision.get('utc') if decision_utc is not None else None,
        }
    return report


def loaded_probes(group, requests, windows_trials, target_trials, up, down, base):
    parents = {
        role: windows_trials.get(record['trial']) if record else None
        for role, record in group['bulk'].items()
    }
    selected = {row['trial']: row for row in requests if row.get('request') == 'small_loaded' and row.get('trial') in windows_trials
                and all(row.get(key) == group.get(key) for key in ('run', 'arm', 'group', 'protocol'))}
    probes = []
    for trial, row in selected.items():
        matched = {role: parent if parent and parent['trial'] == row.get(f'parent_{role}_trial') else None
                   for role, parent in parents.items()}
        outcome = base['probe_report'](row, matched, up, down)
        small = target_trials.get(trial, {})
        requested = base['integer'](row.get('requested_bytes'))
        small_ok = bool(requested and row.get('status') == 'ok' and row.get('http') == '200' and small.get('kind') == 'ping'
                        and small.get('outcome') == 'complete' and base['integer'](small.get('requested_bytes')) == requested
                        and base['integer'](small.get('transferred_bytes')) == requested
                        and base['integer'](row.get('windows_received_bytes')) == requested)
        parents_ok = bool(parents) and all(
            matched[role] and bulk and bulk['target_match'] and bulk['target_bytes']
            for role, bulk in group['bulk'].items()
        )
        outcome['tw_short_receipt_verified'] = small_ok
        outcome['tw_bulk_receipts_matched'] = parents_ok
        if outcome['coverage'] == 'confirmed_progress_in_ttfb_window' and not (small_ok and parents_ok):
            outcome['coverage'] = 'tw_receipt_unconfirmed'
        probes.append(outcome)
    confirmed = [row for row in probes if row['status'] == 'ok' and row['coverage'] == 'confirmed_progress_in_ttfb_window']
    group.update({
        'short_requests': probes, 'short_coverage': dict(Counter(row['coverage'] for row in probes)),
        'short_status': dict(Counter(row['status'] for row in probes)),
        'short_ttfb_confirmed_s': base['stats'](row['ttfb_s'] for row in confirmed),
        'short_total_confirmed_s': base['stats'](row['total_s'] for row in confirmed),
        'short_ttfb_other_ok_s': base['stats'](row['ttfb_s'] for row in probes if row['status'] == 'ok' and row not in confirmed),
    })


def comparisons(groups, phases, routes, gates, manifest, old, base):
    def get(arm):
        results = [row['bulk'].get('download') for row in groups if old['label'](row.get('arm')) == arm and row.get('group') == 'down']
        return results[0] if len(results) == 1 else None

    def exit_witness(arm):
        result = old['matched_exit'](routes, arm)
        if arm == 'B2' and result['support'] == 'unavailable':
            return {'support': 'B1_witness_reused', 'verified': old['matched_exit'](routes, 'B1')['verified']}
        return result

    pairs = []
    for control, candidate in PAIRS:
        a, b = get(control), get(candidate)
        a_rate, b_rate = (row.get('complete_mbps') if row else None for row in (a, b))
        same = bool(a and b and a.get('requested_bytes') and a['requested_bytes'] == b['requested_bytes'])
        settings = [tuple(base['number'](phases.get(key, {}).get(f'configured_{role}_mbps')) for role in ('up', 'down'))
                    for key in (control, candidate)]
        exits = {key: exit_witness(key) for key in (control, candidate)}
        pairs.append({'control': control, 'candidate': candidate, 'same_object': same,
                      'control_complete_mbps': a_rate, 'candidate_complete_mbps': b_rate,
                      'observed_change_pct': round(100 * (b_rate / a_rate - 1), 3) if same and a_rate and b_rate is not None else None,
                      'recorded_settings_match_screen': settings == [(0, 0), (0, 7)], 'same_exit_witness': exits,
                      'both_exit_witnesses_match': all(item['verified'] is True for item in exits.values())})
    verified = all(gate['status'] == 'verified' for gate in gates.values())
    return {'pairs': pairs, 'both_gates_verified': verified,
            'comparable_screen': verified and manifest.get('tun_off_confirmed') is True and all(
                pair['recorded_settings_match_screen'] and pair['both_exit_witnesses_match'] and pair['observed_change_pct'] is not None
                for pair in pairs)}


def analyze(windows, target, negotiation, vps_dir, old, base, vps, gate_decisions=None, cs_correlation=None,
            implementation=XRAY, tw_offset_ms=0, cs_offset_ms=0):
    manifest, tables = base['read_windows'](windows)
    if manifest.get('mode') != 'r07d':
        raise ValueError('Expected a single R07-D archive.')
    recorded_impl = manifest.get('implementation')
    if (recorded_impl and recorded_impl != implementation) or (implementation != XRAY and recorded_impl != implementation):
        raise ValueError('The selected implementation does not match the Windows archive.')
    if any(row.get('run') not in (None, '', manifest.get('run')) for rows in tables.values() for row in rows):
        raise ValueError('R07-D tables contain observations from another run.')
    result = base['analyze'](windows, target, offset_ms=tw_offset_ms, limits={})
    result.pop('group_coverage', None)
    result.pop('severe_object_bytes', None)
    requests = [row for row in tables.get('requests.csv', []) if row.get('run') == manifest.get('run')]
    source, _ = base['read_target'](target)
    windows_trials, _ = base['unique_trials'](requests)
    target_trials, _ = base['unique_trials']([row for row in source if row.get('kind') in {'upload', 'download', 'ping', 'gate'}])
    offset = round(tw_offset_ms * 1_000_000)
    upload, _ = base['progress_rows'](source, 'upload', offset)
    download, _ = base['progress_rows'](tables.get('series.csv', []), 'download')
    logs = {host: vps['series'](vps_dir / f'{host}.jsonl') for host in ('CS', 'TW')}

    rows = old['read_candidate'](windows)
    phases = old['candidate_phases'](rows)
    events, auth_present = old['read_negotiation'](negotiation)
    samples, cs_invalid = base['read_target'](cs_correlation) if cs_correlation else ([], 0)
    auth = old['correlate_negotiation'](phases, events, base, tw_offset_ms, samples, cs_offset_ms)
    for phase, details in auth.items():
        d = base['number'](phases[phase]['configured_down_mbps'])
        expected = {0: 0, 7: XRAY_TX}.get(d) if implementation == XRAY else None
        for event in details['events']:
            event['expected_down_ceiling_bytes_s'] = expected
            tx = event['server_tx_readback_bytes_s']
            event['tx_matches_configured_down'] = tx == expected if tx is not None and expected is not None else None

    gates = gate_results(manifest, requests, target_trials, gate_decisions, implementation, base, tw_offset_ms)
    result['groups'] = [row for row in result['groups'] if row.get('run') == manifest.get('run')]
    for group in result['groups']:
        group.pop('severe_download', None)
        timeline = {}
        for role, bulk in group['bulk'].items():
            if bulk:
                series = upload if role == 'upload' else download if bulk.get('http') == '200' else {}
                timeline[role] = series.get(bulk['trial'], [])
                bulk['progress_seconds'] = old['seconds_report'](timeline[role], base['window'](bulk), base)
        if group['group'] in {'down_small', 'mixed'}:
            loaded_probes(group, requests, windows_trials, target_trials, timeline.get('upload', []), timeline.get('download', []), base)
        group['vps_interface_windows'] = {host: old['vps_report'](log, base['window'](group), timeline, base, vps,
                                                                offset if host == 'TW' else round(cs_offset_ms * 1_000_000))
                                          for host, log in logs.items()}
    screen_groups = [row for row in result['groups'] if row['group'] == 'down' and old['label'](row['arm']) in {'A1', 'B1', 'B2', 'A2'}]
    screen_counts = Counter(old['label'](row['arm']) for row in screen_groups)
    planned = {'A1', 'B1', 'B2', 'A2'}
    screen_complete = set(screen_counts) == planned and all(count == 1 for count in screen_counts.values()) and all(
        row['bulk'].get('download') and row['bulk']['download']['complete'] for row in screen_groups
    )
    result.update({
        'implementation': implementation, 'gate_verification': gates, 'candidate_phases': phases,
        'execution': {'downstream_screen': 'complete' if screen_complete else 'partial' if screen_groups else 'skipped',
                      'screen_groups_observed': dict(screen_counts), 'screen_phases_missing': sorted(planned - screen_counts.keys()),
                      'loaded_groups_observed': sum(row['group'] in {'down_small', 'mixed'} for row in result['groups'])},
        'downstream_comparison': comparisons(result['groups'], phases, tables.get('routes.csv', []), gates, manifest, old, base),
        'negotiation_present': auth_present, 'tw_negotiation_candidates': auth, 'cs_tuple_invalid_rows': cs_invalid,
        'restore_evidence': [{key: row.get(key) for key in ('event', 'utc', 'status', 'tun_expected')}
                             for row in rows if row.get('phase') == 'Restore'],
        'restore_probes': [{key: row.get(key) for key in ('request', 'status', 'http', 'ttfb_s', 'total_s')}
                           for row in requests if row.get('group') == 'restore'],
    })
    result['interpretation'].pop('severity', None)
    result['interpretation'].update({
        'gate': 'Verified means the allow decision matches an exact Windows marker, TW terminal gate receipt, expected settings and TX, and bounded fresh tuple evidence. The evidence describes its identity basis and does not independently prove a Windows process identity.',
        'loaded': 'Confirmed short timing requires a full positive Windows/TW observation interval as appropriate, plus matched TW small and bulk receipts. Partial transfers retain observed application bytes.',
        'interfaces': 'Sampled interface totals include concurrent traffic. Compare application goodput separately over documented windows.',
    })
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('windows_zip', 'target_jsonl', 'negotiation_json', 'vps_dir'):
        cli.add_argument(name, type=Path)
    for name in ('gate-decisions', 'cs-correlation', 'r07c-analyzer', 'r07b-analyzer', 'r07-analyzer'):
        cli.add_argument(f'--{name}', type=Path)
    cli.add_argument('--implementation', choices=(XRAY, 'official_hy2'), default=XRAY)
    cli.add_argument('--tw-offset-ms', type=float, default=0)
    cli.add_argument('--cs-offset-ms', type=float, default=0)
    args = cli.parse_args()
    if not all(math.isfinite(value) for value in (args.tw_offset_ms, args.cs_offset_ms)):
        cli.error('Clock offsets must be finite.')
    old, base, vps = load_tools(args.r07c_analyzer, args.r07b_analyzer, args.r07_analyzer)
    report = analyze(args.windows_zip, args.target_jsonl, args.negotiation_json, args.vps_dir, old, base, vps,
                     args.gate_decisions, args.cs_correlation, args.implementation, args.tw_offset_ms, args.cs_offset_ms)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
