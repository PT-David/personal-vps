#!/usr/bin/env python3
"""Summarize an R04 Windows results ZIP without extracting or changing it."""

import argparse
import csv
import io
import json
import math
import re
from collections import Counter
from datetime import datetime
from pathlib import Path, PurePosixPath
from statistics import median
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile


LIMITS = {
    "run-manifest.json": 64 * 1024,
    "windows-controlled.csv": 512 * 1024,
    "windows-controlled-rtt.csv": 2 * 1024 * 1024,
    "windows-proxy.csv": 256 * 1024,
    "windows-headers.csv": 32 * 1024 * 1024,
    "windows-pktmon-health.csv": 256 * 1024,
}
CONTROL = """endpoint phase arm trial pair operation start_utc end_utc bytes_expected
    bytes_received_or_sent result complete requested_pacing_mbps observed_pacing_bytes_s
    expected_cc observed_cc observed_payload_mbps cs_cap_basis cs_pretest_median_mbps""".split()
PING = """endpoint phase arm trial pair requested_pacing_mbps ping_number result
    overlaps_payload rtt_ms""".split()
PROXY = """endpoint_selected sample start_utc end_utc result complete bytes_expected
    bytes_received http_status http_version ttfb_seconds total_seconds observed_receive_mbps
    cloudflare_colo small_started_during_large_process core_remote_443_witness core_remote_443_count""".split()
WIRE_RESULTS = set("""ok timeout truncated_download upload_unconfirmed request_rejected_or_closed
    invalid_server_ack unexpected_congestion_control unexpected_pacing_limit connection_refused
    connection_reset network_unreachable socket_error io_error""".split())
PROXY_RESULTS = set("""ok process_start_error process_timeout curl_timeout curl_error
    missing_curl_metrics unexpected_http size_mismatch""".split())
CAP_BASES = set("""cs_complete_median_80pct cs_partial_median_80pct cs_min_no_usable_pretest
    cs_min_not_clear_below_pretest yt_fixed_2""".split())
PHASES = {"proxy-CS", "proxy-YT", "capture-start", "controlled-CS", "controlled-YT", "capture-stop"}
ARMS = "ABBABAAB"
UNLIMITED = 2**64 - 1


def load_zip(path):
    if path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("ZIP exceeds the 64 MiB input limit.")
    with ZipFile(path) as archive:
        infos = archive.infolist()
        if len(infos) > 24:
            raise ValueError("ZIP has too many entries.")
        selected = {}
        for entry in infos:
            name = PurePosixPath(entry.filename.replace("\\", "/"))
            if name.is_absolute() or ".." in name.parts or any(":" in part for part in name.parts):
                raise ValueError("ZIP has an unsafe entry path.")
            if entry.is_dir() or name.name not in LIMITS:
                continue
            if name.name in selected:
                raise ValueError(f"ZIP contains duplicate {name.name} entries.")
            if (entry.file_size > LIMITS[name.name] or entry.flag_bits & 1
                    or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED)):
                raise ValueError(f"ZIP contains an unsupported or oversized {name.name} entry.")
            selected[name.name] = entry
        texts = {}
        for name, entry in selected.items():
            if name in ("windows-headers.csv", "windows-pktmon-health.csv"):
                continue
            with archive.open(entry) as source:
                content = source.read(LIMITS[name] + 1)
            if len(content) > LIMITS[name]:
                raise ValueError(f"ZIP contains an oversized {name} entry.")
            texts[name] = content.decode("utf-8-sig")
    if not texts:
        raise ValueError("ZIP contains no recognized R04 manifest or transfer data.")
    return texts


def read_rows(texts, name, required, issues):
    if name not in texts:
        issues.append(f"{name} is absent.")
        return []
    reader = csv.DictReader(io.StringIO(texts[name]))
    if not set(required) <= set(reader.fieldnames or ()):
        issues.append(f"{name} has an unexpected schema.")
        return []
    rows = []
    for index, row in enumerate(reader, start=1):
        if index > 4096:
            raise ValueError(f"{name} exceeds the 4,096 row limit.")
        if None in row or any(row[field] is None for field in required):
            issues.append(f"{name} has a malformed row at line {reader.line_num}.")
        else:
            rows.append({key: row[key] for key in required})
    return rows


