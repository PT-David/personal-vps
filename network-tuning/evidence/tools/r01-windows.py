#!/usr/bin/env python3
"""Summarize a Windows R01 collector CSV without dropping incomplete samples."""

import argparse
import csv
import math
from collections import defaultdict
from pathlib import Path
from statistics import median


STREAM_COUNTS = {"single": 1, "parallel4": 4, "small": 1}
LUNCH_PHASES = ("LUNCH-DIRECT", "LUNCH-CS", "LUNCH-YT")
PHASE_COUNTS = {**dict.fromkeys(LUNCH_PHASES, 3), "DIRECT": 3, "A": 3, "A1": 2, "B": 3, "A2": 1, "YT": 1}
MEASURES = ("single Mb/s", "parallel4 Mb/s", "small TTFB ms", "small total ms")
REQUIRED_FIELDS = set("""
    phase tun_state socks_port repetition group stream result curl_exit_code http_status
    download_bytes ttfb_seconds total_seconds group_start_utc group_end_utc
    group_streams group_ok_streams group_observed_mbps
""".split())


def finite_number(text, minimum):
    value = float(text)
    if not math.isfinite(value) or value < minimum:
        raise ValueError(f"number is out of range ({text!r})")
    return value


def read_groups(path, issues):
    groups = defaultdict(list)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        missing_fields = REQUIRED_FIELDS - set(reader.fieldnames or ())
        if missing_fields:
            raise ValueError(f"Missing columns: {', '.join(sorted(missing_fields))}")
        for row in reader:
            phase, group = row["phase"], row["group"]
            try:
                repetition = int(row["repetition"])
                stream_number = int(row["stream"])
                if phase not in PHASE_COUNTS or group not in STREAM_COUNTS:
                    raise ValueError
                if repetition < 1 or not 1 <= stream_number <= STREAM_COUNTS[group]:
                    raise ValueError
                if None in row or any(row[field] is None for field in REQUIRED_FIELDS):
                    raise ValueError
            except (TypeError, ValueError):
                issues.append(f"CSV line {reader.line_num} has an invalid or truncated sample")
                continue
            groups[phase, repetition, group].append(row)
    return groups


def group_values(rows, group, label, issues):
    count = STREAM_COUNTS[group]
    for row in rows:
        if row["result"] != "ok":
            curl = row["curl_exit_code"] or "—"
            http = row["http_status"] or "—"
            issues.append(f"{label} stream {row['stream']} {row['result']} (curl {curl}, HTTP {http})")

    values = {row["group_observed_mbps"] for row in rows}
    observed = next(iter(values)) if len(values) == 1 else ""
    successful = sum(row["result"] == "ok" for row in rows)
    if len(rows) != count or len({int(row["stream"]) for row in rows}) != count or successful != count:
        rate = f", observed {observed} Mb/s" if observed else ""
        issues.append(f"{label} incomplete ({successful}/{count} successful, recorded stream rows {len(rows)}{rate})")
        return {}
    if any(row["group_streams"] != str(count) or row["group_ok_streams"] != str(count) for row in rows):
        issues.append(f"{label} has inconsistent stream counts")
        return {}

    first = rows[0]
    try:
        if group == "parallel4":
            return {MEASURES[1]: finite_number(observed, 0.000001)}
        total = finite_number(first["total_seconds"], 0.000001)
        if group == "single":
            size = finite_number(first["download_bytes"], 1)
            return {MEASURES[0]: size * 8 / total / 1_000_000}
        ttfb = finite_number(first["ttfb_seconds"], 0)
        if ttfb > total:
            raise ValueError("TTFB exceeds total time")
        return {MEASURES[2]: ttfb * 1_000, MEASURES[3]: total * 1_000}
    except ValueError as error:
        issues.append(f"{label} has invalid metrics ({error})")
        return {}


def print_table(rows):
    print(f"{'Sample':<14}" + "".join(f"{measure:>18}" for measure in MEASURES))
    for label, cells in rows:
        print(f"{label:<14}" + "".join(f"{cells.get(measure, '—'):>18}" for measure in MEASURES))


