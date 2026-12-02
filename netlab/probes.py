"""Bounded curl and read-only Windows measurements for NetLab Quick."""
from dataclasses import dataclass
from datetime import datetime, timezone
import ipaddress
import json
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit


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


def curl_version(executable, processes):
    if not executable:
        return None, ()
    code, output, _ = processes.run([executable, "--disable", "--version"], 2)
    match = re.match(rb"curl (\d+)\.(\d+)\.(\d+)", output) if code == 0 else None
    if not match:
        return None, ()
    return match[0].decode(), tuple(int(part) for part in match.groups())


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


def transfer(executable, socks_port, target, processes):
    parsed = urlsplit(target.url)
    if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname == "127.0.0.1"):
        raise ValueError("HTTPS is required for external probes")
    sample = skipped(target, "not_measured")
    sample["method"] = parsed.scheme.upper() + " / SOCKS5h"
    with tempfile.TemporaryDirectory(prefix="vps-netlab-") as folder:
        body = Path(folder) / "body"
        headers = Path(folder) / "headers"
        command = [
            executable, "--disable", "--proxy", f"socks5h://127.0.0.1:{socks_port}", "--noproxy", "",
            "--proto", "=" + parsed.scheme, "--http1.1", "--silent", "--connect-timeout", "4",
            "--max-time", str(target.seconds), "--max-filesize", str(target.limit),
            "--header", "Accept-Encoding: identity", "--dump-header", str(headers),
            "--output", str(body), "--write-out", "%{json}", "--url", target.url,
        ]
        clock = time.monotonic()
        code, output, stopped = processes.run(command, target.seconds + 1)
        elapsed = time.monotonic() - clock
        try:
            values = json.loads(output)
        except (ValueError, UnicodeError):
            values = {}
        http = values.get("http_code") or None
        body_size = body.stat().st_size if body.exists() else 0
        actual = max(body_size, int(values.get("size_download") or 0))
        ttfb = values.get("time_starttransfer") or None
        transfer_time = values.get("time_total") or elapsed
        header = headers.read_bytes() if headers.exists() else b""
        edge = re.findall(rb"(?im)^cf-ray:[^\r\n]*-([A-Z]{3})[ \t]*\r?$", header)
        html = re.search(rb"(?im)^content-type:\s*(text/html|application/xhtml\+xml)", header)
        encoding = re.search(rb"(?im)^content-encoding:[ \t]*([^\r\n]+)", header)
        if stopped == "cancelled":
            status = "cancelled"
        elif stopped == "unavailable":
            status = "unavailable"
        elif code == 63 or actual > target.limit:
            status = "budget_limit"
        elif http is not None and (http != 200 or html or (encoding and encoding[1].strip().lower() != b"identity")):
            status = "invalid_response"
        elif stopped == "timeout" or code == 28:
            status = "timeout_partial" if actual else "timeout"
        elif code == 0 and http == 200 and actual == body_size and (
            target.expected == body_size or target.expected is None and body_size > 0
        ):
            status = "ok"
        elif actual:
            status = "partial"
        else:
            status = "failed"

        sample.update(status=status, actual_bytes=actual if stopped != "unavailable" else None,
                      http=http, curl_exit=code, ttfb_s=ttfb, total_s=transfer_time, wall_s=elapsed,
                      edge=edge[-1].decode().upper() if edge else None, direction="download",
                      family=None, country=None)
        if http == 200 and status in {"ok", "partial", "timeout_partial", "cancelled"} and actual and transfer_time > 0:
            sample["mbps"] = actual * 8 / transfer_time / 1_000_000
        if status == "ok" and target.key == "exit_trace":
            trace = dict(line.split("=", 1) for line in body.read_text(errors="replace").splitlines() if "=" in line)
            try:
                address = ipaddress.ip_address(trace.get("ip", ""))
            except ValueError:
                sample["status"] = "invalid_response"
                sample.pop("mbps", None)
            else:
                mapped = address.ipv4_mapped if address.version == 6 else None
                sample["family"] = f"IPv{(mapped or address).version}"
                country = trace.get("loc", "")
                if re.fullmatch("[A-Z]{2}", country):
                    sample["country"] = country
                colo = trace.get("colo", "")
                if re.fullmatch("[A-Z]{3}", colo):
                    sample["edge"] = colo
    return sample


WINDOWS_SNAPSHOT = r"""
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$ErrorActionPreference = 'Stop'
$gateways = @{}
foreach ($cfg in @(Get-NetIPConfiguration -ErrorAction SilentlyContinue)) {
    $gateways[[int]$cfg.InterfaceIndex] = @(
        $cfg.IPv4DefaultGateway.NextHop
        $cfg.IPv6DefaultGateway.NextHop
    ) | Where-Object { $_ }
}
$interfaces = @(foreach ($a in @(Get-NetAdapter -IncludeHidden | Where-Object Status -eq 'Up')) {
    $s = $a | Get-NetAdapterStatistics -ErrorAction SilentlyContinue
    [pscustomobject]@{
        id = [string]$a.InterfaceGuid
        name = $a.Name
        hardware = $a.HardwareInterface
        gateways = @($gateways[[int]$a.ifIndex] | Where-Object { $_ })
        rx = $s.ReceivedBytes
        tx = $s.SentBytes
    }
})
$owners = @(foreach ($connection in @(Get-NetTCPConnection -State Listen -LocalPort PORT -ErrorAction SilentlyContinue)) {
    if ($connection.LocalAddress -in @('127.0.0.1', '0.0.0.0', '::')) {
        (Get-Process -Id $connection.OwningProcess -ErrorAction SilentlyContinue).ProcessName
    }
})
[pscustomobject]@{ interfaces = $interfaces; owners = @($owners | Sort-Object -Unique) } |
    ConvertTo-Json -Depth 4 -Compress
"""


def windows_snapshot(socks_port, processes):
    if sys.platform != "win32":
        return {"status": "not_applicable", "interfaces": [], "owners": []}
    code, output, stopped = processes.run(
        ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
         WINDOWS_SNAPSHOT.replace("PORT", str(socks_port))],
        5,
    )
    try:
        result = json.loads(output.decode("utf-8-sig")) if code == 0 else None
    except (ValueError, UnicodeError):
        result = None
    if not result:
        return {"status": stopped or "unknown", "interfaces": [], "owners": []}
    return {**result, "status": "ok", "clock": time.monotonic()}


def interface_usage(start, end):
    if "clock" not in start or "clock" not in end:
        return []
    prior = {adapter["id"]: adapter for adapter in start["interfaces"] if adapter["id"]}
    elapsed = end["clock"] - start["clock"]
    rows = []
    for adapter in end["interfaces"]:
        before = prior.get(adapter["id"])
        row = {"name": adapter["name"], "hardware": adapter.get("hardware"), "seconds": elapsed}
        for direction in ("rx", "tx"):
            first = before.get(direction) if before else None
            last = adapter.get(direction)
            row[direction] = last - first if isinstance(first, int) and isinstance(last, int) and last >= first else None
            if isinstance(first, int) and isinstance(last, int) and last < first:
                row["reset"] = True
        rows.append(row)
    return rows
