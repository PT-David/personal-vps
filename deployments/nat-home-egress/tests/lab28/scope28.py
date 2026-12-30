"""Bound the lifetime of only this synthetic lab and take read-only Windows measurements."""

import base64
import ctypes as ct
import json
import os
from pathlib import Path
import secrets
import subprocess

WINDOWS = os.name == "nt"
HERE = Path(__file__).resolve().parent
FIELDS = {"adapters", "ipInterfaces", "addresses", "routes", "dns", "proxy", "firewallProfiles", "services"}


def own_job():
    """An unnamed non-inheritable job held solely by the new worker.

    The supervisor never joins it. If the worker exits or times out, its final handle
    closes. Only subprocesses owned by this worker are terminated by the OS.
    """
    if not WINDOWS:
        assert os.getsid(0) == os.getpid()
        return None
    from ctypes import wintypes as w

    class Limits(ct.Structure):
        _fields_ = [
            ("perProcess", ct.c_int64),
            ("perJob", ct.c_int64),
            ("flags", w.DWORD),
            ("minWorking", ct.c_size_t),
            ("maxWorking", ct.c_size_t),
            ("active", w.DWORD),
            ("affinity", ct.c_size_t),
            ("priority", w.DWORD),
            ("class_", w.DWORD),
        ]

    class Extended(ct.Structure):
        _fields_ = [("limits", Limits), ("io", ct.c_uint64 * 6), ("memory", ct.c_size_t * 4)]

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ct.c_void_p, w.LPCWSTR]
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.SetInformationJobObject.argtypes = [w.HANDLE, ct.c_int, ct.c_void_p, w.DWORD]
    kernel.SetInformationJobObject.restype = w.BOOL
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    kernel.AssignProcessToJobObject.restype = w.BOOL
    settings = Extended()
    settings.limits.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    handle = kernel.CreateJobObjectW(None, None)
    if not handle or not kernel.SetInformationJobObject(handle, 9, ct.byref(settings), ct.sizeof(settings)):
        raise ct.WinError(ct.get_last_error())
    if not kernel.AssignProcessToJobObject(handle, kernel.GetCurrentProcess()):
        raise ct.WinError(ct.get_last_error())
    # Never duplicate or explicitly close from this process.
    return handle


def snapshot(key):
    assert WINDOWS
    shell = Path(os.environ["ProgramFiles"]) / "PowerShell/7/pwsh.exe"
    cmd = [str(shell), "-NoProfile", "-NonInteractive", "-File", str(HERE / "observe28.ps1")]
    env = dict(os.environ, LAB28_NONCE=base64.b64encode(key).decode("ascii"))
    result = subprocess.run(cmd, env=env, capture_output=True, timeout=55)
    if result.returncode:
        # Emit line numbers only. Keep system data and exception text out of logs.
        import re

        lines = re.findall(rb"observe28\.ps1:(\d+)", result.stderr)
        raise AssertionError(("read-only collection incomplete", lines[:3]))
    state = json.loads(result.stdout)
    assert state["deviceCount"] == 0 and state["companion"] == 0, "unexpected network owner"
    assert set(state["compare"]) == FIELDS and all(len(x) == 44 for x in state["compare"].values())
    return state


class Observer:
    def __init__(self):
        self.key = secrets.token_bytes(32)
        self.base = None
        self.rows = []

    def check(self, case, *, gui=0, xray=0, inventory=None):
        if not WINDOWS:
            return
        state = snapshot(self.key)
        tokens = state.pop("compare")
        if self.base is None:
            self.base = tokens
        same = {k: value == self.base[k] for k, value in tokens.items()}
        changed = [k for k, v in same.items() if not v]
        if changed:
            raise AssertionError(("stop, observed system drift", case, changed))
        counts = state["gui"], state["xray"]
        if counts != (gui, xray):
            raise AssertionError(("unexpected process count", case, counts))
        data = dict(case=case, unchanged=same, **state)
        if inventory is not None:
            data.update(inventory())
        self.rows.append(data)
        print("view28", case, "stable", len(same), "device 0, GUI and Xray", gui, xray, flush=True)
