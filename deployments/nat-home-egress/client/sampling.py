"""Short-lived ownership of one optional Windows sample. No resident process or system changes."""

import ctypes as ct
from contextlib import contextmanager
import os
from pathlib import Path
import threading

from common import Refused


CANCEL = "已取消独立取样，本次对照作废。"
IDLE = "单核心保护已停止取样。请回普通版、关 TUN、从托盘退出 v2rayN，再核对残留核心、端口和读取权限。"
BUSY = "单核心保护已停止取样。另一个窗口正在取样或无法取得独占权。"
OWN = "单核心保护已停止取样。无法确认临时核心的归属或自动清理条件。"
_lock = threading.Lock()


class Interrupted(Refused):
    """Abandon all rows, including earlier successful observations."""


def check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise Interrupted(CANCEL)


def stopped(loc, child=None):
    """Toolhelp lists process names without opening other processes or reading command lines."""
    if os.name != "nt":
        return False
    names = {
        "v2rayn.exe", "xray.exe", "sing-box.exe", "sing-box-client.exe",
        Path(loc["core"]).name.casefold(),
    }

    class Entry(ct.Structure):
        _fields_ = [
            ("size", ct.c_uint32), ("usage", ct.c_uint32), ("pid", ct.c_uint32),
            ("heap", ct.c_size_t), ("module", ct.c_uint32), ("threads", ct.c_uint32),
            ("parent", ct.c_uint32), ("priority", ct.c_int32), ("flags", ct.c_uint32),
            ("image", ct.c_wchar * 260),
        ]

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = ct.c_void_p
    snapshot = ct.c_void_p(kernel.CreateToolhelp32Snapshot(2, 0))  # TH32CS_SNAPPROCESS
    if snapshot.value in (None, ct.c_void_p(-1).value):
        return False
    try:
        entry = Entry()
        entry.size = ct.sizeof(entry)
        if not kernel.Process32FirstW(snapshot, ct.byref(entry)):
            return False
        ours = False
        while True:
            if entry.image.casefold() in names:
                if child is None or entry.pid != child.pid:
                    return False
                ours = True
            if not kernel.Process32NextW(snapshot, ct.byref(entry)):
                if ct.get_last_error() != 18:  # ERROR_NO_MORE_FILES
                    return False
                return child is None or (ours and child.poll() is None)
    finally:
        kernel.CloseHandle(snapshot)


@contextmanager
def exclusive():
    """Also exclude other copies and Windows sessions while the sample exists."""
    if not _lock.acquire(blocking=False):
        raise Interrupted(BUSY)
    handle = None
    try:
        if os.name == "nt":
            kernel = ct.WinDLL("kernel32", use_last_error=True)
            kernel.CreateMutexW.restype = ct.c_void_p
            ct.set_last_error(0)
            handle = ct.c_void_p(kernel.CreateMutexW(None, False, r"Global\SmartNodeWorkbench.Sample"))
            if not handle or ct.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
                raise Interrupted(BUSY)
        yield
    finally:
        if handle:
            kernel.CloseHandle(handle)
        _lock.release()


class _BasicLimits(ct.Structure):
    _fields_ = [
        ("process_time", ct.c_int64), ("job_time", ct.c_int64), ("flags", ct.c_uint32),
        ("working_min", ct.c_size_t), ("working_max", ct.c_size_t),
        ("process_limit", ct.c_uint32), ("affinity", ct.c_size_t),
        ("priority", ct.c_uint32), ("scheduling", ct.c_uint32),
    ]


class _ExtendedLimits(ct.Structure):
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION. The class requires the exact native length.
    _fields_ = [
        ("basic", _BasicLimits), ("io", ct.c_uint64 * 6),
        ("process_memory", ct.c_size_t), ("job_memory", ct.c_size_t),
        ("peak_process", ct.c_size_t), ("peak_job", ct.c_size_t),
    ]


def _guard_job(kernel, job, handle):
    flags, kind = 0x2000, 9  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, JobObjectExtendedLimitInformation
    limits = _ExtendedLimits()
    limits.basic.flags = flags
    n = ct.sizeof(limits)
    if not job or not kernel.SetInformationJobObject(job, kind, ct.byref(limits), n):
        raise Interrupted(OWN)
    confirmed, size = _ExtendedLimits(), ct.c_uint32()
    if not kernel.QueryInformationJobObject(job, kind, ct.byref(confirmed), n, ct.byref(size)):
        raise Interrupted(OWN)
    if size.value != n or not confirmed.basic.flags & flags:
        raise Interrupted(OWN)
    if not kernel.AssignProcessToJobObject(job, handle):
        raise Interrupted(OWN)
    member = ct.c_int()
    if not kernel.IsProcessInJob(handle, job, ct.byref(member)) or not member.value:
        raise Interrupted(OWN)


@contextmanager
def lifetime(child):
    """Attach before stdin is written. On abnormal parent exit Windows closes the last job handle."""
    job = None
    try:
        if os.name == "nt":
            kernel = ct.WinDLL("kernel32", use_last_error=True)
            kernel.CreateJobObjectW.restype = ct.c_void_p
            job = ct.c_void_p(kernel.CreateJobObjectW(None, None))
            _guard_job(kernel, job, ct.c_void_p(int(child._handle)))
        yield
    finally:
        try:
            if child.poll() is None:
                child.kill()  # Only this call's original Popen handle, never a looked-up PID.
        finally:
            if job:
                kernel.CloseHandle(job)
            child.wait()


@contextmanager
def monitor(child, check):
    """Keep checking during listener startup and the blocking HTTPS request, not just between rows."""
    done = threading.Event()
    failed = []

    def watch():
        while not done.wait(0.12):
            try:
                check()
            except Exception as error:
                failed.append(error if isinstance(error, Interrupted) else Interrupted(IDLE))
                if child.poll() is None:
                    child.kill()
                return

    check()
    worker = threading.Thread(target=watch, name="sample-guard", daemon=True)
    worker.start()
    try:
        yield
        check()
    finally:
        done.set()
        worker.join()
        if failed:
            raise failed[0] from None
