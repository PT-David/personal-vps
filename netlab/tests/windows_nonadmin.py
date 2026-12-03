"""Run read-only acceptance checks with the administrator SID disabled on Windows CI."""
import ctypes as c
from ctypes import wintypes as w
import json
from pathlib import Path
import socket
import subprocess
import sys
import time


def check(path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from probes import ProcessGroup
    from windows_metrics import compare_counters, query_windows

    if c.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("CI child still has an enabled administrator SID")
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        group = ProcessGroup()
        before = query_windows("counters", port, group, seconds=2)
        started = time.monotonic_ns()
        with socket.create_connection(listener.getsockname(), 2) as client:
            with listener.accept()[0] as server:
                client.sendall(b"x" * 4096)
                if len(server.makefile("rb").read(4096)) != 4096:
                    raise RuntimeError("loopback test did not complete")
        ended = time.monotonic_ns()
        after = query_windows("counters", port, group, seconds=2)
        gateways = query_windows("gateways", port, group)
        owners = query_windows("owners", port, group)
    window = compare_counters(before, after, (started, ended))
    rows = [row for row in window["rows"] if row["rx"] is not None and row["tx"] is not None]
    result = {"administrator": False, "window": window["status"], "interfaces": len(rows),
              "with_counter_change": sum(row["rx"] > 0 or row["tx"] > 0 for row in rows),
              "counter_seconds": [before["seconds"], after["seconds"]], "sample_window_seconds": window["seconds"],
              "gateways": gateways["status"], "listener": owners["status"]}
    path.write_text(json.dumps(result), encoding="ascii")
    return 0 if rows and window["status"] in {"ok", "partial"} and owners["status"] == "ok" else 1


class SidAttributes(c.Structure):
    _fields_ = [("sid", w.LPVOID), ("attributes", w.DWORD)]


class StartupInfo(c.Structure):
    _fields_ = [
        ("size", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR),
        ("x", w.DWORD), ("y", w.DWORD), ("width", w.DWORD), ("height", w.DWORD),
        ("columns", w.DWORD), ("rows", w.DWORD), ("fill", w.DWORD), ("flags", w.DWORD),
        ("show", w.WORD), ("reserved_size", w.WORD), ("reserved_data", w.LPVOID),
        ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE),
    ]


class ProcessInformation(c.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


def win_function(dll, name, parameters, returns=w.BOOL):
    function = getattr(dll, name)
    function.argtypes = parameters
    function.restype = returns
    return function


def require(success):
    if not success:
        raise c.WinError(c.get_last_error())


def run_restricted(path):
    kernel = c.WinDLL("kernel32", use_last_error=True)
    security = c.WinDLL("advapi32", use_last_error=True)
    handle = c.POINTER(w.HANDLE)
    close = win_function(kernel, "CloseHandle", [w.HANDLE])
    current = win_function(kernel, "GetCurrentProcess", [], w.HANDLE)
    token = w.HANDLE()
    restricted = w.HANDLE()
    sid = w.LPVOID()
    info = ProcessInformation()
    try:
        open_token = win_function(security, "OpenProcessToken", [w.HANDLE, w.DWORD, handle])
        require(open_token(current(), 0x0001 | 0x0002 | 0x0008, c.byref(token)))
        convert_sid = win_function(security, "ConvertStringSidToSidW", [w.LPCWSTR, c.POINTER(w.LPVOID)])
        require(convert_sid("S-1-5-32-544", c.byref(sid)))  # Built-in Administrators
        disabled = SidAttributes(sid, 0)
        restrict = win_function(security, "CreateRestrictedToken",
                                [w.HANDLE, w.DWORD, w.DWORD, c.POINTER(SidAttributes),
                                 w.DWORD, w.LPVOID, w.DWORD, w.LPVOID, handle])
        require(restrict(token, 1, 1, c.byref(disabled), 0, None, 0, None, c.byref(restricted)))
        start = StartupInfo(size=c.sizeof(StartupInfo))
        command = c.create_unicode_buffer(subprocess.list2cmdline(
            [sys.executable, str(Path(__file__).resolve()), "--child", str(path)]
        ))
        create = win_function(security, "CreateProcessAsUserW", [
            w.HANDLE, w.LPCWSTR, w.LPWSTR, w.LPVOID, w.LPVOID, w.BOOL, w.DWORD, w.LPVOID, w.LPCWSTR,
            c.POINTER(StartupInfo), c.POINTER(ProcessInformation),
        ])
        require(create(restricted, sys.executable, command, None, None, False, 0x08000000,
                       None, str(path.parent), c.byref(start), c.byref(info)))
        wait = win_function(kernel, "WaitForSingleObject", [w.HANDLE, w.DWORD], w.DWORD)
        if wait(info.process, 30_000) != 0:
            terminate = win_function(kernel, "TerminateProcess", [w.HANDLE, w.UINT])
            terminate(info.process, 1)
            raise RuntimeError("restricted native check timed out")
        code = w.DWORD()
        exit_code = win_function(kernel, "GetExitCodeProcess", [w.HANDLE, c.POINTER(w.DWORD)])
        require(exit_code(info.process, c.byref(code)))
        if path.is_file():
            print(path.read_text(encoding="ascii"))
        return code.value
    finally:
        for item in (info.thread, info.process, restricted, token):
            if item:
                close(item)
        if sid:
            win_function(kernel, "LocalFree", [w.LPVOID], w.LPVOID)(sid)


if __name__ == "__main__":
    destination = Path(sys.argv[-1]).resolve()
    if len(sys.argv) == 3:
        try:
            raise SystemExit(check(destination))
        except Exception as error:
            destination.write_text(json.dumps({"error": type(error).__name__}), encoding="ascii")
            raise
    raise SystemExit(run_restricted(destination))
