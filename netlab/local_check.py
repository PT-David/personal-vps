"""One-shot local diagnostics. No HTTP requests or proxy connections."""
import json
from pathlib import Path
import platform
import re
import sys
import time

from probes import ProcessGroup, background, utc_now
from windows_metrics import query_windows


POWERSHELL_CHECKS = {
    "startup": "1 | Out-Null",
    "net_enumeration": "[Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces().Count | Out-Null",
    "net_counters": ("[Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() | "
                     "ForEach-Object { $_.GetIPStatistics() } | Out-Null"),
    "adapter_statistics": "Get-NetAdapterStatistics | Out-Null",
    "gateways": "Get-NetIPConfiguration | Out-Null",
    "owners": "Get-NetTCPConnection -State Listen | Select-Object -First 1 | Out-Null",
}


def powershell_check(kind, script, processes):
    start = time.monotonic()
    command = ("$ErrorActionPreference='Stop'; try { " + script
               + " } catch { [Console]::WriteLine($_.Exception.GetType().Name); exit 3 }")
    code, output, stopped = processes.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command], 12)
    category = output.decode("ascii", errors="replace").strip()
    reason = stopped or (category if re.fullmatch(r"[A-Za-z0-9]+Exception", category) else "powershell_exit")
    return {"query": kind, "seconds": time.monotonic() - start, "exit": code,
            "status": "ok" if code == 0 else (stopped or "failed"), "reason": None if code == 0 else reason}


def local_check(root, *, compare_powershell=False):
    if sys.platform != "win32":
        raise ValueError("本地采集自检需要 Windows。")
    processes = ProcessGroup(time.monotonic() + (115 if compare_powershell else 25))
    try:
        readings = []
        for attempt in range(1, 11):
            result = query_windows("counters", 0, processes, seconds=1.75)
            readings.append({"attempt": attempt, **result})
            if attempt != 10:
                time.sleep(0.10)
        metadata = [query_windows(kind, 0, processes) for kind in ("gateways", "owners")]
        results = {"utc": utc_now(), "platform": platform.machine(),
                   "python": platform.python_version(), "counters": readings, "metadata": metadata}
        if compare_powershell:
            results["powershell_serial"] = [powershell_check(kind, script, processes)
                                            for kind, script in POWERSHELL_CHECKS.items()]
            jobs = [background(powershell_check, kind, POWERSHELL_CHECKS[kind], processes)
                    for kind in ("net_counters", "gateways", "owners")]
            results["powershell_parallel"] = [job.result(timeout=13) for job in jobs]
    finally:
        processes.stop()
    logs = Path(root).resolve() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / f"self-check-{time.time_ns()}.json"
    path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    return path, sum(reading["status"] == "ok" and bool(reading["rows"]) for reading in readings)