def integer(text):
    value = str(text)
    return int(value) if re.fullmatch(r"[0-9]{1,20}", value) else None


def number(text):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and 0 <= value <= 10_000_000 else None


def stamp(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,7})?(?:Z|[+-]\d{2}:\d{2})", value
    ):
        return "—"
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).isoformat(timespec="milliseconds")
    except ValueError:
        return "—"


def known(value, options):
    return value if isinstance(value, str) and value in options else "unrecognized"


def metric(value):
    return "—" if value is None else f"{value:.3f}"


def time_window(rows):
    starts = [stamp(row["start_utc"]) for row in rows if stamp(row["start_utc"]) != "—"]
    ends = [stamp(row["end_utc"]) for row in rows if stamp(row["end_utc"]) != "—"]
    return f"{min(starts, default='—')} to {max(ends, default='—')}"


def report_manifest(texts, issues):
    print("Manifest")
    if "run-manifest.json" not in texts:
        issues.append("run-manifest.json is absent.")
        return
    try:
        record = json.loads(texts["run-manifest.json"])
    except (ValueError, RecursionError):
        issues.append("run-manifest.json could not be parsed.")
        return
    if not isinstance(record, dict):
        issues.append("run-manifest.json has an unexpected schema.")
        return
    print(f"  Taipei start {stamp(record.get('actual_start_taipei'))}")
    print(f"  UTC window {stamp(record.get('actual_start_utc'))} to {stamp(record.get('finished_utc'))}")
    print(f"  Stage outcome {known(record.get('outcome'), {'executed', 'partial'})}")
    print(f"  TUN Off confirmation {'recorded' if record.get('tun_off_confirmed') is True else 'unavailable'}")
    phases = record.get("phases", [])
    if not isinstance(phases, list):
        issues.append("Manifest phases are malformed.")
        return
    for phase in phases:
        if isinstance(phase, dict) and known(phase.get("phase"), PHASES) != "unrecognized":
            print(f"  {phase['phase']} {known(phase.get('status'), {'executed', 'failed'})} "
                  f"{stamp(phase.get('start_utc'))} to {stamp(phase.get('finish_utc'))}")


def control_identity(row):
    endpoint, phase, arm = row["endpoint"], row["phase"], row["arm"]
    trial, pair = integer(row["trial"]), integer(row["pair"])
    if phase == "matched" and endpoint in ("CS", "YT") and trial in range(1, 9):
        if arm == ARMS[trial - 1] and pair == (trial + 1) // 2 and row["operation"] == "down":
            return endpoint, phase, trial, arm, pair, (2_097_152 if endpoint == "CS" else 1_048_576)
    if phase == "pretest" and endpoint == "CS" and arm == "A" and trial in range(1, 4) and row["operation"] == "down":
        return endpoint, phase, trial, arm, 0, 2_097_152
    if phase == "tw_reference" and endpoint == "TW" and arm == "A" and trial in range(1, 5) and row["operation"] == "up":
        size = integer(row["bytes_expected"])
        if size is not None and 16_384 <= size <= 4_194_304:
            return endpoint, phase, trial, arm, 0, size
    return None


