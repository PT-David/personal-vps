#!/usr/bin/env python3
"""Analyze windows-active.csv from R02-Windows.ps1 offline."""

import argparse
import csv
import math
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median


GROUP_KEY = ("endpoint", "test", "repetition", "group_start_utc")
ROW_KEY = ("operation", "stream", "ping_number")
REQUIRED = set(GROUP_KEY + ROW_KEY) | set("""
    result bytes_expected bytes_observed expected_cc observed_cc requested_pacing_mbps
    observed_pacing_bytes_s group_expected_streams group_ok_streams group_bytes group_mbps
    first_payload_ms ping_rtt_ms ping_overlaps_payload
""".split())
UNLIMITED = 2**64 - 1
RAW_FIELDS = GROUP_KEY + (
    "cap_mbps", "status", "data_ok", "data_expected", "group_bytes", "group_mbps",
    "first_payload_ms", "data_cc_and_pacing_bytes_s", "ping_cc_and_pacing_bytes_s",
    "rtt_valid", "rtt_overlap",
)


def integer(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def number(text):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value >= 0 else None


def format_value(value):
    return "" if value is None else f"{value:.3f}"


def format_readbacks(rows):
    return " / ".join(sorted({
        f"{row['observed_cc']}@{row['observed_pacing_bytes_s']}"
        for row in rows if row["observed_cc"] and row["observed_pacing_bytes_s"]
    }))


def read_csv(path, issues):
    groups = defaultdict(list)
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        missing = REQUIRED - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"Missing columns: {', '.join(sorted(missing))}")
        for row in reader:
            if None in row or any(row[field] is None for field in REQUIRED) or not all(row[k] for k in GROUP_KEY):
                issues.append(f"Line {reader.line_num} is malformed or truncated")
                continue
            groups[tuple(row[k] for k in GROUP_KEY)].append(row)
    return groups


def group_stats(key, rows, issues):
    endpoint, test, repeat, started = key
    label = f"{endpoint} {test} round {repeat} {started}"
    unique = {}
    conflicts = False
    for row in rows:
        row_key = tuple(row[k] for k in ROW_KEY)
        previous = unique.setdefault(row_key, row)
        if previous != row:
            conflicts = True
            issues.append(f"{label} has conflicting rows for {'/'.join(row_key)}")
    rows = list(unique.values())
    data = [row for row in rows if row["operation"] != "ping"]
    ping_connections = [row for row in rows if row["operation"] == "ping" and not row["ping_number"]]
    anchor = data[0] if data else rows[0]
    # Ping rows report their own uncapped pacing. The data socket identifies the group cap.
    cap = integer(anchor["requested_pacing_mbps"]) if data else None
    expected = integer(anchor["group_expected_streams"])
    group_ok = integer(anchor["group_ok_streams"])
    observed_bytes = integer(anchor["group_bytes"])
    measured_rate = number(anchor["group_mbps"])
    good_data = []
    for row in data:
        good_size = integer(row["bytes_expected"])
        acknowledged = (
            good_size is not None and good_size > 0
            and integer(row["bytes_observed"]) == good_size
            and row["observed_cc"] == row["expected_cc"]
            and cap is not None
            and integer(row["requested_pacing_mbps"]) == cap
            and integer(row["observed_pacing_bytes_s"]) == (UNLIMITED if cap == 0 else cap * 125_000)
        )
        if row["result"] == "ok" and acknowledged:
            good_data.append(row)
        elif row["result"] == "ok":
            issues.append(f"{label} data stream {row['stream']} has inconsistent byte or socket readback")
    for row in rows:
        if row["result"] != "ok":
            socket = f"ping {row['ping_number']}" if row["ping_number"] else f"{row['operation']} stream {row['stream']}"
            issues.append(f"{label} {socket} {row['result']}")

    pings = []
    overlap = []
    for row in rows:
        if row["operation"] != "ping" or not row["ping_number"] or row["result"] != "ok":
            continue
        rtt = number(row["ping_rtt_ms"])
        if rtt is None:
            issues.append(f"{label} ping {row['ping_number']} has invalid RTT")
            continue
        pings.append(rtt)
        if row["ping_overlaps_payload"].lower() == "true":
            overlap.append(rtt)

    status = "failed"
    if expected is not None and expected > 0:
        consistent = (
            len(data) == expected == group_ok == len(good_data)
            and {integer(row["stream"]) for row in data} == set(range(1, expected + 1))
            and all(row[f] == anchor[f] for row in data for f in
                    ("group_mbps", "group_bytes", "group_expected_streams", "group_ok_streams"))
            and observed_bytes == sum(integer(row["bytes_observed"]) for row in good_data)
            and measured_rate is not None and measured_rate > 0
        )
        if consistent and not conflicts:
            status = "complete"
        elif good_data or any((integer(row["bytes_observed"]) or 0) > 0 for row in data):
            status = "partial"
    elif expected == 0 and not data:
        ping_failures = any(row["result"] != "ok" for row in rows)
        if pings:
            status = "partial" if conflicts or ping_failures else "complete"
    if status != "complete" and expected != 0:
        issues.append(f"{label} data group {status} ({len(good_data)}/{expected} confirmed streams)")

    first = [value for row in data if (value := number(row["first_payload_ms"])) is not None]
    raw = dict(zip(GROUP_KEY, key))
    raw.update(
        cap_mbps=cap, status=status, data_ok=len(good_data), data_expected=expected,
        group_bytes=observed_bytes, group_mbps=anchor["group_mbps"] if measured_rate is not None else "",
        first_payload_ms=" / ".join(format_value(value) for value in first),
        data_cc_and_pacing_bytes_s=format_readbacks(data),
        ping_cc_and_pacing_bytes_s=format_readbacks(ping_connections),
        rtt_valid=len(pings), rtt_overlap=len(overlap),
    )
    return raw, measured_rate, first, pings, overlap