def report(path):
    issues = []
    groups = read_groups(path, issues)
    samples, windows, repeats = defaultdict(dict), defaultdict(list), defaultdict(set)
    tun_states = {row["tun_state"] for rows in groups.values() for row in rows}
    proxy_ports = {row["socks_port"] for rows in groups.values() for row in rows if row["socks_port"]}
    if len(tun_states) > 1 or len(proxy_ports) > 1:
        raise ValueError("The CSV mixes TUN settings or SOCKS ports")
    if tun_states:
        tun, port = next(iter(tun_states)), next(iter(proxy_ports), "—")
        print(f"Run settings  TUN {tun}, SOCKS port {port}")

    colos = defaultdict(set)
    for (phase, repetition, group), rows in groups.items():
        repeats[phase].add(repetition)
        windows[phase].extend((row["group_start_utc"], row["group_end_utc"]) for row in rows)
        label = f"{phase}.{repetition} {group}"
        samples[phase, repetition].update(group_values(rows, group, label, issues))
        colos[phase].update(row["cloudflare_colo"] for row in rows if row.get("cloudflare_colo"))

    standalone = next((phase for phase in PHASE_COUNTS
                       if path.name.startswith((f"R01-{phase}-tun-", f"R01-B-{phase}-tun-"))), None)
    coordinated = "A1-B-A2" in path.name or (standalone is None and bool(repeats.keys() & {"A1", "A2", "B"}))
    planned = {"A1", "B", "A2"} if coordinated else {standalone or next(iter(repeats), "A")}
    if repeats.keys() & set(LUNCH_PHASES):
        planned.update(LUNCH_PHASES)
    phases = [phase for phase in PHASE_COUNTS if phase in planned or phase in repeats]

    print("\nPhase coverage")
    for phase in phases:
        expected = set(range(1, PHASE_COUNTS[phase] + 1))
        seen = repeats[phase]
        expected_groups = ("single",) if phase in LUNCH_PHASES else STREAM_COUNTS
        expected_measures = 1 if phase in LUNCH_PHASES else len(MEASURES)
        complete = sum(len(samples[phase, repetition]) == expected_measures for repetition in seen)
        print(f"  {phase} {len(seen)}/{len(expected)} repetitions present, {complete} complete")
        if windows[phase]:
            start = min(start for start, _ in windows[phase])
            end = max(end for _, end in windows[phase])
            print(f"    {start} to {end}")
        if colos[phase]:
            print(f"    Cloudflare colo {', '.join(sorted(colos[phase]))}")
        for repetition in sorted(expected - seen):
            issues.append(f"{phase}.{repetition} missing repetition")
        for repetition in sorted(seen - expected):
            issues.append(f"{phase}.{repetition} unexpected repetition")
        for repetition in sorted(seen):
            for group in expected_groups:
                if (phase, repetition, group) not in groups:
                    issues.append(f"{phase}.{repetition} {group} missing group")

    print("\nRaw samples")
    print_table((f"{phase}.{repetition}", {key: f"{value:.3f}" for key, value in samples[phase, repetition].items()})
                for phase in phases for repetition in sorted(repeats[phase]))

    print("\nMedian (sample count)")
    selections = [(phase, {phase}) for phase in phases]
    if coordinated:
        selections.insert(0, ("A (pooled)", {"A1", "A2"}))
    summary = []
    for label, selected in selections:
        cells = {}
        for measure in MEASURES:
            values = [values[measure] for (phase, _), values in samples.items() if phase in selected and measure in values]
            if values:
                cells[measure] = f"{median(values):.3f} ({len(values)})"
        summary.append((label, cells))
    print_table(summary)

    print("\nFailures and gaps")
    for issue in issues or ["None"]:
        print(f"  {issue}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path, help="CSV from R01-Windows.ps1")
    args = parser.parse_args()
    try:
        report(args.csv)
    except (OSError, UnicodeError, ValueError, csv.Error) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
