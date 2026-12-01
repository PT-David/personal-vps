import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timedelta
import json
from pathlib import Path


def instant(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def windows_of(path):
    grouped = {}
    with path.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            key = (row["entry"], row["phase"], row["repetition"], row["group"])
            if key not in grouped:
                grouped[key] = (instant(row["group_start_utc"]), instant(row["group_end_utc"]))
    return grouped


def summarize(snapshots, start, end):
    span = [event for event in snapshots if start <= instant(event["utc"]) <= end]
    sockets = {}
    prior = {}
    per_peer_bytes = defaultdict(int)
    retrans_bytes = 0
    root_queues = Counter()
    max_active = 0
    for event in span:
        if event["error"]:
            continue
        root_queues.update(q["kind"] for q in event["qdisc"])
        current = {}
        max_active = max(max_active, len(event["sockets"]))
        for item in event["sockets"]:
            sid = item["socket"]
            sockets[sid] = item.get("cc", "unknown")
            data = item.get("bytes_sent", 0), item.get("bytes_retrans", 0)
            current[sid] = data
            before = prior.get(sid)
            if before:
                per_peer_bytes[item["peer"]] += max(0, data[0] - before[0])
                retrans_bytes += max(0, data[1] - before[1])
        prior = current
    peer_totals = sorted(per_peer_bytes.values(), reverse=True)
    return {
        "snapshots": len(span),
        "errors": sum(bool(event["error"]) for event in span),
        "congestion_control_sockets": dict(Counter(sockets.values())),
        "max_active_public_443": max_active,
        "observed_sent_bytes": sum(peer_totals),
        "observed_retrans_bytes": retrans_bytes,
        "peers_with_payload_delta": sum(value > 0 for value in peer_totals),
        "largest_peer_observed_bytes": peer_totals[0] if peer_totals else 0,
        "root_queues": dict(root_queues),
    }


def run(csv_path, watchers):
    events = {}
    for profile, path in watchers.items():
        if path.exists():
            events[profile] = [json.loads(line) for line in path.read_text().splitlines() if line]
    slack = timedelta(seconds=0.6)
    rows = []
    for (entry, phase, repeat, group), (start, end) in windows_of(csv_path).items():
        if entry not in events:
            continue
        row = summarize(events[entry], start - slack, end + slack)
        rows.append({"entry": entry, "phase": phase, "repeat": repeat, "group": group, **row})
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("csv", type=Path)
    parser.add_argument("--cs", type=Path, required=True)
    parser.add_argument("--yt", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.csv, {"CS": args.cs, "YT": args.yt}), indent=2))
