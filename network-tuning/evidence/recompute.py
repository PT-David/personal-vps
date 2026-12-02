#!/usr/bin/env python3
"""Recompute the public VPS evidence locally with the standard library."""

import argparse
from collections import Counter, defaultdict
import csv
from importlib.util import module_from_spec, spec_from_file_location
import io
import json
from pathlib import Path, PurePosixPath
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
ROUNDS = ('R01', 'R01-B', 'R02', 'R03', 'R04', 'R05', 'R06', 'R07', 'R07-B', 'R07-C', 'R07-D')
R06_RUNS = ('12-initial', '12-noon', '18-evening', '21-first', '21-retest')
R06_TABLES = ('groups.csv', 'requests.csv', 'series.csv', 'routes.csv', 'witness.csv')


def unpack(label, folder):
    with ZipFile(HERE / f'{label}.zip') as archive:
        entries = archive.namelist()
        if archive.testzip() or len(entries) != len(set(entries)) or any(
            PurePosixPath(name).is_absolute() or '..' in PurePosixPath(name).parts or '\\' in name
            for name in entries
        ):
            raise ValueError(f'Invalid archive {label}')
        archive.extractall(folder)


def run_tool(name, *args):
    command = [sys.executable, '-B', str(HERE / 'tools' / name), *(str(arg) for arg in args)]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def read_csv(source):
    return list(csv.DictReader(source, strict=True))


def path_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as source:
        return read_csv(source)


def round_three(folder):
    reports = {}
    for window in sorted((folder / 'windows').iterdir()):
        label = window.name.rsplit('-', 1)[-1]
        reports[f'{label}-active.txt'] = run_tool('r02-active.py', window / 'tcp/windows-active.csv')
        rates = {}
        for file, field, ok in (('windows-icmp.csv', 'rtt_ms', 'Success'), ('windows-tcp.csv', 'connect_ms', 'ok')):
            targets = defaultdict(list)
            for row in path_csv(window / file):
                targets[row['target']].append(row)
            table = {}
            for alias, rows in sorted(targets.items()):
                numeric = [float(row[field]) for row in rows if row['status'] == ok and row[field]]
                table[alias] = {'rows': len(rows), 'status': dict(Counter(row['status'] for row in rows)),
                                'timed_successes': len(numeric), 'median_ms': median(numeric) if numeric else None}
            rates[file] = table
        reports[f'{label}-paths.json'] = json.dumps(rates, ensure_ascii=False, indent=2) + '\n'
    return reports


def round_six(folder):
    reports = {}
    for case in R06_RUNS:
        evidence = folder / case
        result = run_tool('r06.py', evidence / 'windows.zip', evidence)
        expected = json.loads((evidence / 'reference.json').read_text(encoding='utf-8'))
        if json.loads(result) != expected:
            raise ValueError(f'{case} differs from its full R06 reference')
        reports[f'{case}.json'] = result
    for table in R06_TABLES:
        combined = path_csv(HERE / 'r06' / table)
        expected = []
        for case in R06_RUNS:
            with ZipFile(folder / case / 'windows.zip') as archive:
                rows = read_csv(io.StringIO(archive.read(table).decode('utf-8-sig')))
            expected.extend({'window': case, **row} for row in rows)
        if len(combined) != len(expected) or any(
            {key: value for key, value in merged.items() if key in original or value} != original
            for merged, original in zip(combined, expected)
        ):
            raise ValueError(f'Combined R06 {table} differs from the five source runs')
    return reports


def round_seven(folder):
    result = run_tool('r07.py', folder / 'windows.zip', folder / 'target.jsonl', folder)
    expected = json.loads((folder / 'reference.json').read_text(encoding='utf-8'))
    if json.loads(result) != expected:
        raise ValueError('R07 differs from its target-confirmed reference')
    with ZipFile(folder / 'windows.zip') as archive:
        for table in ('requests.csv', 'routes.csv', 'series.csv', 'stages.csv'):
            source_rows = read_csv(io.StringIO(archive.read(table).decode('utf-8-sig')))
            if path_csv(HERE / 'r07' / table) != source_rows:
                raise ValueError(f'R07 {table} differs from the Windows archive')
    return {'baseline.json': result}


