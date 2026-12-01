"""Summarize the private R04 listener logs without exposing source identifiers."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from statistics import median
from analyze_server import counter_delta, jsonl, pacing_valid, parse_runs


def stats(values):
    known = sorted(x for x in values if isinstance(x, (int, float)))
    if not known:
        return None
    return {'min': round(known[0], 4), 'median': round(median(known), 4), 'max': round(known[-1], 4)}


def connections(run):
    for connection in run['connections'].values():
        start, end = connection.start, connection.end
        if start.get('mode') not in ('down', 'up'):
            continue
        before, after = connection.info(start), connection.info(end)
        counters = {key: counter_delta(before, after, key) for key in (
            'bytes_retrans', 'bytes_sent', 'bytes_acked', 'rwnd_limited_us', 'sndbuf_limited_us', 'busy_us')}
        pacing = start['cap_mbps']
        server_readback = start.get('pacing_Bps')
        segment_times = (counters['rwnd_limited_us'], counters['busy_us'])
        yield {
            'operation': start['mode'],
            'start_utc': start['utc'],
            'end_utc': end.get('utc'),
            'bytes_requested': start.get('requested_bytes'),
            'bytes_transferred': end.get('transferred_bytes'),
            'outcome': end.get('outcome', 'no_end_record'),
            'cap_mbps': pacing,
            'cc': start.get('cc'),
            'pacing_valid': pacing_valid(pacing, server_readback) and end.get('pacing_Bps') == server_readback,
            'pacing_readback': 'unbounded' if pacing == 0 and pacing_valid(pacing, server_readback) else server_readback,
            'end_rtt_ms': after['rtt_us']/1000 if isinstance(after.get('rtt_us'), int) else None,
            'end_delivery_mbps': after['delivery_rate_Bps']*8/1e6 if isinstance(after.get('delivery_rate_Bps'), int) else None,
            'tcp_counter_delta': counters,
            'retrans_pct_of_sent': (
                100*counters['bytes_retrans']/counters['bytes_sent']
                if counters['bytes_sent'] and counters['bytes_retrans'] is not None else None
            ),
            'rwnd_limited_pct_of_busy': (
                100*segment_times[0]/segment_times[1] if segment_times[1] and segment_times[0] is not None else None
            ),
        }


def report_host(path):
    rows, skipped = jsonl(path)
    runs = parse_runs(rows)
    if len(runs) != 1:
        raise ValueError('one R04 listener window per evidence file required')
    run = runs[0]
    groups = defaultdict(list)
    attempts = list(connections(run))
    for attempt in attempts:
        groups[(attempt['operation'], attempt['bytes_requested'], attempt['cap_mbps'])].append(attempt)
    summary = []
    for (mode, size, cap), group in sorted(groups.items()):
        summary.append({
            'operation': mode, 'bytes_requested': size, 'cap_mbps': cap, 'n': len(group),
            'server_outcomes': dict(Counter(r['outcome'] for r in group)),
            'pacing_valid_count': sum(r['pacing_valid'] for r in group),
            'acked_bytes': stats(r['tcp_counter_delta']['bytes_acked'] for r in group),
            'retransmitted_pct': stats(r['retrans_pct_of_sent'] for r in group),
        })
    finish = run['finish']
    return {
        'ready_utc': run['ready'].get('utc'), 'finish_utc': finish.get('utc'),
        'reserved_bytes': finish.get('reserved_bytes'), 'requests': finish.get('requests'),
        'rejected': finish.get('rejected'), 'skipped_rows': skipped, 'unpaired_rows': run['unpaired'],
        'attempts': attempts, 'groups_including_pretest': summary,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('evidence_dir', type=Path)
    args = parser.parse_args()
    result = {}
    for alias in ('CS', 'YT', 'TW'):
        directory = args.evidence_dir / alias
        if (directory / 'measure.jsonl').is_file():
            result[alias] = report_host(directory / 'measure.jsonl')
            summary = directory / 'capture-summary.json'
            if summary.is_file():
                result[alias]['capture_health'] = json.loads(summary.read_text())
    reference = args.evidence_dir / 'YT' / 'reference.jsonl'
    if reference.is_file():
        fields = ('probe','repetition','start_utc','end_utc','expected_bytes','bytes_confirmed',
                  'result','payload_mbps','payload_ms','sender_cc','receiver_cc','sender_pacing_Bps',
                  'connect_ms','retransmitted_pct_of_sent')
        result['yt_to_tw'] = [
            {key: row[key] for key in fields if key in row}
            for row in (json.loads(line) for line in reference.read_text().splitlines() if line.strip())
        ]
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
