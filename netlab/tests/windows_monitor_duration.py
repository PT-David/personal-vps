"""Run the distributed package for the actual five-minute monitoring preset."""
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from zipfile import ZipFile

from browser_evidence import exited_process, launch_package
from monitor_archive import monitor_report_state
from package_windows import build
from storage import Store
from test_quick import HttpsTests
from test_service_lifecycle import request, session


def verify(folder, fixture):
    archive, _ = build(folder)
    root = folder / "中文 五分钟监测"
    with ZipFile(archive) as package:
        package.extractall(root)
    store = Store(root)
    root = store.root
    store.save_profile({"name": "合成五分钟线路", "protocol": "hysteria2", "port": fixture.port}, None)
    store.save_environment({"network_id": "fixture", "network_name": "夹具网络", "tun": "off"})
    launch_package(root, fixture.certificate)
    descriptor = root / "data/local-dashboard.json"
    instance = json.loads(descriptor.read_text(encoding="utf-8"))
    try:
        client, headers = session(instance)
        with closing(client):
            status, _, body = request(client, "POST", "/api/monitor/start", headers=headers,
                                      body={"duration": 300, "ingress": "http_connect", "confirmed": True})
        assert status == 202, body
        identifier = body["session"]["id"]
        started = time.monotonic()
        for _ in range(64):
            with closing(store.connect()) as connection:
                row = connection.execute("SELECT status,summary FROM monitor_sessions WHERE id=?", (identifier,)).fetchone()
                report = monitor_report_state(connection, identifier, root)
            if row["status"] != "running" and report["status"] != "missing":
                break
            time.sleep(5)
        elapsed = time.monotonic() - started
        summary = json.loads(row["summary"])
        assert row["status"] == "complete" and elapsed >= 299, (row["status"], elapsed)
        assert summary["active_ok"] == summary["active_attempts"] == 10, summary
        assert summary["used"] == 10 * 16_384 and summary["valid_windows"] >= 90, summary
        assert report["status"] == "ready", report
        output = root / report["path"]
        print(f"Five-minute package monitoring: {elapsed:.2f}s, 10/10 HTTP CONNECT, "
              f"{summary['used']} B, {summary['valid_windows']} native counter windows", flush=True)
    finally:
        client, headers = session(instance)
        with closing(client):
            status, _, body = request(client, "POST", "/api/shutdown", headers=headers, body={"confirmed": True})
            assert status == 200, body
        for _ in range(100):
            if not descriptor.exists():
                break
            time.sleep(.05)
    assert not descriptor.exists()
    exited_process(instance["pid"])
    assert "完整会话报告" in output.read_text(encoding="utf-8")
    print("Offline monitor file survived process exit")


if __name__ == "__main__":
    HttpsTests.setUpClass()
    try:
        with TemporaryDirectory(prefix="NetLab duration ", ignore_cleanup_errors=True) as directory:
            verify(Path(directory), HttpsTests)
    finally:
        HttpsTests.doClassCleanups()