def round_seven_b(folder):
    spec = spec_from_file_location('r07_vps', HERE / 'tools/r07.py')
    vps = module_from_spec(spec)
    spec.loader.exec_module(vps)
    logs = {role: vps.series(folder / f'{role}.jsonl') for role in ('CS', 'TW')}
    reports = {}
    cases = ('screen', 'limit') if (folder / 'windows-limit.zip').is_file() else ('screen',)
    for label in cases:
        windows = folder / f'windows-{label}.zip'
        result = run_tool('r07b.py', windows, folder / 'target.jsonl')
        data = json.loads(result)
        reference = json.loads((folder / f'{label}-reference.json').read_text(encoding='utf-8'))
        if data != reference:
            raise ValueError(f'R07-B {label} differs from its byte-confirmed reference')
        with ZipFile(windows) as archive:
            for table in ('requests.csv', 'groups.csv', 'series.csv', 'routes.csv', 'preflight.csv'):
                if table not in archive.namelist():
                    continue
                rows = read_csv(io.StringIO(archive.read(table).decode('utf-8-sig')))
                if path_csv(HERE / 'r07b' / label / table) != rows:
                    raise ValueError(f'R07-B {label}/{table} differs from its Windows archive')
        window_rates = {f"{group['arm']}/{group['group']}": {
            role: vps.vps_interval(rows, group['start_utc'], group['end_utc']) for role, rows in logs.items()
        } for group in data['groups']}
        if window_rates != json.loads((folder / f'{label}-vps.json').read_text(encoding='utf-8')):
            raise ValueError(f'R07-B {label} VPS windows differ from their reference')
        reports[f'{label}.json'] = result
        reports[f'{label}-vps.json'] = json.dumps(window_rates, ensure_ascii=False, indent=2) + '\n'
    return reports


def round_seven_c(folder):
    windows = folder / 'windows.zip'
    args = [folder / 'target.jsonl', folder / 'negotiation.json', folder,
            '--r07b-analyzer', HERE / 'tools/r07b.py', '--r07-analyzer', HERE / 'tools/r07.py']
    witness = folder / 'cs-correlation.jsonl'
    if witness.is_file():
        args += ['--cs-correlation', witness]
    result = run_tool('r07c.py', windows, *args)
    expected = json.loads((folder / 'reference.json').read_text(encoding='utf-8'))
    if json.loads(result) != expected:
        raise ValueError('R07-C differs from the byte, interval, and authentication reference')
    with ZipFile(windows) as archive:
        for table in ('requests.csv', 'groups.csv', 'series.csv', 'routes.csv', 'preflight.csv', 'candidate.csv'):
            if table in archive.namelist():
                rows = read_csv(io.StringIO(archive.read(table).decode('utf-8-sig')))
                if path_csv(HERE / 'r07c' / table) != rows:
                    raise ValueError(f'R07-C {table} differs from its Windows archive')
    reports = {'screen.json': result}
    initial = folder / 'windows-initial.zip'
    if initial.is_file():
        separate = run_tool('r07c.py', initial, *args)
        expected_initial = json.loads((folder / 'initial-reference.json').read_text(encoding='utf-8'))
        if json.loads(separate) != expected_initial:
            raise ValueError('R07-C initial run differs from its partial-run reference')
        reports['initial.json'] = separate
    return reports


def round_seven_d(folder):
    args = [folder / 'target.jsonl', folder / 'negotiation.json', folder,
            '--gate-decisions', folder / 'gate-decisions.json',
            '--r07c-analyzer', HERE / 'tools/r07c.py', '--r07b-analyzer', HERE / 'tools/r07b.py',
            '--r07-analyzer', HERE / 'tools/r07.py']
    witness = folder / 'cs-correlation.jsonl'
    if witness.is_file():
        args += ['--cs-correlation', witness]
    reports = {}
    for label, windows_name, reference, table_dir in (
        ('screen', 'windows.zip', 'reference.json', HERE / 'r07d'),
        ('load', 'windows-load.zip', 'load-reference.json', HERE / 'r07d' / 'load'),
    ):
        windows = folder / windows_name
        result = run_tool('r07d.py', windows, *args)
        expected = json.loads((folder / reference).read_text(encoding='utf-8'))
        if json.loads(result) != expected:
            raise ValueError(f'R07-D {label} differs from its session, receipt, and load reference')
        with ZipFile(windows) as archive:
            for table in ('requests.csv', 'groups.csv', 'series.csv', 'routes.csv', 'preflight.csv', 'candidate.csv'):
                if table in archive.namelist():
                    rows = read_csv(io.StringIO(archive.read(table).decode('utf-8-sig')))
                    if path_csv(table_dir / table) != rows:
                        raise ValueError(f'R07-D {label}/{table} differs from its Windows archive')
        reports[f'{label}.json'] = result
    return reports


