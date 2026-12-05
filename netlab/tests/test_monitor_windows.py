"""Synthetic range, aggregation, and comparison checks for portable monitoring."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from monitor import MAX_POINTS, Monitor
from storage import Store


def stamp(value):
    return value.isoformat(timespec="milliseconds")


class WindowQueriesTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.monitor = Monitor(Store(Path(folder.name) / "fixture"))
        self.begin = datetime.now(timezone.utc) - timedelta(minutes=120)
        self.identifier = "a" * 32
        self.context = {"profile_id": "p", "parameter_id": "test", "settings": {"name": "合成线路"},
                        "ingress": "socks5", "environment": {"tun": "off", "network_id": "wifi"},
                        "interval": 30, "passive_interval": 3}

    def rows(self, points, *, duration, summary=None, identifier=None, begin=None, context=None):
        identifier = identifier or self.identifier
        begin = begin or self.begin
        with closing(self.monitor.store.connect()) as conn, conn:
            conn.execute("INSERT INTO monitor_sessions VALUES (?,?,?,'complete',?,?)",
                         (identifier, stamp(begin), stamp(begin + timedelta(seconds=duration)),
                          json.dumps(context or self.context), json.dumps(summary or {})))
            conn.executemany("INSERT INTO monitor_samples(session_id,utc,kind,status,data) VALUES (?,?,?,?,?)",
                             [(identifier, stamp(begin + timedelta(seconds=seconds)), kind, status, json.dumps(data))
                              for seconds, kind, status, data in points])

    @staticmethod
    def active(value, total=None):
        return {"ttfb_ms": value, "total_ms": total or value + 25, "rtt_ms": 3, "actual_bytes": 16384}

    @staticmethod
    def passive(rate):
        return {"rx_mbps": rate, "tx_mbps": rate / 2, "rx_bytes": 100, "tx_bytes": 50, "window_s": 3}

    def test_live_now_does_not_appear_as_ended_session_tail(self):
        self.rows([(i * 30, "active", "ok", self.active(i)) for i in range(1, 11)],
                  duration=300, summary={"active_ok": 10})
        realtime = self.monitor.status(minutes=1, anchor="live")
        recent_history = self.monitor.status(self.identifier, minutes=1, anchor="end")
        complete = self.monitor.status(self.identifier, anchor="end", full=True)
        self.assertEqual(realtime["points"], [])
        self.assertEqual(realtime["window_summary"]["active_ok"], 0)
        self.assertEqual(realtime["summary"]["active_ok"], 10)
        self.assertEqual([point["ttfb_ms"] for point in recent_history["points"]], [8, 9, 10])
        self.assertEqual(complete["window_summary"]["active_ok"], 10)
        self.assertEqual(complete["window_summary"]["best_ttfb_ms"], 1)

    def test_long_graph_preserves_old_peak_failure_and_gap_while_stats_use_all_rows(self):
        passive = [(i * 3, "passive", "ok", self.passive(85 if i == 13 else 1)) for i in range(1, 1601) if i != 16]
        passive.append((48, "passive", "not_measured", {"reason": "计数重置"}))
        active = [(i * 10, "active", "ok", self.active(100)) for i in range(2, 402)]
        active.append((13, "active", "timeout", {"failure_stage": "first_byte"}))
        self.rows(passive + active, duration=4801)
        data = self.monitor.status(self.identifier, full=True)
        self.assertTrue(data["window"]["aggregated"])
        self.assertEqual(data["window"]["raw_count"], 2001)
        self.assertLessEqual(len(data["points"]), MAX_POINTS + MAX_POINTS // 3)
        self.assertEqual(data["window_summary"]["rx_peak_mbps"], 85)
        self.assertEqual(data["window_summary"]["valid_windows"], 1599)
        self.assertEqual(data["window_summary"]["active_attempts"], 401)
        self.assertEqual(data["window_summary"]["active_failed"], 1)
        self.assertTrue(any(point.get("rx_mbps") == 85 for point in data["points"]))
        self.assertTrue(any(point["status"] == "timeout" for point in data["points"]))
        self.assertTrue(any(point["status"] == "not_measured" for point in data["points"]))
        self.assertTrue(all("bucket" in point for point in data["points"]))
        raw = self.monitor.samples(self.identifier, full=True, kind="passive", offset=11, limit=4)
        self.assertEqual((raw["total"], raw["offset"], raw["more"]), (1600, 11, True))
        self.assertEqual(raw["points"][1]["rx_mbps"], 85)
        self.assertNotIn("bucket", raw["points"][1])

    def test_exact_clip_and_window_quality_are_independent_of_session(self):
        self.rows([(3, "passive", "ok", self.passive(0.05)), (4, "active", "ok", self.active(90)),
                   (6, "passive", "ok", self.passive(2)), (7, "active", "ok", self.active(170)),
                   (10, "active", "timeout", {}), (11, "active", "tls_verify_failed", {}),
                   (12, "active", "paused", {}), (13, "active", "timeout", {}),
                   (14, "active", "ok", self.active(70))],
                  duration=60, summary={"active_ok": 3, "ttfb_median_ms": 90})
        data = self.monitor.status(self.identifier, start_utc=stamp(self.begin + timedelta(seconds=2)),
                                   end_utc=stamp(self.begin + timedelta(seconds=13)))
        quality = data["window_summary"]
        self.assertEqual(data["summary"]["active_ok"], 3)
        self.assertEqual(quality["active_ok"], 2)
        self.assertEqual(quality["active_failed"], 3)
        self.assertEqual(quality["active_paused"], 1)
        self.assertEqual(quality["longest_failure_streak"], 2)
        self.assertEqual((quality["latest_ttfb_ms"], quality["slowest_ttfb_ms"]), (170, 170))
        self.assertEqual(quality["cohorts"]["low"]["count"], 1)
        self.assertEqual(quality["cohorts"]["high"]["count"], 1)
        self.assertIsNone(quality["ttfb_p95_ms"])

    def test_slow_response_requires_comparable_base_successes_and_repeats(self):
        from monitor_analysis import SlowResponses

        track = SlowResponses()
        for i in range(5):
            self.assertIsNone(track.feed({"status": "ok", "cadence": "base", "ttfb_ms": 100}, i * 30))
        self.assertIsNone(track.feed({"status": "ok", "cadence": "boost", "ttfb_ms": 900}, 146))
        self.assertIsNone(track.feed({"status": "ok", "cadence": "base", "ttfb_ms": 600}, 150))
        event = track.feed({"status": "ok", "cadence": "base", "ttfb_ms": 650}, 180)
        self.assertEqual(event["kind"], "slow_response")
        self.assertEqual((event["reference_count"], event["reference_median_ms"]), (5, 100))
        self.assertIsNone(track.feed({"status": "ok", "cadence": "base", "ttfb_ms": 700}, 210))
        self.assertEqual(track.feed({"status": "ok", "cadence": "base", "ttfb_ms": 120}, 240)["kind"],
                         "slow_recovery")
