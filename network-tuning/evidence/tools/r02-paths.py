#!/usr/bin/env python3
"""Summarize the R02 Windows diagnostics CSVs as privacy-filtered JSON."""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
from itertools import combinations, pairwise
import json
import math
from pathlib import Path
import re
from statistics import median


TARGETS = {"CS", "YT", "TW"}
NETWORK_TARGETS = TARGETS | {"default_ipv4", "default_ipv6"}
SCHEMAS = {
    "path": "utc round target target_id icmp_status icmp_rtt_ms icmp_reply_ttl tcp_port tcp_status tcp_connect_ms",
    "route": "utc target target_id reason status hop hop_id",
    "network": "utc stage target family status interface_index interface_media route_prefix_length next_hop_id route_metric interface_metric dns_server_ids source_address_id",
    "dns": "utc action resolvers status dns_ms answer_ids forced_id actual_id http_status curl_exit total_seconds cf_ray_colo trace_colo",
}


def load_csv(directory, kind):
    path = directory / f"windows-{kind}.csv"
    schema = set(SCHEMAS[kind].split())
    try:
        with path.open(encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source, strict=True)
            if not schema.issubset(reader.fieldnames or ()):
                return [], {"status": "invalid_header"}
            rows = []
            incomplete = 0
            for row in reader:
                if None in row or any(row.get(key) is None for key in schema):
                    incomplete += 1
                else:
                    rows.append(row)
            return rows, {"status": "read", "rows": len(rows), "incomplete_rows": incomplete}
    except FileNotFoundError:
        return [], {"status": "missing"}
    except (UnicodeError, csv.Error):
        return [], {"status": "invalid_csv"}
    except OSError:
        return [], {"status": "unreadable"}


def code(value):
    if not value:
        return None
    return value if re.fullmatch(r"[a-zA-Z][a-zA-Z_0-9]{0,63}", value) else "other"


def address_id(value):
    return value if value and re.fullmatch(r"v[46]-[0-9]{3,6}", value) else None


def address_ids(value):
    return list(dict.fromkeys(masked for part in value.split("|") if (masked := address_id(part))))


def timestamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.utcoffset() is not None else None
    except (OverflowError, ValueError):
        return None


def iso(value):
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z") if value else None


def duration(start, end):
    return round((end - start).total_seconds(), 3) if start and end and end >= start else None


def integer(value):
    return int(value) if value and re.fullmatch(r"[0-9]{1,12}", value) else None


def seconds(value):
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) and parsed >= 0 else None


def span(values):
    return {"n": len(values), "min": min(values), "median": median(values), "max": max(values)} if values else {"n": 0}


def failures(rows, field, success):
    return dict(Counter(code(row[field]) or "missing_status" for row in rows if row[field].lower() != success))


def summarize_paths(rows):
    targets = defaultdict(list)
    for row in rows:
        if row["target"] in TARGETS:
            targets[row["target"]].append(row)

    output = {}
    for target, samples in sorted(targets.items()):
        icmp_success = [row for row in samples if row["icmp_status"].lower() == "success"]
        tcp_success = [row for row in samples if row["tcp_status"].lower() == "ok"]
        rtts = [value for row in icmp_success if (value := integer(row["icmp_rtt_ms"])) is not None]
        ttls = sorted({value for row in icmp_success if (value := integer(row["icmp_reply_ttl"])) is not None and 1 <= value <= 255})
        connects = [value for row in tcp_success if (value := integer(row["tcp_connect_ms"])) is not None]
        times = sorted(stamp for row in samples if (stamp := timestamp(row["utc"])) is not None)
        output[target] = {
            "rows": len(samples),
            "first_utc": iso(times[0]) if times else None,
            "last_utc": iso(times[-1]) if times else None,
            "span_seconds": duration(times[0], times[-1]) if len(times) > 1 else None,
            "icmp": {"successful": len(icmp_success), "rtt_ms": span(rtts), "reply_ttls": ttls,
                     "failures": failures(samples, "icmp_status", "success")},
            "tcp": {"ports": sorted({port for row in samples if (port := integer(row["tcp_port"])) is not None and 1 <= port <= 65535}),
                    "successful": len(tcp_success), "connect_ms": span(connects),
                    "failures": failures(samples, "tcp_status", "ok")},
        }
        if target == "YT":
            jumps = [abs(after - before) for before, after in pairwise(rtts)]
            output[target]["icmp"]["consecutive_successful_rtt_deltas_ms"] = {
                "n": len(jumps), "max": max(jumps, default=None), "at_least_50_ms": sum(delta >= 50 for delta in jumps),
            }
    return output