def report_control(rows, pings, issues):
    trials = {}
    conflicts = set()
    for row in rows:
        key = control_identity(row)
        if key is None:
            issues.append("An unexpected controlled trial label, arm, pair, or operation was skipped.")
            continue
        prior = trials.setdefault(key, row)
        if prior != row:
            conflicts.add(key)
    for key in conflicts:
        issues.append(f"{key[0]} {key[1]} trial {key[2]} has conflicting rows and was excluded.")
        trials.pop(key)
    if not trials:
        return

    ping_data = {}
    duplicate_pings = set()
    for row in pings:
        if row["endpoint"] not in ("CS", "YT") or row["phase"] != "matched":
            continue
        trial, seq = integer(row["trial"]), integer(row["ping_number"])
        if trial not in range(1, 9) or seq not in range(1, 33):
            continue
        key = row["endpoint"], trial, seq
        prior = ping_data.setdefault(key, row)
        if prior != row:
            duplicate_pings.add(key)
    for key in duplicate_pings:
        issues.append(f"{key[0]} trial {key[1]} has a conflicting PING sample.")
        ping_data.pop(key)

    print(f"\nControlled test window {time_window(list(trials.values()))}")
    print("  Complete requires the full byte count and expected socket readbacks.")
    for endpoint in ("CS", "YT", "TW"):
        endpoint_rows = [(key, row) for key, row in trials.items() if key[0] == endpoint]
        if not endpoint_rows:
            continue
        print(f"\n{endpoint} controlled trials")
        caps = {integer(row["requested_pacing_mbps"]) for key, row in endpoint_rows if key[1] == "matched" and key[3] == "B"}
        approved = {2} if endpoint == "YT" else set(range(2, 9))
        fixed_cap = next(iter(caps)) if len(caps) == 1 and caps <= approved else None
        if caps and fixed_cap is None:
            issues.append(f"{endpoint} has invalid or inconsistent B pacing requests.")
        if fixed_cap is not None:
            print(f"  B request {fixed_cap} Mb/s")
        if endpoint == "CS":
            selection = {(row["cs_cap_basis"], row["cs_pretest_median_mbps"]) for key, row in endpoint_rows
                         if key[1] == "matched" and row["cs_cap_basis"]}
            for basis, estimate in sorted(selection):
                print(f"  CS cap basis {known(basis, CAP_BASES)}, pretest estimate {metric(number(estimate))} Mb/s")
        comparisons = {}
        overlap = {"A": [], "B": []}
        overlap_trials = {"A": 0, "B": 0}
        for key, row in sorted(endpoint_rows, key=lambda item: (item[0][1] != "pretest", item[0][2])):
            _, phase, trial, arm, pair, size = key
            received = integer(row["bytes_received_or_sent"])
            cap = integer(row["requested_pacing_mbps"])
            ack = integer(row["observed_pacing_bytes_s"])
            rate = number(row["observed_payload_mbps"])
            cc = known(row["observed_cc"], {"bbr", "cubic"})
            result = known(row["result"], WIRE_RESULTS)
            verified = cap == (fixed_cap if arm == "B" else 0) and cap is not None and (
                ack == (UNLIMITED if cap == 0 else cap * 125_000)
                and cc != "unrecognized" and cc == row["expected_cc"]
            )
            complete = (result == "ok" and row["complete"].lower() == "true" and
                        integer(row["bytes_expected"]) == received == size and verified and rate is not None and rate > 0)
            if result == "ok" and not complete:
                issues.append(f"{endpoint} {phase} trial {trial} reported success with inconsistent bytes, rate, or readback.")
            state = "complete" if complete else "partial" if received else "failed"
            pace_label = "unlimited" if ack == UNLIMITED else str(ack) if ack is not None else "—"
            print(f"  {phase} {trial} {arm} {state}/{result}, {received if received is not None else '—'}/{size} B, "
                  f"observed {metric(rate)} Mb/s, readback {cc}@{pace_label} B/s")
            if phase != "matched":
                continue
            comparisons[trial] = (state, rate if complete else None)
            trial_rtt = []
            for (ping_endpoint, ping_trial, _), ping in ping_data.items():
                if (ping_endpoint == endpoint and ping_trial == trial and ping["arm"] == arm and
                        integer(ping["pair"]) == pair and integer(ping["requested_pacing_mbps"]) == cap and
                        ping["result"] == "ok" and ping["overlaps_payload"].lower() == "true"):
                    rtt = number(ping["rtt_ms"])
                    if rtt is not None:
                        trial_rtt.append(rtt)
            if trial_rtt:
                overlap[arm].extend(trial_rtt)
                overlap_trials[arm] += 1
        if endpoint == "TW":
            continue
        if len(comparisons) != len(ARMS):
            issues.append(f"{endpoint} matched trials recorded {len(comparisons)}/{len(ARMS)}.")
        for arm in "AB":
            records = [comparisons[i] for i in comparisons if ARMS[i - 1] == arm]
            counts = Counter(state for state, _ in records)
            rates = [rate for _, rate in records if rate is not None]
            print(f"  {arm} complete {counts['complete']}/4, partial {counts['partial']}, failed {counts['failed']}, "
                  f"missing {4 - len(records)}, complete median {metric(median(rates) if rates else None)} Mb/s")
            rtt = overlap[arm]
            print(f"  {arm} overlapping PING {len(rtt)} valid samples across {overlap_trials[arm]}/4 trials, "
                  f"median/max {metric(median(rtt) if rtt else None)}/{metric(max(rtt) if rtt else None)} ms")
        deltas = []
        for index in range(0, len(ARMS), 2):
            pair = {ARMS[i - 1]: comparisons.get(i, ("missing", None)) for i in (index + 1, index + 2)}
            a_status, a_rate = pair["A"]
            b_status, b_rate = pair["B"]
            if a_rate is not None and b_rate is not None:
                deltas.append(b_rate - a_rate)
                print(f"  Pair {index // 2 + 1} A {metric(a_rate)}, B {metric(b_rate)}, B−A {b_rate-a_rate:+.3f} Mb/s")
            else:
                print(f"  Pair {index // 2 + 1} A {a_status}, B {b_status}")
        print(f"  Complete pairs {len(deltas)}/4, median paired B−A {metric(median(deltas) if deltas else None)} Mb/s")


