"""Exercise a live upgrade from the shipped Alpha.2 package with an idle browser socket."""
from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from package_windows import build
from storage import Store
from version import VERSION


def wait_for(predicate, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := predicate():
            return result
        time.sleep(0.05)
    raise AssertionError("Timed out waiting for the local dashboard")


def request(connection, method, path, body=None, headers=None):
    connection.request(method, path, None if body is None else json.dumps(body), headers or {})
    response = connection.getresponse()
    value = json.loads(response.read())
    assert response.status == 200, (path, response.status, value)
    return response, value


def stop(state):
    origin = f"http://127.0.0.1:{state['port']}"
    with closing(HTTPConnection("127.0.0.1", state["port"], timeout=4)) as connection:
        headers = {"Origin": origin, "Content-Type": "application/json"}
        response, session = request(connection, "POST", "/api/session", {"key": state["key"]}, headers)
        headers.update({"Cookie": response.getheader("Set-Cookie").split(";")[0], "X-NetLab-CSRF": session["csrf"]})
        request(connection, "POST", "/api/shutdown", {"confirmed": True}, headers)


def hold_connection(state):
    connection = HTTPConnection("127.0.0.1", state["port"], timeout=4)
    _, health = request(connection, "GET", "/health", headers={"X-NetLab-Ready": state["key"]})
    assert health["ready"] is True and connection.sock is not None
    return connection, health


def listener_closed(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.25):
            return False
    except (ConnectionRefusedError, TimeoutError):
        return True


def start(root, python_command):
    command = [os.environ["ComSpec"], "/d", "/c", "call", str(root / "Start.cmd")] if os.name == "nt" else [
        *python_command, "start",
    ]
    return subprocess.run([*command, "--web", "--no-browser", "--plain"], input="\r\n", text=True,
                          encoding="utf-8", errors="replace", capture_output=True, timeout=18)


def run(legacy_zip, root, hotfix_zip):
    with ZipFile(legacy_zip) as package:
        package.extractall(root)
    store = Store(root)
    profile = store.save_profile({"name": "升级测试", "port": 9, "protocol": "other"}, None)
    descriptor = root / "data/local-dashboard.json"
    python_command = [sys.executable, "-B", str(root / "app/netlab.py"), "--data-dir", str(root)]
    with subprocess.Popen([*python_command, "serve-local"], stdout=subprocess.DEVNULL) as legacy:
        try:
            wait_for(descriptor.is_file)
            old = json.loads(descriptor.read_text(encoding="utf-8"))
            browser_socket, health = hold_connection(old)
            assert health.get("version") is None, "Fixture needs to use the shipped legacy server"
            with closing(browser_socket):
                with ZipFile(hotfix_zip) as package:
                    package.extractall(root)
                mismatch = start(root, python_command)
                assert mismatch.returncode == 1 and "旧版管理服务仍在运行" in "".join(mismatch.stdout.split()), mismatch.stdout
                stop(old)
                wait_for(lambda: listener_closed(old["port"]))
                blocked = start(root, python_command)
                output = "".join(blocked.stdout.split())
                assert blocked.returncode == 1 and "上一实例仍占用本地管理锁" in output, blocked.stdout
                assert "无法核实当前持锁进程" in output and "".join(str(root.resolve()).split()) in output, blocked.stdout
                assert "完全退出原浏览器" not in output, blocked.stdout
                assert legacy.poll() is None, "The old socket must keep the legacy process alive"
            assert legacy.wait(timeout=5) == 0
        finally:
            if legacy.poll() is None:
                legacy.terminate()

    opened = start(root, python_command)
    assert opened.returncode == 0, opened.stdout + opened.stderr
    current = json.loads(descriptor.read_text(encoding="utf-8"))
    pooled, health = hold_connection(current)
    with closing(pooled):
        try:
            assert health["version"] == VERSION and current["key"] != old["key"]
            assert Store(root).latest_profile()["id"] == profile["id"]
            stop(current)
            wait_for(lambda: not descriptor.exists())
        finally:
            if descriptor.exists():
                try:
                    stop(current)
                except OSError:
                    pass
    print("Legacy ZIP overlay reproduced the retained connection. Hotfix opened the same data and exited with a pooled connection.")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="NetLab upgrade ") as folder:
        base = Path(folder)
        hotfix, _ = build(base)
        run(Path(sys.argv[1]), base / "中文 空格升级", hotfix)
