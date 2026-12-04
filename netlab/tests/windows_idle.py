"""Measure two real five-minute Windows dashboard standby phases."""
import ctypes as c
from ctypes import wintypes as w
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright

from browser_evidence import browser_binary
from package_windows import build
from storage import Store


class IOCounters(c.Structure):
    _fields_ = [(name, c.c_uint64) for name in
                ("reads", "writes", "other", "read_bytes", "write_bytes", "other_bytes")]


class MemoryCounters(c.Structure):
    _fields_ = [("size", w.DWORD), ("page_faults", w.DWORD)] + [
        (name, c.c_size_t) for name in ("peak_working_set", "working_set", "quota_peak", "quota",
                                      "nonpaged_peak", "nonpaged", "pagefile", "pagefile_peak")
    ]


def read_process(handle):
    kernel = c.WinDLL("kernel32", use_last_error=True)
    psapi = c.WinDLL("psapi", use_last_error=True)
    kernel.GetProcessTimes.argtypes = (w.HANDLE,) + (c.POINTER(w.FILETIME),) * 4
    kernel.GetProcessIoCounters.argtypes = (w.HANDLE, c.POINTER(IOCounters))
    psapi.GetProcessMemoryInfo.argtypes = (w.HANDLE, c.POINTER(MemoryCounters), w.DWORD)
    times = [w.FILETIME() for _ in range(4)]
    io = IOCounters()
    mem = MemoryCounters()
    mem.size = c.sizeof(mem)
    if not (kernel.GetProcessTimes(handle, *(c.byref(item) for item in times))
            and kernel.GetProcessIoCounters(handle, c.byref(io))
            and psapi.GetProcessMemoryInfo(handle, c.byref(mem), mem.size)):
        raise c.WinError(c.get_last_error())
    return {"utc_wall": time.monotonic(),
            "cpu_100ns": sum((part.dwHighDateTime << 32) + part.dwLowDateTime for part in times[2:]),
            "working_set_bytes": mem.working_set, "peak_working_set_bytes": mem.peak_working_set,
            "process_write_operations": io.writes, "process_write_bytes": io.write_bytes}


def file_snapshot(root):
    return {path.relative_to(root).as_posix(): sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*") if path.is_file() and path.suffix in {".sqlite3", ".html", ".log", ".zip"}}


def phase(handle, root, audit, action):
    initial = read_process(handle)
    files = file_snapshot(root)
    action()
    final = read_process(handle)
    delta = lambda key: final[key] - initial[key]
    seconds = delta("utc_wall")
    result = {"wall_seconds": round(seconds, 2), "cpu_seconds": round(delta("cpu_100ns") / 1e7, 6),
              "average_cpu_pct_one_logical_core": round(delta("cpu_100ns") / 1e5 / seconds, 4),
              "working_set_mib_before": round(initial["working_set_bytes"] / 2**20, 2),
              "working_set_mib_after": round(final["working_set_bytes"] / 2**20, 2),
              "peak_working_set_mib": round(final["peak_working_set_bytes"] / 2**20, 2),
              "process_write_operations": delta("process_write_operations"),
              "process_write_bytes": delta("process_write_bytes"),
              "application_files_changed": files != file_snapshot(root)}
    assert seconds >= 299 and not result["application_files_changed"], result
    assert not audit.exists(), f"Unexpected standby calls: {audit.read_text(encoding='ascii') if audit.exists() else ''}"
    result.update(probe_socket_connections=0, ip_helper_counter_calls=0)
    return result


def capture(root, hook, audit):
    env = {**os.environ, "PYTHONPATH": str(hook), "PYTHONDONTWRITEBYTECODE": "1",
           "NETLAB_IDLE_AUDIT": str(audit)}
    command = [sys.executable, str(root / "app/netlab.py"), "--data-dir", str(root), "serve-local"]
    with subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          creationflags=subprocess.CREATE_NO_WINDOW) as server:
        try:
            descriptor = root / "data/local-dashboard.json"
            for _ in range(150):
                if descriptor.is_file():
                    break
                if server.poll() is not None:
                    raise RuntimeError(f"Dashboard exited with {server.returncode}")
                time.sleep(0.1)
            running = json.loads(descriptor.read_text(encoding="utf-8"))
            origin = f"http://127.0.0.1:{running['port']}"
            with sync_playwright() as playwright:
                binary = browser_binary()
                assert binary, "Windows Edge is required for the standby sample."
                browser = playwright.chromium.launch(executable_path=binary,
                    args=["--disable-background-networking"])
                page = browser.new_page()
                page.context.route("**/*", lambda route: route.continue_()
                                   if route.request.url.startswith(origin + "/") else route.abort())
                page.goto(f"{origin}/#key={running['key']}")
                expect(page.get_by_text("本机服务已连接")).to_be_visible()
                assert (hook / "ready").is_file(), "The process-level observation was not installed"
                # Waitress opens a loopback wake-up socket during Windows startup.
                (hook / "armed").touch()
                visible = phase(int(server._handle), root, audit, lambda: page.wait_for_timeout(300_000))
                browser.close()
            closed = phase(int(server._handle), root, audit, lambda: time.sleep(300))
            assert server.poll() is None, "The default local service exited on browser close."
            return {"windows": sys.getwindowsversion().build, "python": sys.version.split()[0],
                    "visible_browser": visible, "browser_closed": closed}
        finally:
            if server.poll() is None:
                server.terminate()


def main():
    output = Path(sys.argv[1]).resolve()
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="netlab-windows-idle-") as folder:
        base = Path(folder).resolve()
        archive, _ = build(base)
        root = base / "中文 待命测试"
        with ZipFile(archive) as package:
            package.extractall(root)
        Store(root).save_profile({"name": "合成待命线路", "port": 9, "protocol": "other"}, None)
        hook = base / "observe"
        hook.mkdir()
        (hook / "sitecustomize.py").write_text(
            "import os, sys\nfrom pathlib import Path\n"
            "out = Path(os.environ['NETLAB_IDLE_AUDIT'])\n"
            "armed = Path(__file__).parent / 'armed'\n"
            "def audit(event, args):\n"
            "    if ((event == 'socket.connect' or event == 'ctypes.dlsym' and args[1] == 'GetIfTable2')\n"
            "            and armed.is_file()):\n"
            "        with out.open('a', encoding='ascii') as log: log.write(event + '\\n')\n"
            "sys.addaudithook(audit)\n(Path(__file__).parent / 'ready').touch()\n",
            encoding="utf-8",
        )
        result = capture(root, hook, base / "unexpected-probes.txt")
        formatted = json.dumps(result, indent=2)
        (output / "standby.json").write_text(formatted + "\n", encoding="utf-8")
        print(formatted)


if __name__ == "__main__":
    main()
