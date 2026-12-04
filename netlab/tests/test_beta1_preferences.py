import json
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app_service import Services
from preferences import PREFERENCE_KEY, monitor_defaults, read_preferences, save_preferences
from service_activity import ServiceActivity
from storage import Store


class PreferenceTests(unittest.TestCase):
    def test_existing_store_reopens_with_preferences_and_no_configuration_revision(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            profile = store.save_profile({"name": "示例 Mixed", "protocol": "other", "proxy_mode": "mixed", "port": 9}, None)
            with closing(store.connect()) as conn, conn:
                conn.execute("INSERT INTO app_state VALUES (?,?)", (PREFERENCE_KEY, json.dumps({
                    "version": 1, "display": {"font_scale": 125}, "quick": {"reuse_recent": "bad"},
                })))
            self.assertTrue(read_preferences(store)["quick"]["reuse_recent"])
            self.assertEqual(read_preferences(store)["display"]["font_scale"], 125)
            save_preferences(store, "quick", {"ingress": "http_connect", "reuse_recent": False})
            mounted = Store(folder)
            self.assertEqual(mounted.latest_profile()["revision"], profile["revision"])
            self.assertEqual(Services(mounted, "", None).prepare_quick({})[0]["run_ingress"], "http_connect")
            self.assertEqual(Services(mounted, "", None).prepare_quick({"ingress": "socks5"})[0]["run_ingress"], "socks5")
            with self.assertRaises(ValueError):
                save_preferences(store, "display", {"font_scale": 200})
            prefs = save_preferences(store, "monitor", {"reserve": 16385, "budget": 125000})
            short = monitor_defaults(prefs, {"duration": 60})
            self.assertEqual(short["budget"], 3 * 16385)
            self.assertEqual(read_preferences(store)["monitor"]["budget"], 125000)
            prefs = save_preferences(store, "quick", {}, reset=True, field="ingress")
            self.assertEqual(prefs["quick"], {"ingress": "socks5", "reuse_recent": False})
            with closing(store.connect()) as conn, conn:
                conn.execute("UPDATE app_state SET value=? WHERE key=?",
                             ('{"version":2,"guard":"retain"}', PREFERENCE_KEY))
            with self.assertRaisesRegex(ValueError, "更新版本"):
                save_preferences(store, "quick", {"ingress": "http_connect"})
            with closing(store.connect()) as conn:
                self.assertIn("retain", conn.execute("SELECT value FROM app_state WHERE key=?",
                                                     (PREFERENCE_KEY,)).fetchone()[0])

    def test_idle_leave_protects_active_work_visible_tabs_and_inflight_requests(self):
        now = [0.0]
        activity = ServiceActivity(lambda: now[0])
        now[0] = 899.0
        self.assertFalse(activity.possibly_idle(900))
        activity.visible()
        now[0] = 1600.0
        self.assertFalse(activity.stop_if_idle(900, lambda: False))
        now[0] = 1900.0
        with activity.request(interactive=False):
            self.assertFalse(activity.stop_if_idle(900, lambda: False))
        self.assertFalse(activity.stop_if_idle(900, lambda: True))  # budget-exhausted monitor still running
        now[0] = 2799.0
        self.assertFalse(activity.stop_if_idle(900, lambda: False))
        now[0] = 2801.0
        self.assertTrue(activity.stop_if_idle(900, lambda: False))
        self.assertEqual(activity.state()["status"], "stopping")
