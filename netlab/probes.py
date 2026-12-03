"""Bounded curl and read-only Windows measurements for NetLab Quick."""
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import datetime, timezone
import ipaddress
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


def background(function, *args, **kwargs):
    """A bounded caller can stop waiting even if a worker is held inside an OS call."""
    future = Future()

    def task():
        if not future.set_running_or_notify_cancel():
            return
        try:
            future.set_result(function(*args, **kwargs))
        except BaseException as error:
            future.set_exception(error)

    threading.Thread(target=task, daemon=True).start()
    return future


class ProcessGroup:
    def __init__(self, deadline=None):
        self.cancelled = threading.Event()
        self.deadline = deadline
        self.children = set()
        self.lock = threading.Lock()

    @staticmethod
    def _kill(process):
        try:
            process.kill()
        except OSError:
            pass

    def stop(self):
        self.cancelled.set()
        with self.lock:
            for process in self.children:
                self._kill(process)

    def run(self, arguments, seconds, *, trace=None):
        end = time.monotonic() + seconds
        if self.deadline is not None:
            end = min(end, self.deadline)
        if self.cancelled.is_set() or end <= time.monotonic():
            return None, b"", "cancelled" if self.cancelled.is_set() else "timeout"
        if trace is not None:
            trace["spawn_begin"] = time.monotonic_ns()
        try:
            process = subprocess.Popen(
                arguments, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
        except OSError as error:
            code = getattr(error, "winerror", None) or error.errno
            return None, str(code).encode("ascii") if code is not None else b"", "unavailable"
        if trace is not None:
            trace["spawn_return"] = time.monotonic_ns()
        with self.lock:
            self.children.add(process)
        try:
            while True:
                remaining = end - time.monotonic()
                if self.cancelled.is_set() or remaining <= 0:
                    self._kill(process)
                    try:
                        stdout, _ = process.communicate(timeout=0.2)
                    except subprocess.TimeoutExpired:
                        stdout = b""
                    return None, stdout, "cancelled" if self.cancelled.is_set() else "timeout"
                try:
                    stdout, _ = process.communicate(timeout=min(0.15, remaining))
                    if self.cancelled.is_set():
                        return None, stdout, "cancelled"
                    return process.returncode, stdout, None
                except subprocess.TimeoutExpired:
                    continue
        finally:
            with self.lock:
                self.children.discard(process)
            if process.poll() is not None:
                process.stdout.close()
            else:
                self._kill(process)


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
    error_data = {}
    try:
        with socket.create_connection((host, port), timeout=seconds):
            status = "ok"
    except TimeoutError:
        status = "timeout"
        error_data = {"error": "deadline"}
    except OSError as error:
        status = "socks_unavailable" if key == "socks_port" else "failed"
        error_data = {"error": type(error).__name__, "system_code": getattr(error, "winerror", None) or error.errno}
    return {"target": key, "status": status, "utc": started, "wall_s": time.monotonic() - clock,
            "method": "local TCP" if key == "socks_port" else "TCP", **error_data}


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
    if key == "gateway_icmp":
        from windows_icmp import echo_ipv4
        remaining = 0.8 if processes.deadline is None else min(0.8, processes.deadline - time.monotonic())
        if processes.cancelled.is_set() or remaining <= 0:
            echo = {"status": "cancelled" if processes.cancelled.is_set() else "timeout"}
        else:
            echo = echo_ipv4(address, max(1, int(remaining * 1000)))
        return {**echo, "target": key, "utc": started, "wall_s": time.monotonic() - clock,
                "method": "ICMP / IcmpSendEcho", "family": "IPv4"}
    code, out, stopped = processes.run(["ping.exe", "-4", "-n", "1", "-w", "800", address], 2)
    return {
        "target": key, "status": stopped or ("ok" if code == 0 and re.search(rb"\bTTL\s*=", out, re.I) else "no_reply"),
        "utc": started, "wall_s": time.monotonic() - clock, "method": "ICMP", "family": "IPv4",
    }


def skipped(target, status):
    return {"target": target.key, "utc": utc_now(), "status": status, "expected_bytes": target.expected,
            "actual_bytes": None, "method": "HTTPS / SOCKS5h"}
