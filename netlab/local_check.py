"""One-shot Windows diagnostics with an allow-listed shareable JSON result."""
from concurrent.futures import TimeoutError as JobTimeout
import json
from pathlib import Path
import platform
import sys
import time

from probes import ProcessGroup, background, utc_now
from windows_metrics import METHODS, query_windows, trace_details, unavailable_query


HELPER = Path(__file__).with_name("windows_native.py")
KINDS = tuple(METHODS)
CHILD_SECONDS = 4.5
EMPTY_CHILD = (
    "import time; "
    "print('{\"event\":\"entry\",\"ns\":%d}' % time.monotonic_ns(), flush=True); "
    "print('{\"event\":\"return\",\"ns\":%d}' % time.monotonic_ns(), flush=True)"
)
REFERENCE_SCRIPT = r"""
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$ErrorActionPreference = 'Stop'
$stats = @{}
Get-NetAdapterStatistics | ForEach-Object { $stats[$_.Name] = $_ }
$rows = @(Get-NetAdapter | ForEach-Object {
    $s = $stats[$_.Name]
    if ($null -ne $s -and $null -ne $s.ReceivedBytes -and $null -ne $s.SentBytes) {
        [pscustomobject]@{id = ([string]$_.InterfaceGuid).Trim('{}').ToLowerInvariant()
                         rx = $s.ReceivedBytes; tx = $s.SentBytes}
    }
})
[pscustomobject]@{ rows = $rows } | ConvertTo-Json -Depth 3 -Compress
"""


def direct(kind, processes, seconds=1.75):
    trace = {}
    deadline = time.monotonic() + seconds
    future = background(query_windows, kind, 0, processes, seconds=seconds, deadline=deadline, trace=trace)
    try:
        return future.result(timeout=seconds)
    except JobTimeout:
        return unavailable_query(kind, "timeout", seconds=seconds, reason="parent_deadline",
                                 attempts=int(bool(trace)), trace=trace)


def counters_delta(before, after):
    earlier = {row["id"]: row for row in before["rows"]}
    comparable = changed = 0
    for row in after["rows"]:
        old = earlier.get(row["id"])
        if old is None or any(row[key] < old[key] for key in ("rx", "tx")):
            continue
        comparable += 1
        changed += any(row[key] > old[key] for key in ("rx", "tx"))
    return {"comparable_interfaces": comparable, "changed_interfaces": changed}


def diagnostic_child(kind, trace, processes):
    command = ([sys.executable, "-B", "-c", EMPTY_CHILD] if kind == "empty" else
               [sys.executable, "-B", str(HELPER), kind, "0", "--trace"])
    code, payload, stopped = processes.run(command, CHILD_SECONDS, trace=trace)
    trace["parent_return"] = time.monotonic_ns()
    events = {}
    result = {}
    for line in payload.splitlines():
        try:
            event = json.loads(line)
            if event["event"] not in {"entry", "dll_begin", "dll_end", "api_begin", "api_end", "decode_end", "return"}:
                continue
            events[event["event"]] = int(event["ns"])
            if event["event"] == "return":
                result = event.get("result", {})
        except (KeyError, TypeError, ValueError, UnicodeError):
            continue
    parent = trace.copy()
    timings = trace_details(events)
    intervals = (
        ("create_s", parent.get("spawn_begin"), parent.get("spawn_return")),
        ("startup_to_entry_s", parent.get("spawn_begin"), events.get("entry")),
        ("return_to_parent_s", events.get("return"), parent.get("parent_return")),
    )
    return {"kind": kind, "status": stopped or (result.get("status", "ok") if code == 0 and "return" in events else "failed"),
            "reason": stopped or result.get("reason"), "exit": code, "system_code": result.get("system_code"),
            "parent_events_ns": parent, **timings,
            **{name: (end - begin) / 1e9 if begin is not None and end is not None else None
               for name, begin, end in intervals}}


def compare_helpers(kinds, processes, *, concurrent=False):
    def start(kind):
        trace = {}
        return kind, trace, background(diagnostic_child, kind, trace, processes)

    def read(job):
        kind, trace, future = job
        try:
            return future.result(timeout=CHILD_SECONDS + 0.35)
        except JobTimeout:
            return {"kind": kind, "status": "timeout", "reason": "parent_deadline",
                    "parent_events_ns": trace.copy(), **trace_details({})}

    if concurrent:
        return [read(job) for job in [start(kind) for kind in kinds]]
    return [read(start(kind)) for kind in kinds]


def adapter_reference(processes):
    first = direct("counters", processes)
    code, payload, stopped = processes.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", REFERENCE_SCRIPT], 12
    )
    last = direct("counters", processes)
    if first["status"] != "ok" or last["status"] != "ok":
        return {"status": "not_measured", "reason": "native_bracket_missing"}
    if code != 0:
        return {"status": stopped or "failed", "reason": "stats_failed", "exit": code}
    try:
        rows = json.loads(payload.decode("utf-8-sig"))["rows"]
        if not isinstance(rows, list):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return {"status": "failed", "reason": "invalid_stats"}
    starts = {row["id"]: row for row in first["rows"]}
    ends = {row["id"]: row for row in last["rows"]}
    matched = 0
    within = 0
    for row in rows:
        before, after = starts.get(row["id"]), ends.get(row["id"])
        if before is None or after is None:
            continue
        matched += 1
        within += all(before[key] <= row[key] <= after[key] for key in ("rx", "tx"))
    return {"status": "ok" if within else "not_measured", "matched_interfaces": matched,
            "within_native_window": within, **counters_delta(first, last)}


def shareable(reading):
    output = {key: value for key, value in reading.items() if key not in {"rows", "routes"}}
    if "routes" in reading:
        route = reading["routes"]
        output["default_routes"] = {key: route[key] for key in ("status", "method", "system_code") if key in route}
        output["default_routes"]["count"] = len(route.get("rows", []))
    return {**output, "interface_or_result_count": len(reading["rows"])}


def local_check(root, *, compare_powershell=False):
    if sys.platform != "win32":
        raise ValueError("本地采集自检需要 Windows。")
    group = ProcessGroup(time.monotonic() + (55 if compare_powershell else 31))
    try:
        readings = []
        for attempt in range(1, 11):
            result = direct("counters", group)
            readings.append(result)
            if result["status"] != "ok":
                break
            if attempt != 10:
                time.sleep(0.10)
        tags = [background(direct, kind, group, 2.5) for kind in ("gateways", "owners")]
        metadata = [shareable(job.result(timeout=2.8)) for job in tags]
        report = {
            "utc": utc_now(), "architecture": platform.machine(), "python": platform.python_version(),
            "direct_counters": [{"attempt": index, **shareable(item)} for index, item in enumerate(readings, 1)],
            "direct_metadata": metadata, "empty_python": compare_helpers(("empty",), group)[0],
            "helper_serial": compare_helpers(KINDS, group),
            "helper_parallel": compare_helpers(KINDS, group, concurrent=True),
        }
        if len(readings) > 1:
            report["direct_change"] = counters_delta(readings[0], readings[-1])
        if compare_powershell:
            report["adapter_reference"] = adapter_reference(group)
    finally:
        group.stop()
    logs = Path(root).resolve() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / f"self-check-{time.time_ns()}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return path, sum(reading["status"] == "ok" and bool(reading["rows"]) for reading in readings)
