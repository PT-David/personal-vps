from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from local_lock import FileLease
from netlab import QuickResult
from app_service import Services
from preferences import save_preferences
from service_activity import ServiceActivity
from storage import Store
from version import VERSION
from web_server import STARTUP_SECONDS, dashboard_state, make_app, serve


def wait_for(call, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = call()
        if value:
            return value
        time.sleep(.03)
    raise AssertionError("Timed out waiting for the service lifecycle fixture")


def request(connection, method, path, *, headers=None, body=None):
    connection.request(method, path, json.dumps(body) if body is not None else None, headers or {})
    response = connection.getresponse()
    return response.status, dict(response.getheaders()), json.loads(response.read())


def session(instance):
    client = HTTPConnection("127.0.0.1", instance["port"], timeout=2)
    headers = {"Origin": f"http://127.0.0.1:{instance['port']}", "Content-Type": "application/json"}
    status, response_headers, body = request(client, "POST", "/api/session", headers=headers,
                                             body={"key": instance["key"]})
    assert status == 200, body
    headers.update({"Cookie": response_headers["Set-Cookie"].split(";", 1)[0], "X-NetLab-CSRF": body["csrf"]})
    return client, headers


def fixture_run(store, profile, show, *, concise, environment, cancel):
    run_id, _ = store.begin_run(profile["revision"], environment=environment)
    show("Lifecycle fixture waiting for cancel")
    if not cancel.wait(6):
        raise RuntimeError("Lifecycle fixture did not receive cancellation")
    # Exceed ordinary startup time to prove Start follows the known save deadline.
    time.sleep(STARTUP_SECONDS + .3)
    store.save_sample(run_id, {"target": "socks_port", "status": "ok"})
    store.finish_run(run_id, "cancelled", {"application_bytes": 0}, None)
    return QuickResult(run_id, "cancelled", None, {}, [])


class LifecycleTests(unittest.TestCase):
    def test_latest_visible_tab_and_silent_lease_expiration_control_idle_start(self):
        now = [0.]
        activity = ServiceActivity(lambda: now[0])
        activity.configure_idle(15)
        activity.observe_tab("first", True)
        activity.observe_tab("second", True)
        now[0] = 12
        activity.observe_tab("first", False)
        now[0] = 35
        activity.observe_tab("second", True)
        self.assertEqual(activity.state()["idle"]["status"], "page_open")
        now[0] = 80
        self.assertEqual(activity.state()["idle"]["remaining_s"], 900)
        now[0] = 979
        self.assertFalse(activity.stop_if_idle(900, lambda: False))
        now[0] = 980
        self.assertTrue(activity.stop_if_idle(900, lambda: False))
        self.assertEqual(activity.state()["shutdown"]["reason"], "idle")

    def test_fast_hide_and_work_completion_start_a_fresh_interval(self):
        now = [0.]
        activity = ServiceActivity(lambda: now[0])
        activity.configure_idle(15)
        activity.observe_tab("tab", True)
        now[0] = 21
        activity.observe_tab("tab", False)
        self.assertEqual(activity.state()["idle"]["remaining_s"], 900)
        now[0] = 800
        self.assertEqual(activity.state(monitor=True)["idle"]["status"], "busy")
        now[0] = 900
        self.assertEqual(activity.state(monitor=False)["idle"]["remaining_s"], 900)
        activity.configure_idle(0)
        self.assertEqual(activity.state()["idle"]["status"], "disabled")

    def test_runtime_preference_and_tab_changes_apply_without_restart(self):
        with TemporaryDirectory() as folder:
            services = Services(Store(folder), VERSION, fixture_run)
            app = make_app(services, {"key": "synthetic", "port": 54321}, lambda: None)
            client = app.test_client()
            origin = "http://127.0.0.1:54321"
            headers = {"Origin": origin}

            def post(path, body):
                return client.post(path, headers=headers, json=body, base_url=origin)

            auth = post("/api/session", {"key": "synthetic"})
            self.assertEqual(auth.status_code, 200)
            headers["X-NetLab-CSRF"] = auth.json["csrf"]
            self.assertEqual(post("/api/preferences", {"group": "runtime", "values": {"idle_minutes": 15}})
                             .status_code, 200)
            for tab in ("first", "second"):
                response = post("/api/activity", {"tab_id": tab, "visible": True})
                self.assertEqual(response.json["runtime"]["idle"]["status"], "page_open")
            first = post("/api/activity", {"tab_id": "first", "visible": False})
            self.assertEqual(first.json["runtime"]["idle"]["status"], "page_open")
            last = post("/api/activity", {"tab_id": "second", "visible": False}).json["runtime"]["idle"]
            self.assertEqual(last["status"], "counting")
            self.assertGreaterEqual(last["remaining_s"], 899)
            self.assertEqual(post("/api/preferences/reset", {"group": "runtime"}).status_code, 200)
            status = client.get("/api/job", headers=headers, base_url=origin)
            self.assertEqual(status.json["runtime"]["idle"]["status"], "disabled")

    def test_silent_browser_disconnect_releases_real_idle_listener_and_lease(self):
        with TemporaryDirectory(prefix="netlab-idle-lifecycle-") as folder:
            root = Path(folder).resolve()
            store = Store(root)
            save_preferences(store, "runtime", {"idle_minutes": 15})
            clock_path = root / "clock"
            clock_path.write_text("0", encoding="ascii")
            fixture = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), str(root), str(clock_path)],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                instance = wait_for(lambda: dashboard_state(root))
                client, headers = session(instance)
                with closing(client):
                    status, _, body = request(client, "POST", "/api/activity", headers=headers,
                                               body={"tab_id": "browser-tab", "visible": True})
                    self.assertEqual(status, 200)
                    self.assertEqual(body["runtime"]["idle"]["status"], "page_open")
                # The browser disconnected without sending a pagehide notification.
                def set_time(value):
                    temporary = clock_path.with_suffix(".new")
                    temporary.write_text(str(value), encoding="ascii")
                    temporary.replace(clock_path)

                set_time(944)
                with closing(HTTPConnection("127.0.0.1", instance["port"], timeout=2)) as pooled:
                    status, _, body = request(pooled, "GET", "/api/job", headers=headers)
                    self.assertEqual(status, 200)
                    self.assertEqual(body["runtime"]["idle"]["remaining_s"], 1)
                    set_time(945)
                    self.assertEqual(fixture.wait(timeout=5), 0)
                    self.assertEqual(pooled.sock.recv(1), b"")
                self.assertIsNone(dashboard_state(root))
                with FileLease(root, "dashboard"):
                    pass
            finally:
                if fixture.poll() is None:
                    fixture.terminate()
                    fixture.wait(timeout=3)

    def test_cancel_saves_before_listener_process_and_lock_release_then_reopens(self):
        with TemporaryDirectory(prefix="netlab-lifecycle-") as folder:
            root = Path(folder).resolve()
            store = Store(root)
            store.save_profile({"name": "Synthetic lifecycle", "protocol": "other", "port": 9}, None)
            fixture = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), str(root)],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            launcher = None
            replacement = None
            try:
                old = wait_for(lambda: dashboard_state(root))
                self.assertEqual(old["pid"], fixture.pid)
                client, headers = session(old)
                with closing(client), closing(HTTPConnection("127.0.0.1", old["port"], timeout=2)) as pooled:
                    request(pooled, "GET", "/health", headers={"X-NetLab-Ready": old["key"]})
                    self.assertIsNotNone(pooled.sock)
                    self.assertEqual(request(client, "POST", "/api/jobs/quick", headers=headers, body={})[0], 202)
                    wait_for(lambda: store.history(limit=1))
                    stopping = request(client, "POST", "/api/shutdown", headers=headers, body={"confirmed": True})
                    self.assertEqual(stopping[0], 200)
                    self.assertIn(stopping[2]["runtime"]["shutdown"]["stage"], {"requested", "saving"})
                    self.assertEqual(request(client, "POST", "/api/jobs/quick", headers=headers, body={})[0], 409)
                    self.assertEqual(request(client, "GET", "/api/shutdown", headers=headers)[0], 200)
                    launcher = subprocess.Popen(
                        [sys.executable, str(Path(__file__).resolve().parents[1] / "netlab.py"), "--data-dir", str(root),
                         "start", "--web", "--no-browser"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    self.assertEqual(fixture.wait(timeout=STARTUP_SECONDS + 5), 0)
                    self.assertEqual(pooled.sock.recv(1), b"")
                    with self.assertRaises(OSError):
                        socket.create_connection(("127.0.0.1", old["port"]), timeout=.2)
                    self.assertEqual(launcher.wait(timeout=8), 0)
                    replacement = wait_for(lambda: dashboard_state(root))
                    self.assertNotEqual(replacement["pid"], fixture.pid)
                    self.assertNotEqual(replacement["key"], old["key"])
                    run = store.history(limit=1)[0]
                    self.assertEqual(run["status"], "cancelled")
                    self.assertEqual(store.samples(run["id"])[0]["target"], "socks_port")
            finally:
                if replacement:
                    client, headers = session(replacement)
                    with closing(client):
                        request(client, "POST", "/api/shutdown", headers=headers, body={"confirmed": True})
                    wait_for(lambda: not (root / "data" / "local-dashboard.json").exists())
                    FileLease(root, "dashboard").acquire(seconds=3).close()
                if launcher and launcher.poll() is None:
                    launcher.terminate()
                    launcher.wait(timeout=3)
                if fixture.poll() is None:
                    fixture.terminate()
                    fixture.wait(timeout=3)


if __name__ == "__main__":
    if len(sys.argv) in {2, 3}:
        if len(sys.argv) == 3:
            import app_service
            clock_file = Path(sys.argv[2])
            app_service.ServiceActivity = lambda: ServiceActivity(lambda: float(clock_file.read_text(encoding="ascii")))
        raise SystemExit(serve(Store(sys.argv[1]), VERSION, fixture_run))
    unittest.main()
