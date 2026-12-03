from contextlib import closing
from pathlib import Path
import sys
import tempfile
from threading import Event
import unittest
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app_service import Services
from local_lock import Busy, FileLease
from netlab import QuickResult, VERSION
from storage import Store
from web_server import make_app


class LocalDashboard(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name) / "中文 工作目录")
        self.finished = Event()
        self.services = Services(self.store, VERSION, self.quick)
        self.app = make_app(self.services, {"key": "test-launch-only", "port": 34121}, lambda: None)
        self.client = self.app.test_client()
        self.root = "http://127.0.0.1:34121"
        self.headers = {"Origin": self.root}

    def quick(self, store, profile, show, *, concise, environment, cancel):
        show("等待合成测量")
        self.finished.set()
        if cancel.wait(2):
            return QuickResult(None, "cancelled", None, {}, [])
        return QuickResult(None, "partial", None, {}, [])

    def get(self, path, **kwargs):
        return self.client.get(path, base_url=self.root, headers=self.headers, **kwargs)

    def post(self, path, item, **kwargs):
        return self.client.post(path, json=item, base_url=self.root, headers=self.headers, **kwargs)

    def sign_in(self):
        response = self.post("/api/session", {"key": "test-launch-only"})
        self.assertEqual(response.status_code, 200, response.json)
        cookie = response.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.headers["X-NetLab-CSRF"] = response.json["csrf"]

    def create_profile(self, name):
        response = self.post("/api/profiles/save", {"operation": "create", "settings": {
            "name": name, "protocol": "hysteria2", "port": 10808,
        }})
        self.assertEqual(response.status_code, 200, response.json)
        return response.json["profile"]

    def test_origin_host_session_and_report_scope(self):
        self.assertEqual(self.get("/api/state").status_code, 401)
        self.assertEqual(self.client.post("/api/session", json={"key": "test-launch-only"}, base_url=self.root,
                                          headers={"Origin": "http://127.0.0.1:9010"}).status_code, 403)
        self.sign_in()
        hostile_origin = {**self.headers, "Origin": "https://external.invalid"}
        self.assertEqual(self.client.post("/api/profiles/save", base_url=self.root, headers=hostile_origin,
                                          json={}).status_code, 403)
        self.assertEqual(self.client.get("/api/state", base_url="http://example.invalid:34121",
                                         headers=self.headers).status_code, 403)
        self.assertEqual(self.client.get("/api/state", base_url=self.root).status_code, 401)
        self.assertEqual(self.get("/assets/../storage.py").status_code, 404)
        self.assertEqual(self.get("/api/runs/unknown/report").status_code, 403)
        item = self.create_profile("合成 <未授权 JS>")
        self.assertEqual(self.get("/api/state").json["selected_profile_id"], item["id"])
        run_id, started = self.store.begin_run(item["revision"], environment=self.store.environment())
        report = self.store.root / "reports" / "quick" / "2026-12-03" / "sample.html"
        report.parent.mkdir(parents=True)
        report.write_text("<script>/* browser sandbox must block old content */</script>", encoding="utf-8")
        self.store.finish_run(run_id, "partial", {"application_bytes": 0}, report)
        evidence = self.get(f"/api/runs/{run_id}").json
        response = self.get(evidence["report_url"])
        self.assertEqual(response.status_code, 200)
        self.assertIn("sandbox;", response.headers["Content-Security-Policy"])
        response.close()
        self.assertEqual(self.get(evidence["report_url"] + "bad").status_code, 403)
        self.assertEqual(self.get("/api/history?protocol=hysteria2").json["runs"][0]["id"], run_id)

    def test_job_cancel_validation_copy_and_deletion_confirmation(self):
        self.sign_in()
        current = self.create_profile("合成CS")
        forbidden = self.post("/api/profiles/save", {"operation": "edit", "profile_id": current["id"],
                              "expected_revision": current["revision"],
                              "settings": {"entry": "192.0.2.22", "entry_allowed": True}})
        self.assertEqual(forbidden.status_code, 400)
        self.assertEqual(self.post("/api/environment", {"environment": {
            "network_name": "试验 Wi-Fi", "tun": "off",
        }}).status_code, 200)
        copied = self.post("/api/profiles/save", {"operation": "copy", "profile_id": current["id"],
                           "expected_revision": current["revision"],
                           "settings": {"name": "合成 CS 副本", "hy2_up_mbps": 25}}).json["profile"]
        self.assertEqual(self.post("/api/jobs/quick", {"profile_id": copied["id"]}).status_code, 400)
        started = self.post("/api/jobs/quick", {}).json["job"]
        self.assertTrue(self.finished.wait(1))
        self.assertEqual(self.post("/api/jobs/quick", {}).status_code, 409)
        self.assertTrue(self.post("/api/jobs/cancel", {"id": started["id"]}).json["cancelled"])
        self.services.jobs.wait(1)
        self.assertEqual(self.get("/api/job").json["job"]["status"], "cancelled")
        preview = self.post("/api/profiles/delete-preview", {"profile_id": copied["id"]}).json
        self.assertIn("confirmation", preview)
        self.assertEqual(self.post("/api/profiles/delete", {"profile_id": copied["id"],
                              "confirmation": preview["confirmation"], "permanent": False}).status_code, 200)
        self.assertEqual(self.store.latest_profile()["id"], current["id"])
        private = self.post("/api/backups/create", {}).json["name"]
        self.assertEqual(self.get("/api/backups").json["backups"][0]["name"], private)
        self.assertEqual(self.post("/api/backups/restore", {"name": private, "folder": "../other",
                                                           "confirmed": True}).status_code, 400)

    def test_process_owned_lock_exclusivity_and_cleanup(self):
        with FileLease(self.store.root, "active-probe"):
            with self.assertRaises(Busy):
                FileLease(self.store.root, "active-probe").acquire()
        with FileLease(self.store.root, "active-probe"):
            pass