def summarize_routes(rows, available):
    groups = defaultdict(list)
    for row in rows:
        if row["target"] in TARGETS:
            key = iso(timestamp(row["utc"])), row["target"], code(row["reason"]), address_id(row["target_id"])
            groups[key].append(row)
    snapshots = []
    for (utc, target, reason, identifier), samples in groups.items():
        status = samples[0]["destination_replied"].lower() if samples[0].get("destination_replied") else None
        hops = [(hop, address_id(row["hop_id"])) for row in samples if (hop := integer(row["hop"])) is not None]
        hops.sort(key=lambda entry: entry[0])
        snapshots.append({
            "utc": utc, "target": target, "reason": reason, "target_id": identifier,
            "status": code(samples[0]["status"]), "destination_replied": {"true": True, "false": False}.get(status),
            "parsed_hops": len(hops), "responding_hops": sum(identifier is not None for _, identifier in hops) if hops else None,
            "hop_ids": [{"hop": hop, "id": identifier} for hop, identifier in hops],
        })
    return {
        "baseline": sum(row["reason"] == "baseline" for row in snapshots) if available else None,
        "yt_triggered": sum(row["target"] == "YT" and row["reason"] == "yt_rtt_change_50ms" for row in snapshots) if available else None,
        "trace_failures": dict(Counter(row["status"] or "missing_status" for row in snapshots if row["status"] != "parsed")) if available else None,
        "snapshots": snapshots,
    }


def summarize_network(rows):
    seen = []
    for row in rows:
        if row["target"] not in NETWORK_TARGETS or row["stage"] not in {"start", "end"}:
            continue
        media = row["interface_media"]
        seen.append({
            "utc": iso(timestamp(row["utc"])), "stage": row["stage"], "target": row["target"],
            "family": code(row["family"]), "status": code(row["status"]),
            "interface_index": integer(row["interface_index"]),
            "interface_media": media if media in {"802.3", "802.11"} else code(media),
            "interface_state": code(row.get("interface_state")), "route_prefix_length": integer(row["route_prefix_length"]),
            "route_metric": integer(row["route_metric"]), "interface_metric": integer(row["interface_metric"]),
            "next_hop_id": address_id(row["next_hop_id"]), "source_address_id": address_id(row["source_address_id"]),
            "dns_config_status": code(row.get("dns_config_status")), "dns_server_ids": address_ids(row["dns_server_ids"]),
        })
    return seen


def summarize_dns(rows):
    queries, pinned = [], []
    known_resolvers = {"system", "public_cloudflare", "public_google"}
    for row in rows:
        resolvers = [part for part in row["resolvers"].split("|") if part in known_resolvers]
        if row["action"] == "dns_a":
            if len(resolvers) == 1:
                queries.append({"resolver": resolvers[0], "status": code(row["status"]),
                                "duration_ms": integer(row["dns_ms"]), "answer_ids": address_ids(row["answer_ids"])})
        elif row["action"] == "https_resolve":
            forced, actual = address_id(row["forced_id"]), address_id(row["actual_id"])
            pinned.append({
                "resolvers": resolvers, "status": code(row["status"]), "forced_id": forced, "actual_id": actual,
                "match": forced == actual if forced and actual else None, "http_status": integer(row["http_status"]),
                "curl_exit": integer(row["curl_exit"]), "total_seconds": seconds(row["total_seconds"]),
                "cf_ray_colo": row["cf_ray_colo"] if re.fullmatch(r"[A-Z]{3}", row["cf_ray_colo"]) else None,
                "trace_colo": row["trace_colo"] if re.fullmatch(r"[A-Z]{3}", row["trace_colo"]) else None,
            })
    comparable = [entry for entry in queries if entry["status"] == "ok" and entry["answer_ids"]]
    overlaps = [{"resolvers": [a["resolver"], b["resolver"]], "shared_ids": sorted(set(a["answer_ids"]) & set(b["answer_ids"]))}
                for a, b in combinations(comparable, 2) if a["resolver"] != b["resolver"]]
    return {"queries": queries, "resolver_overlaps": overlaps, "pinned_https": pinned,
            "query_failures": dict(Counter(row["status"] or "missing_status" for row in queries if row["status"] != "ok")),
            "https_failures": dict(Counter(row["status"] or "missing_status" for row in pinned if row["status"] != "ok"))}


def analyze(directory):
    data, evidence = {}, {}
    for kind in SCHEMAS:
        data[kind], evidence[kind] = load_csv(directory, kind)
    paths = summarize_paths(data["path"])
    network = summarize_network(data["network"])
    path_times = sorted(stamp for row in data["path"] if row["target"] in TARGETS and (stamp := timestamp(row["utc"])) is not None)
    network_times = {stage: min((timestamp(row["utc"]) for row in network if row["stage"] == stage and row["utc"]), default=None)
                     for stage in ("start", "end")}
    return {
        "files": evidence,
        "observed_path_span_seconds": duration(path_times[0], path_times[-1]) if len(path_times) > 1 else None,
        "observed_network_span_seconds": duration(network_times["start"], network_times["end"]),
        "paths": paths, "network": network,
        "network_failures": dict(Counter(row["status"] or "missing_status" for row in network if row["status"] != "ok"))
        if evidence["network"]["status"] == "read" else None,
        "routes": summarize_routes(data["route"], evidence["route"]["status"] == "read"),
        "dns": summarize_dns(data["dns"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Windows run directory containing the windows-*.csv files")
    args = parser.parse_args()
    print(json.dumps(analyze(args.directory), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
