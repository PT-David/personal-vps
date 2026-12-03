"""In-process IP Helper queries and same-source, full-window interface deltas."""
import sys
import time


METHODS = {"counters": "GetIfTable2", "gateways": "GetAdaptersAddresses",
           "owners": "GetExtendedTcpTable/IPv4"}
START_SECONDS = 1.75
END_SECONDS = 1.75
METADATA_SECONDS = 2.5


def trace_details(trace):
    events = dict(trace or {})
    intervals = (
        ("dll_s", "dll_begin", "dll_end"), ("api_s", "api_begin", "api_end"),
        ("decode_s", "api_end", "decode_end"),
    )
    return {"stage": next(reversed(events), "not_started"), "events_ns": events,
            "timings": {name: (events[end] - events[begin]) / 1e9 if begin in events and end in events else None
                        for name, begin, end in intervals}}


def unavailable_query(kind, status, *, seconds=None, reason=None, attempts=0, trace=None):
    return {"query": kind, "status": status, "method": METHODS[kind], "execution": "in_process",
            "seconds": seconds, "exit": None, "reason": reason, "system_code": None,
            "attempts": attempts, "rows": [], **trace_details(trace)}


def query_windows(kind, port, processes, *, seconds=METADATA_SECONDS, deadline=None, trace=None):
    if sys.platform != "win32":
        return unavailable_query(kind, "not_applicable")
    clock = time.monotonic()
    end = min(clock + seconds, deadline) if deadline is not None else clock + seconds
    if processes.cancelled.is_set() or end <= clock:
        status = "cancelled" if processes.cancelled.is_set() else "timeout"
        return unavailable_query(kind, status, reason="query_deadline")
    if trace is None:
        trace = {}

    def mark(event):
        stamp = time.monotonic_ns()
        trace[event] = stamp
        return stamp

    mark("entered")
    from windows_native import read_native
    result = read_native(kind, port, mark)
    elapsed = time.monotonic() - clock
    if processes.cancelled.is_set() or time.monotonic() > end:
        status = "cancelled" if processes.cancelled.is_set() else "timeout"
        return unavailable_query(kind, status, seconds=elapsed, reason="query_deadline", attempts=1, trace=trace)
    note = unavailable_query(kind, "failed", seconds=elapsed, attempts=1, trace=trace)
    try:
        if result["status"] == "ok":
            if not isinstance(result["rows"], list):
                raise ValueError
            if kind == "counters" and not 0 < result["started_ns"] <= result["ended_ns"]:
                raise ValueError
    except (KeyError, TypeError, ValueError):
        note["reason"] = "invalid_native_result"
        return note
    return {**note, **result}


def compare_counters(start, end, workload, *, require_workload=True):
    before, after = ({row["id"]: row for row in query["rows"]} for query in (start, end))
    rows = []
    for key in dict.fromkeys([*before, *after]):
        earlier, later = before.get(key), after.get(key)
        row = {**(later or earlier), "rx": None, "tx": None, "rx_mbps": None, "tx_mbps": None, "reason": None}
        if earlier is None:
            row["reason"] = "interface_new"
        elif later is None:
            row["reason"] = "interface_gone"
        rows.append(row)
    result = {"status": "not_measured", "reason": None, "seconds": None, "rows": rows,
              "workload_ns": workload, "start_ns": start.get("ended_ns"), "end_ns": end.get("started_ns")}
    latency = result["start_ns"], result["end_ns"]
    if start["status"] == "not_applicable":
        return {**result, "status": "not_applicable"}
    if start["status"] != "ok":
        return {**result, "reason": "start_unavailable"}
    if workload is None and require_workload:
        return {**result, "reason": "workload_not_measured"}
    if end["status"] != "ok":
        return {**result, "reason": "end_unavailable"}
    if start["method"] != end["method"]:
        return {**result, "reason": "source_changed"}
    if (latency[0] is None or latency[1] is None or latency[1] < latency[0]
            or workload is not None and not latency[0] <= workload[0] < workload[1] <= latency[1]):
        return {**result, "reason": "window_uncovered"}
    first_ns = (start["started_ns"] + start["ended_ns"]) // 2
    last_ns = (end["started_ns"] + end["ended_ns"]) // 2
    seconds = (last_ns - first_ns) / 1_000_000_000
    if seconds <= 0:
        return {**result, "reason": "window_uncovered"}
    result["seconds"] = seconds
    valid = 0
    for row in rows:
        if row["reason"]:
            continue
        readings = [(before[row["id"]].get(d), after[row["id"]].get(d)) for d in ("rx", "tx")]
        if any(not isinstance(first, int) or not isinstance(last, int) for first, last in readings):
            row["reason"] = "counter_unknown"
        elif any(last < first for first, last in readings):
            row["reason"] = "counter_reset"
        else:
            for direction, (first, last) in zip(("rx", "tx"), readings):
                row[direction] = last - first
                row[f"{direction}_mbps"] = (last - first) * 8 / seconds / 1_000_000
            valid += 1
    if not valid:
        return {**result, "reason": "no_comparable_interfaces"}
    return {**result, "status": "ok" if valid == len(rows) else "partial"}