def recompute(label, folder):
    if label == 'R01':
        return {f'{alias}.txt': run_tool('r01-windows.py', folder / f'windows/{alias}.csv') for alias in ('CS', 'YT')}
    if label == 'R01-B':
        csv_path = folder / 'windows/coordinated.csv'
        return {'windows.txt': run_tool('r01-windows.py', csv_path),
                'watch.json': run_tool('r01b-watch.py', csv_path, '--cs', folder / 'watch/CS-live.jsonl',
                                       '--yt', folder / 'watch/YT-live.jsonl')}
    if label == 'R02':
        active = folder / 'windows-active.csv'
        resources = sorted((folder / 'vps').glob('resource-*.jsonl'))
        return {'active.txt': run_tool('r02-active.py', active), 'paths.json': run_tool('r02-paths.py', folder),
                'server.json': run_tool('analyze_server.py', '--measure', f'CS={folder / "cs-tcp.jsonl"}',
                                       '--measure', f'YT={folder / "yt-tcp.jsonl"}', '--windows', active,
                                       '--resources', *resources)}
    if label == 'R03':
        return round_three(folder)
    if label == 'R04':
        cases = ('initial', 'capture-start-failed', 'capture-followup')
        reports = {f'{case}-windows.txt': run_tool('r04-windows.py', folder / case / 'windows.zip') for case in cases}
        for case in ('initial', 'capture-followup'):
            reports[f'{case}-server.json'] = run_tool('r04-server.py', folder / case / 'vps')
        case = folder / 'capture-followup'
        reports['capture-followup-headers.json'] = run_tool(
            'r04-headers.py', '--windows', case / 'windows-headers.csv',
            '--server', case / 'vps/CS/server-headers.csv', '--server', case / 'vps/YT/server-headers.csv')
        return reports
    if label == 'R05':
        reports = {}
        for case in ('main', 'focused'):
            evidence = folder / case
            for alias in ('CS', 'YT'):
                (evidence / f'vps-{alias}.jsonl').rename(evidence / f'.{alias}-events.jsonl')
            reports[f'{case}.json'] = run_tool('r05.py', evidence / 'windows.zip', '--evidence-root', evidence)
        return reports
    if label == 'R06':
        return round_six(folder)
    if label == 'R07':
        return round_seven(folder)
    if label == 'R07-B':
        return round_seven_b(folder)
    if label == 'R07-C':
        return round_seven_c(folder)
    return round_seven_d(folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('round', nargs='?', choices=('all', *ROUNDS), default='all')
    parser.add_argument('--output', type=Path, help='Save detailed reports in this directory')
    args = parser.parse_args()
    labels = ROUNDS if args.round == 'all' else (args.round,)
    for label in labels:
        with TemporaryDirectory(prefix='vps-evidence-') as temporary:
            folder = Path(temporary)
            unpack(label, folder)
            reports = recompute(label, folder)
        if args.output:
            output = args.output / label
            output.mkdir(parents=True, exist_ok=True)
            for name, contents in reports.items():
                (output / name).write_text(contents, encoding='utf-8')
        detail = {'R06': 'five full reference matches and five combined-table matches',
                  'R07': 'target-confirmed reference and four CSV tables match',
                  'R07-B': f'{len(reports)} byte-confirmed and VPS reports match, with source CSV checks',
                  'R07-C': 'candidate, byte, time-window, and authentication evidence matches',
                  'R07-D': 'session, byte, load, and VPS evidence matches'
                  }.get(label, f'{len(reports)} reports')
        print(f'{label}: {detail}')


if __name__ == '__main__':
    main()
