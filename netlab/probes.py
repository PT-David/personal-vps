"""Bounded curl and read-only Windows measurements for NetLab Quick."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
import ipaddress
import json
import re
import socket
import subprocess
import sys
import threading
import time


LINE_BUDGET = 10_000_000
MIN_CURL = (8, 4, 0)


@dataclass(frozen=True)
class Target:
    key: str
    url: str
    expected: int | None
    limit: int
    seconds: int


SPEED = "https://speed.cloudflare.com/__down?bytes="
QUICK_LIGHT = (
    Target("exit_trace", "https://speed.cloudflare.com/cdn-cgi/trace", None, 8192, 6),
    Target("https_small", SPEED + "16384", 16_384, 16_385, 6),
    Target("https_small_32k", SPEED + "32768", 32_768, 32_769, 6),
)
QUICK_DOWNLOAD = Target("https_download", SPEED + "4000000", 4_000_000, 4_000_001, 12)


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class ProcessGroup:
    def __init__(self, deadline=None):
        self.cancelled = threading.Event()
        self.deadline = deadline

    def run(self, arguments, seconds):
        end = time.monotonic() + seconds
        if self.deadline is not None:
            end = min(end, self.deadline)
        if self.cancelled.is_set() or end <= time.monotonic():
            return None, b"", "cancelled" if self.cancelled.is_set() else "timeout"
        try:
            process = subprocess.Popen(
                arguments, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
        except OSError:
            return None, b"", "unavailable"
        try:
            while True:
                remaining = end - time.monotonic()
                if self.cancelled.is_set() or remaining <= 0:
                    process.kill()
                    stdout, _ = process.communicate()
                    return None, stdout, "cancelled" if self.cancelled.is_set() else "timeout"
                try:
                    stdout, _ = process.communicate(timeout=min(0.2, remaining))
                    return process.returncode, stdout, None
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            process.stdout.close()


def curl_diagnostics(executable, processes):
    if not executable:
        return {"status": "curl_missing", "version": None, "path": None}
    code, output, stopped = processes.run([executable, "--disable", "--version"], 4)
    match = re.search(rb"(?m)^curl (\d+)\.(\d+)\.(\d+)\b", output) if code == 0 else None
    if stopped == "timeout":
        status = "curl_startup_timeout"
    elif stopped or code != 0:
        status = "curl_start_failed"
    elif not match:
        status = "curl_bad_version"
    else:
        status = "ok" if tuple(int(part) for part in match.groups()) >= MIN_CURL else "curl_unsupported"
    return {"status": status, "version": match[0].decode() if match else None, "path": executable, "exit": code}


def socket_probe(key, host, port, seconds=1):
    started = utc_now()
    clock = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=seconds):
            status = "ok"
    except TimeoutError:
        status = "timeout"
    except OSError:
        status = "socks_unavailable" if key == "socks_port" else "failed"
    return {"target": key, "status": status, "utc": started, "wall_s": time.monotonic() - clock,
            "method": "local TCP" if key == "socks_port" else "TCP"}


def icmp_probe(key, address, processes):
    started = utc_now()
    clock = time.monotonic()
    if sys.platform != "win32":
        return {"target": key, "status": "not_applicable", "utc": started}
    # Windows ping also returns zero for some unreachable replies. A TTL is a reply
    # marker across Windows UI languages for the IPv4 probes used here.
    ip = ipaddress.ip_address(address.partition("%")[0])
    if ip.version != 4:
        return {"target": key, "status": "not_applicable", "utc": started}
    code, out, stopped = processes.run(["ping.exe", "-4", "-n", "1", "-w", "800", address], 2)
    return {
        "target": key, "status": stopped or ("ok" if code == 0 and re.search(rb"\bTTL\s*=", out, re.I) else "no_reply"),
        "utc": started, "wall_s": time.monotonic() - clock, "method": "ICMP", "family": "IPv4",
    }


def skipped(target, status):
    return {"target": target.key, "utc": utc_now(), "status": status, "expected_bytes": target.expected,
            "actual_bytes": None, "method": "HTTPS / SOCKS5h"}


def interface_usage(start, end):
    if "clock" not in start or "clock" not in end:
        return []
    prior = {adapter["id"]: adapter for adapter in start["interfaces"] if adapter["id"]}
    elapsed = end["clock"] - start["clock"]
    rows = []
    for adapter in end["interfaces"]:
        before = prior.get(adapter["id"])
        row = {"id": adapter["id"], "name": adapter["name"], "hardware": adapter.get("hardware"), "seconds": elapsed}
        for direction in ("rx", "tx"):
            first = before.get(direction) if before else None
            last = adapter.get(direction)
            row[direction] = last - first if isinstance(first, int) and isinstance(last, int) and last >= first else None
            if isinstance(first, int) and isinstance(last, int) and last < first:
                row["reset"] = True
        rows.append(row)
    return rows


WINDOWS_QUERIES = {
    "counters": r"""
