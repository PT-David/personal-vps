"""Verify read-only Windows IP Helper calls with an effective non-admin token."""
import ctypes as c
from ctypes import wintypes as w
import json
from pathlib import Path
import socket
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from windows_metrics import compare_counters
from windows_native import counters, gateways, owners


class SidAttributes(c.Structure):
    _fields_ = [("sid", w.LPVOID), ("attributes", w.DWORD)]


def win_function(dll, name, parameters, returns=w.BOOL):
    function = getattr(dll, name)
    function.argtypes = parameters
    function.restype = returns
    return function


def require(success):
    if not success:
        raise c.WinError(c.get_last_error())


def main():
    kernel = c.WinDLL("kernel32", use_last_error=True)
    security = c.WinDLL("advapi32", use_last_error=True)
    ip_helper = c.WinDLL("iphlpapi.dll", winmode=0x0800)
    handle = c.POINTER(w.HANDLE)
    close = win_function(kernel, "CloseHandle", [w.HANDLE])
    current = win_function(kernel, "GetCurrentProcess", [], w.HANDLE)
    token, restricted, sid = w.HANDLE(), w.HANDLE(), w.LPVOID()
    revert = win_function(security, "RevertToSelf", [])
    impersonating = False
    try:
        open_token = win_function(security, "OpenProcessToken", [w.HANDLE, w.DWORD, handle])
        require(open_token(current(), 0x0002 | 0x0008, c.byref(token)))
        convert_sid = win_function(security, "ConvertStringSidToSidW", [w.LPCWSTR, c.POINTER(w.LPVOID)])
        require(convert_sid("S-1-5-32-544", c.byref(sid)))  # Built-in Administrators
        disabled = SidAttributes(sid, 0)
        restrict = win_function(security, "CreateRestrictedToken",
                                [w.HANDLE, w.DWORD, w.DWORD, c.POINTER(SidAttributes),
                                 w.DWORD, w.LPVOID, w.DWORD, w.LPVOID, handle])
        require(restrict(token, 1, 1, c.byref(disabled), 0, None, 0, None, c.byref(restricted)))
        impersonate = win_function(security, "ImpersonateLoggedOnUser", [w.HANDLE])
        require(impersonate(restricted))
        impersonating = True
        if c.windll.shell32.IsUserAnAdmin():
            raise RuntimeError("effective CI token still has an enabled administrator SID")
        with socket.create_server(("127.0.0.1", 0)) as listener:
            port = listener.getsockname()[1]
            before = {"status": "ok", "method": "GetIfTable2", **counters(ip_helper, port)}
            started = time.monotonic_ns()
            with socket.create_connection(listener.getsockname(), 2) as client:
                with listener.accept()[0] as server, server.makefile("rb") as stream:
                    client.sendall(b"x" * 4096)
                    if len(stream.read(4096)) != 4096:
                        raise RuntimeError("loopback test did not complete")
            # Windows Python 3.10's monotonic clock may only tick about every 16 ms.
            time.sleep(0.035)
            ended = time.monotonic_ns()
            after = {"status": "ok", "method": "GetIfTable2", **counters(ip_helper, port)}
            gateway_data = gateways(ip_helper, port)
            owner_data = owners(ip_helper, port)
        window = compare_counters(before, after, (started, ended))
        rows = [row for row in window["rows"] if row["rx"] is not None and row["tx"] is not None]
        result = {"administrator": False, "window": window["status"], "interfaces": len(rows),
                  "with_counter_change": sum(row["rx"] > 0 or row["tx"] > 0 for row in rows),
                  "sample_window_seconds": window["seconds"], "gateways_available": bool(gateway_data["rows"]),
                  "listener_pid_available": bool(owner_data["rows"])}
    finally:
        if impersonating:
            require(revert())
        for item in (restricted, token):
            if item:
                close(item)
        if sid:
            win_function(kernel, "LocalFree", [w.LPVOID], w.LPVOID)(sid)
    print(json.dumps(result))
    return 0 if rows and window["status"] in {"ok", "partial"} and owner_data["rows"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