def emit_table(title, fields, rows):
    print(f"\n{title}")
    writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    writer.writerow(fields)
    writer.writerows(rows)


def report(source, raw_path):
    issues = []
    groups = read_csv(source, issues)
    details = []
    summaries = defaultdict(lambda: {"groups": 0, "complete": 0, "rates": [], "first": [],
                                     "rtt_all": [], "rtt_overlap": [], "rtt_primary": []})
    for key, rows in groups.items():
        raw, rate, first, pings, overlap = group_stats(key, rows, issues)
        details.append(raw)
        summary = summaries[raw["endpoint"], raw["test"], raw["cap_mbps"]]
        summary["groups"] += 1
        summary["rtt_all"].extend(pings)
        summary["rtt_overlap"].extend(overlap)
        if raw["status"] == "complete":
            summary["complete"] += 1
            if rate is not None:
                summary["rates"].append(rate)
            summary["first"].extend(first)
            summary["rtt_primary"].extend(pings if raw["test"] == "idle_rtt" else overlap)
    if raw_path:
        with raw_path.open("w", newline="", encoding="utf-8") as target:
            writer = csv.DictWriter(target, fieldnames=RAW_FIELDS)
            writer.writeheader()
            writer.writerows(details)

    emit_table("Raw groups", RAW_FIELDS, ([raw[field] for field in RAW_FIELDS] for raw in details))
    data_rows = []
    rtt_rows = []
    for (endpoint, test, cap), summary in summaries.items():
        if test != "idle_rtt":
            rates, first = summary["rates"], summary["first"]
            data_rows.append((endpoint, test, cap, summary["complete"], summary["groups"],
                              format_value(median(rates)) if rates else "", len(first),
                              format_value(median(first)) if first else ""))
        if test in ("idle_rtt", "own_load_down", "own_load_up", "pacing_down"):
            primary = summary["rtt_primary"]
            all_rtt = summary["rtt_all"]
            rtt_rows.append((endpoint, test, cap, len(primary), len(all_rtt), len(summary["rtt_overlap"]),
                             format_value(median(primary)) if primary else "",
                             format_value(max(primary)) if primary else "",
                             format_value(median(all_rtt)) if all_rtt else "",
                             format_value(max(all_rtt)) if all_rtt else ""))

    emit_table("Complete-transfer medians",
               ("endpoint", "test", "cap_mbps", "complete", "recorded", "median_mbps",
                "first_payload_n", "median_first_payload_after_ok_ms"), data_rows)
    emit_table("RTT on complete groups (idle or overlapping payload)",
               ("endpoint", "test", "cap_mbps", "rtt_used", "rtt_valid_any", "rtt_overlap_any",
                "median_rtt_ms", "max_rtt_ms", "median_all_valid_rtt_ms", "max_all_valid_rtt_ms"), rtt_rows)
    print("\nFailures and gaps")
    for issue in issues or ["None" if details else "No group rows found"]:
        print(f"  {issue}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path, help="windows-active.csv")
    parser.add_argument("--groups-csv", type=Path, help="Write the deduplicated groups as CSV")
    options = parser.parse_args()
    if options.groups_csv and options.csv.resolve() == options.groups_csv.resolve():
        parser.error("Use a separate file for the group export")
    try:
        report(options.csv, options.groups_csv)
    except (OSError, UnicodeError, csv.Error, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
