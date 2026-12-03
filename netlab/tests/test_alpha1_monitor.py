from contextlib import closing
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backup import restore_backup
from local_lock import FileLease
from monitor import TARGET, Failures, Monitor, Totals, config, gap, lane_point, render_report
from storage import Store


def query_fixture(kind, *_args, **_):
    now = time.monotonic_ns()
    if kind != "counters":
        return {"status": "ok", "rows": []}
    return counters(now, now // 10_000, now // 20_000)


def counters(now, rx, tx):
    return {"status": "ok", "method": "GetIfTable2", "started_ns": now, "ended_ns": now,
            "rows": [{"name": "合成 WLAN", "id": "native", "rx": rx, "tx": tx, "scope": "physical"},
                     {"name": "重复虚拟接口", "id": "virtual", "rx": rx, "tx": tx, "scope": "virtual"}]}


def wait_until(predicate, seconds=5):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if result := predicate():
            return result
        time.sleep(0.06)
    raise AssertionError("monitor condition did not settle")


class MonitoringTests(unittest.TestCase):
    def test_counter_window_gap_thresholds_and_budget(self):
        a, b = counters(1_000_000_000, 10, 20), counters(3_000_000_000, 100, 40)
        point, primary = lane_point(a, b, None)
        self.assertEqual((point["rx_bytes"], point["tx_bytes"], point["window_s"]), (90, 20, 2))
        self.assertEqual(primary, "native")
        self.assertEqual(len(point["interfaces"]), 2)
        reset, _ = lane_point(b, counters(4_000_000_000, 20, 10), primary)
        self.assertEqual(reset["status"], "not_measured")
        self.assertIsNone(reset["rx_bytes"])
        self.assertTrue(gap(7, 6, 303, 100, 3))
        self.assertFalse(gap(7, 6, 101, 100, 3))
        state = Failures(2)
        self.assertIsNone(state.feed("socks_unavailable", 0))
        self.assertEqual(state.feed("tls_verify_failed", 1)[0], "failure")
        self.assertIsNone(state.feed("timeout", 2))
        self.assertEqual(state.feed("ok", 4)[0], "recovery")
        self.assertIsNone(state.feed("timeout", 6))
        self.assertIsNone(state.feed("timeout", 7))
        self.assertEqual(config({"duration": 60, "interval": 30})["budget"], TARGET.limit * 2)
        with self.assertRaises(ValueError):
            config({"duration": 60, "budget": TARGET.limit * 3})
        totals = Totals()
        self.assertIsNone(totals.view(1)["rx_bytes"])
        for i in range(20):
            totals.add("active", {"status": "ok", "actual_bytes": 16_384, "ttfb_ms": i + 1})
        self.assertEqual(totals.view(3)["ttfb_p95_ms"], 19)

    def test_active_budget_passive_independence_and_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / "监测")
            profile = store.save_profile({"name": "合成线路", "port": 10808, "protocol": "hy2"}, None)
            environment = store.save_environment({"tun": "off", "network_id": "fixture", "network_name": "Wi-Fi"})
            monitor = Monitor(store)
            with patch("monitor.query_windows", side_effect=query_fixture), patch(
                    "monitor.Monitor.active_probe", return_value={
                        "status": "ok", "ttfb_ms": 123, "total_ms": 234, "actual_bytes": 16_384, "rtt_ms": None,
                    }) as run_probe:
                session = monitor.start(profile, environment,
                                        {"duration": 60, "interval": 30, "passive_interval": 2, "budget": TARGET.limit})
                try:
                    timeline = wait_until(lambda: self.measured(monitor))
                    self.assertEqual(timeline["summary"]["used"], 16_384)
                    self.assertGreater(timeline["summary"]["rx_bytes"], 0)
                    self.assertEqual(timeline["summary"]["active_attempts"], 1)
                    self.assertTrue(any(event["kind"] == "budget" for event in timeline["events"]))
                    self.assertEqual(run_probe.call_count, 1)
                    store.save_environment({**environment, "tun": "on"})
                    wait_until(lambda: monitor.session(session["id"])["status"] == "context_changed")
                    self.assertIn("合成线路", render_report(monitor.status(session["id"])))
                finally:
                    monitor.stop()
                    monitor.join(3)
            with closing(store.connect()) as conn, conn:
                conn.execute("UPDATE monitor_sessions SET status='running' WHERE id=?", (session["id"],))
            monitor.recover()
            self.assertEqual(monitor.session(session["id"])["status"], "interrupted")

    @staticmethod
    def measured(monitor):
        data = monitor.status()
        return data if data["summary"].get("valid_windows") and data["summary"].get("active_ok") else None

    def test_schema3_backup_and_quick_interlocks(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / "旧库")
            profile = store.save_profile({"name": "保留档案", "port": 10808, "protocol": "hy2"}, None)
            run, _ = store.begin_run(profile["revision"])
            with closing(store.connect()) as conn, conn:
                conn.execute("DROP TABLE monitor_samples")
                conn.execute("DROP TABLE monitor_sessions")
                conn.execute("PRAGMA user_version=3")
            upgraded = Store(store.root)
            self.assertTrue(upgraded.migration_backup.name.startswith("pre-v3-"))
            self.assertEqual(upgraded.details(run)["revision"], profile["revision"])
            restored = restore_backup(upgraded.migration_backup, upgraded.root.with_name("恢复"))
            self.assertIsNotNone(Store(restored).details(run))
            worker = Monitor(upgraded)
            from probes import ProcessGroup
            with FileLease(upgraded.root, "quick"):
                sample = worker.active_probe(1, ProcessGroup(), None)
            self.assertEqual(sample["status"], "paused")