def report_proxy(rows, issues):
    print(f"\nSOCKS proxy reference window {time_window(rows)}")
    for endpoint in ("CS", "YT"):
        found = {}
        for row in rows:
            sample = row["sample"]
            if row["endpoint_selected"] == endpoint and sample in ("large_1", "large_2", "small_at_large_1_onset"):
                prior = found.setdefault(sample, row)
                if prior != row:
                    issues.append(f"{endpoint} proxy {sample} has conflicting rows.")
                    found[sample] = None
        large = []
        witnessed = []
        for sample in ("large_1", "small_at_large_1_onset", "large_2"):
            row = found.get(sample)
            if row is None:
                issues.append(f"{endpoint} proxy {sample} is absent or conflicting.")
                continue
            size = 16_000 if sample.startswith("small") else 2_000_000
            received = integer(row["bytes_received"])
            status = known(row["result"], PROXY_RESULTS)
            rate = number(row["observed_receive_mbps"])
            ttfb = number(row["ttfb_seconds"])
            total = number(row["total_seconds"])
            colo = row["cloudflare_colo"] if re.fullmatch(r"[A-Z]{3}", row["cloudflare_colo"]) else "—"
            witness = known(row["core_remote_443_witness"], {"matched", "multiple", "other_remote", "unknown"})
            witness_count = integer(row["core_remote_443_count"])
            complete = (status == "ok" and row["complete"].lower() == "true" and
                        row["http_status"] == "200" and row["http_version"] == "1.1" and
                        integer(row["bytes_expected"]) == received == size and
                        rate is not None and rate > 0 and total is not None and total > 0 and
                        ttfb is not None and ttfb <= total)
            if status == "ok" and not complete:
                issues.append(f"{endpoint} proxy {sample} reported success with inconsistent bytes or HTTP metrics.")
            if complete and sample.startswith("large"):
                large.append(rate)
                if witness == "matched":
                    witnessed.append(rate)
            state = "complete" if complete else "partial" if received else "failed"
            onset = ""
            if size == 16_000:
                onset = f", began during large process {known(row['small_started_during_large_process'].lower(), {'true','false'})}"
            print(f"  {endpoint} {sample} {state}/{status}, {received if received is not None else '—'}/{size} B, "
                  f"{metric(rate)} Mb/s, TTFB {metric(ttfb * 1000 if ttfb is not None else None)} ms, "
                  f"Cloudflare {colo}, core-443 {witness} ({witness_count if witness_count is not None else '—'} remotes){onset}")
        print(f"  {endpoint} large HTTP complete {len(large)}/2, median {metric(median(large) if large else None)} Mb/s, "
              f"matched core evidence on {len(witnessed)}/{len(large)} complete samples")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip", type=Path, help="R04 Windows results ZIP")
    args = parser.parse_args()
    try:
        texts = load_zip(args.zip)
        issues = []
        report_manifest(texts, issues)
        controls = read_rows(texts, "windows-controlled.csv", CONTROL, issues)
        pings = read_rows(texts, "windows-controlled-rtt.csv", PING, issues)
        proxy = read_rows(texts, "windows-proxy.csv", PROXY, issues)
        report_control(controls, pings, issues)
        report_proxy(proxy, issues)
        print("\nGaps and integrity checks")
        for issue in dict.fromkeys(issues or ["None flagged."]):
            print(f"  {issue}")
    except (BadZipFile, OSError, UnicodeError, csv.Error, RuntimeError):
        parser.error("Could not read a supported R04 results ZIP.")
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
