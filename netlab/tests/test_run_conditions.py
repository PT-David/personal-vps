from contextlib import closing
from pathlib import Path
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app_service import Services
from netlab import QuickResult
from preferences import save_preferences
from storage import Store


class RunConditionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(directory.name)
        self.services = Services(self.store, "fixture", None)
        self.line = self.make_profile("测试甲", 10808, ingress="http_connect")
        self.other = self.make_profile("测试乙", 10909, select=False)

    def make_profile(self, name, port, *, select=True, ingress=None):
        settings = {"name": name, "protocol": "hysteria2", "proxy_mode": "mixed", "port": port,
                    "device_id": name, "line_id": name, "node_id": name, "hy2_up_mbps": 25}
        if ingress:
            settings["ingress"] = ingress
        return self.store.save_profile(settings, None, select=select)

    def save(self, profile, method, network="试验 Wi-Fi", tun="off"):
        return self.services.save_conditions({"profile_id": profile["id"], "expected_revision": profile["revision"],
            "ingress": method, "environment": {"network_name": network, "tun": tun}, "confirmed": True})

    def test_common_method_survives_selection_restart_without_new_revision(self):
        saved = self.save(self.line, "socks5")
        common = saved["conditions"]["common"]
        self.assertEqual((common["ingress"], common["ingress_source"], common["revision"]),
                         ("socks5", "common", self.line["revision"]))
        latest = self.store.latest_profile()
        self.assertEqual((latest["id"], latest["revision"], latest["settings"]),
                         (self.line["id"], self.line["revision"], self.line["settings"]))
        self.save(self.other, "http_connect", "对照网络", "on")
        self.store.select_profile(self.line)
        restarted = Services(Store(self.store.root), "fixture", None)
        prepared, environment = restarted.prepare_quick({})
        self.assertEqual((prepared["id"], prepared["run_ingress"], environment["network_name"], environment["tun"]),
                         (self.line["id"], "socks5", "对照网络", "on"))
        with closing(self.store.connect()) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM config_versions").fetchone()[0], 2)

    def test_follow_program_default_takes_precedence_over_old_profile_value(self):
        saved = self.save(self.line, "default")
        previous = saved["conditions"]["common"]
        self.assertEqual((previous["ingress"], previous["ingress_preference"], previous["ingress_source"]),
                         ("socks5", "default", "program_default"))
        save_preferences(self.store, "quick", {"ingress": "http_connect"})
        with self.assertRaisesRegex(ValueError, "已变化"):
            self.services.prepare_quick({"condition_token": previous["token"]})
        current = self.services.state()["conditions"]["common"]
        self.assertEqual(self.services.prepare_quick({"condition_token": current["token"]})[0]["run_ingress"], "http_connect")

    def test_temporary_conditions_are_shared_with_monitor_without_changing_common(self):
        common = self.save(self.line, "socks5")["conditions"]["common"]
        temporary = {"profile_id": self.other["id"], "expected_revision": self.other["revision"], "ingress": "http_connect",
                     "environment": {"network_name": "测试热点", "tun": "on"}, "confirmed": True}
        profile, environment = self.services.prepare_quick(temporary)
        with patch.object(self.services.monitor, "run"):
            monitored = self.services.start_monitor(temporary)
            self.services.monitor.join(2)
        self.assertEqual((monitored["profile_id"], monitored["ingress"], monitored["environment"]["network_name"],
                          monitored["environment"]["tun"]),
                         (profile["id"], profile["run_ingress"], environment["network_name"], environment["tun"]))
        self.assertFalse(self.services.monitor.changed(monitored))
        self.assertEqual(self.services.state()["conditions"]["common"], common)
        self.store.select_profile(self.other)
        self.assertTrue(self.services.monitor.changed(monitored))

    def test_queued_job_conditions_remain_frozen_after_common_changes(self):
        token = self.save(self.line, "http_connect", "原网络", "on")["conditions"]["common"]["token"]
        continued = Event()
        observed = []

        def fake_quick(_store, profile, _show, *, environment, **_):
            continued.wait(2)
            observed.append((profile["id"], profile["run_ingress"], environment["network_name"], environment["tun"]))
            identifier, _ = _store.begin_run(profile["revision"], environment=environment, ingress=profile["run_ingress"],
                                             accepted_profile_id=profile.get("accepted_profile_id"))
            _store.finish_run(identifier, "cancelled", {"application_bytes": 0}, None)
            return QuickResult(identifier, "cancelled", None, {}, [])

        self.services.run = fake_quick
        job = self.services.start_quick({"condition_token": token})
        try:
            self.store.save_profile({**self.line["settings"], "port": 10888}, self.line)
            self.save(self.other, "socks5", "新网络", "off")
        finally:
            continued.set()
            self.services.jobs.wait(3)
        self.assertEqual(observed, [(self.line["id"], "http_connect", "原网络", "on")])
        self.assertEqual(job["conditions"]["source"], "common")
        self.assertEqual(job["conditions"]["ingress"], "http_connect")
        stored = self.store.details(self.services.jobs.view()["run_id"])
        self.assertEqual((stored["revision"], stored["settings"]["port"]), (self.line["revision"], 10808))

    def test_repeat_uses_original_temporary_revision_and_leaves_common_untouched(self):
        self.save(self.line, "http_connect", "原网络", "on")
        old_env = self.store.environment()
        temporary = {"revision": uuid4().hex, "settings": {**self.line["settings"], "hy2_up_mbps": 50}}
        old_id, _ = self.store.begin_run(self.line["revision"], variant=temporary, environment=old_env, ingress="http_connect")
        self.store.finish_run(old_id, "partial", {"application_bytes": 0}, None)
        edited = self.store.save_profile({**self.line["settings"], "port": 10809}, self.line)
        common = self.save(self.other, "socks5", "新网络", "off")["conditions"]["common"]

        previous = self.services.run_details(old_id)["repeat"]
        self.assertTrue(previous["available"])
        self.assertEqual(previous["snapshot"]["settings"]["hy2_up_mbps"], 50)
        with self.assertRaisesRegex(ValueError, "确认"):
            self.services.prepare_quick({"repeat_run_id": old_id})
        with self.assertRaisesRegex(ValueError, "历史"):
            self.services.prepare_quick({"repeat_run_id": old_id, "ingress": "socks5", "confirmed": True})

        profile, environment = self.services.prepare_quick({"repeat_run_id": old_id, "confirmed": True})
        self.assertEqual((profile["revision"], profile["settings"]["port"], profile["run_ingress"], environment),
                         (temporary["revision"], 10808, "http_connect", old_env))
        repeated_id, _ = self.store.begin_run(profile["revision"], environment=environment,
                                             ingress=profile["run_ingress"], repeat_run_id=profile["repeat_run_id"])
        self.assertEqual(self.store.details(repeated_id)["details"]["repeat_run_id"], old_id)
        self.assertEqual(self.store.details(repeated_id)["revision"], temporary["revision"])
        self.assertEqual(self.services.state()["conditions"]["common"], common)
        self.assertNotEqual(edited["revision"], profile["revision"])

        self.store.set_active(self.line["id"], False)
        self.assertEqual(self.services.run_details(old_id)["repeat"]["reason"], "profile_archived")
        with self.assertRaisesRegex(ValueError, "归档"):
            self.services.prepare_quick({"repeat_run_id": old_id, "confirmed": True})
        self.assertEqual(self.services.prepare_quick({})[0]["id"], self.other["id"])

    def test_legacy_snapshot_repeats_with_recorded_socks_default(self):
        legacy, _ = self.store.begin_run(self.line["revision"])
        self.store.finish_run(legacy, "cancelled", {"application_bytes": 0}, None)
        self.save(self.line, "http_connect", "后来网络", "on")
        profile, environment = self.services.prepare_quick({"repeat_run_id": legacy, "confirmed": True})
        self.assertEqual(profile["run_ingress"], "socks5")
        self.assertEqual(environment["tun"], "unknown")
        self.assertIsNone(environment["network_id"])