$rows = @(foreach ($a in [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
    if ($a.OperationalStatus -ne 'Up') { continue }
    $s = $null
    $source = 'GetIPStatistics'
    try { $s = $a.GetIPStatistics() }
    catch {
        $source = 'GetIPv4Statistics'
        try { $s = $a.GetIPv4Statistics() } catch { $source = 'unknown' }
    }
    [pscustomobject]@{
        id = $a.Id.Trim('{}').ToUpperInvariant()
        name = $a.Name
        hardware = $null
        type = [string]$a.NetworkInterfaceType
        counter_source = $source
        rx = $s.BytesReceived
        tx = $s.BytesSent
    }
})
[pscustomobject]@{ rows = $rows } | ConvertTo-Json -Depth 4 -Compress
""",
    "gateways": r"""
$rows = @(foreach ($a in [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
    if ($a.OperationalStatus -ne 'Up') { continue }
    try {
        $gateways = @($a.GetIPProperties().GatewayAddresses | ForEach-Object { $_.Address.ToString() })
        [pscustomobject]@{id = $a.Id.Trim('{}').ToUpperInvariant(); gateways = $gateways}
    } catch {
        [pscustomobject]@{id = $a.Id.Trim('{}').ToUpperInvariant(); gateways = $null}
    }
})
[pscustomobject]@{ rows = $rows } | ConvertTo-Json -Depth 4 -Compress
""",
    "owners": r"""
$connections = @(Get-NetTCPConnection -State Listen -LocalPort PORT -ErrorAction SilentlyContinue -ErrorVariable listenErrors)
$unexpected = @($listenErrors | Where-Object { $_.FullyQualifiedErrorId -notmatch '^CmdletizationQuery_NotFound' })
if ($unexpected.Count) { throw $unexpected[0] }
$rows = @($connections |
    Where-Object LocalAddress -in @('127.0.0.1', '0.0.0.0', '::') |
    ForEach-Object { (Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName } |
    Sort-Object -Unique)
[pscustomobject]@{ rows = $rows } | ConvertTo-Json -Depth 4 -Compress
""",
}


def windows_query(kind, port, processes):
    clock = time.monotonic()
    script = (
        "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); "
        "$ErrorActionPreference = 'Stop'; try {" + WINDOWS_QUERIES[kind].replace("PORT", str(port)) +
        "} catch { [Console]::WriteLine($_.Exception.GetType().Name); exit 3 }"
    )
    code, output, stopped = processes.run(
        ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
        6 if kind != "counters" else 5,
    )
    end = time.monotonic()
    diagnostic = {"query": kind, "seconds": end - clock, "exit": code, "status": stopped or "failed", "reason": stopped}
    if code == 0:
        try:
            rows = json.loads(output.decode("utf-8-sig"))["rows"]
            if not isinstance(rows, list):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            diagnostic["reason"] = "invalid_json"
        else:
            diagnostic["status"] = "ok"
            return rows, end, diagnostic
    elif code is not None:
        text = output.decode("utf-8", errors="replace").strip()
        diagnostic["reason"] = text if re.fullmatch("[A-Za-z0-9]+Exception", text) else "powershell_exit"
    return [], end, diagnostic


def windows_snapshot(socks_port, processes, *, counters_only=False):
    kinds = ("counters",) if counters_only else tuple(WINDOWS_QUERIES)
    if sys.platform != "win32":
        return {"status": "not_applicable", "interfaces": [], "owners": [], "queries": []}
    with ThreadPoolExecutor(max_workers=len(kinds)) as pool:
        futures = {kind: pool.submit(windows_query, kind, socks_port, processes) for kind in kinds}
        collected = {kind: future.result() for kind, future in futures.items()}
    interfaces, clock, diagnostic = collected["counters"]
    gateways = {item["id"]: item["gateways"] for item in collected.get("gateways", ([],))[0]}
    for item in interfaces:
        item["gateways"] = gateways.get(item["id"])
    result = {"status": diagnostic["status"], "interfaces": interfaces, "owners": collected.get("owners", ([],))[0],
              "queries": [entry[2] for entry in collected.values()]}
    if diagnostic["status"] == "ok":
        result["clock"] = clock
    return result
