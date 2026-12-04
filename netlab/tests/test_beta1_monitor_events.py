"""Regression checks for separately budgeted event capture."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from functools import partial
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import sys
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import monitor as monitor_module
from monitor import TARGET, BoostWindow, Monitor, config, render_report
from storage import Store


def wait_for(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := predicate():
            return result
        time.sleep(0.05)
    raise AssertionError("monitor did not reach the expected state")


def query_fixture(kind, *_args, **_kwargs):
    moment = time.monotonic_ns()
    rows = [{"name": "合成 WLAN", "id": "native", "rx": moment // 10_000,
             "tx": moment // 20_000, "scope": "physical"}] if kind == "counters" else []
    return {"status": "ok", "method": "GetIfTable2", "started_ns": moment, "ended_ns": moment, "rows": rows}


class MonitorEventTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name) / "监测")
        self.profile = self.store.save_profile({"name": "合成线路", "port": 10808, "protocol": "hy2"}, None)
        self.environment = self.store.save_environment({"tun": "off", "network_id": "fixture", "network_name": "Wi-Fi"})
        self.monitor = Monitor(self.store)
        self.addCleanup(self.finish)

    def finish(self):
        self.monitor.stop()
        self.monitor.join(4)

    def test_config_keeps_base_and_reserve_separate(self):
        limit = TARGET.limit
        settings = config({"duration": 60, "interval": 30, "reserve": limit, "boost": True})
        self.assertEqual((settings.get("base_budget"), settings.get("reserve"), settings["budget"]),
                         (limit * 2, limit, limit * 3))
        self.assertFalse(config({}).get("boost", True))
        for options in ({"reserve": limit, "budget": limit - 1}, {"reserve": limit * 13}, {"boost": 1}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                config(options)

    def test_cooldown_starts_when_the_boost_window_closes(self):
        window = BoostWindow()
        self.assertIsNone(window.request(0, "first", TARGET.limit))
        self.assertEqual(window.request(3, "overlapping", TARGET.limit)[0], "active")
        self.assertEqual(window.close(60), "first")
        self.assertEqual(window.request(121, "early", TARGET.limit)[0], "cooldown")
        self.assertEqual(window.request(180, "unfunded", TARGET.limit - 1)[0], "budget")
        self.assertIsNone(window.request(180, "second", TARGET.limit))

    def test_marks_do_not_spend_normal_budget_and_one_window_uses_reserve(self):
        sample = {"status": "ok", "ttfb_ms": 30, "total_ms": 43, "actual_bytes": 16_384,
                  "method": "HTTPS / SOCKS5h / stdlib"}
        with patch("monitor.query_windows", side_effect=query_fixture), patch.object(
                self.monitor, "active_probe", return_value=sample.copy()) as probe:
            session = self.monitor.start(self.profile, self.environment, {
                "duration": 60, "passive_interval": 2, "budget": TARGET.limit * 2, "reserve": TARGET.limit,
            })
            wait_for(lambda: self.monitor.status()["summary"].get("active_ok") == 1)
            ordinary = self.monitor.mark()
            requested = self.monitor.mark(boost=True)
            wait_for(lambda: self.monitor.status()["summary"].get("active_ok") == 2)
            repeat = self.monitor.mark(boost=True)
            timeline = wait_for(lambda: self.monitor.status() if any(
                event.get("event_id") == repeat["event_id"] and event["kind"] == "boost_skipped"
                for event in self.monitor.status()["events"]) else None)
            self.assertEqual(probe.call_count, 2)
            self.assertEqual((timeline["summary"]["base_used"], timeline["summary"]["boost_used"]), (16_384, 16_384))
            self.assertEqual(timeline["summary"]["used"], 32_768)
            self.assertEqual(sum(event["kind"] == "boost_start" for event in timeline["events"]), 1)
            active = [point for point in timeline["points"] if point["kind"] == "active"]
            self.assertEqual([(point["cadence"], point.get("event_id")) for point in active],
                             [("base", None), ("boost", requested["event_id"])])
            revisit = self.monitor.status(session["id"], minutes=1, event_id=ordinary["event_id"])
            self.assertEqual(revisit["window"]["event_id"], ordinary["event_id"])
            self.assertTrue(any(event.get("event_id") == ordinary["event_id"] for event in revisit["events"]))
            self.finish()

    def test_one_failure_event_then_recovery_reuses_the_incident_id(self):
        wall = time.time()
        tick = time.monotonic()
        clock = SimpleNamespace(monotonic=lambda: tick + (time.monotonic() - tick) * 35,
                                time=lambda: wall + (time.monotonic() - tick) * 35)
        kinds = iter(("timeout", "timeout", "timeout", "timeout", "ok"))

        def sample(*_arguments):
            status = next(kinds, "ok")
            return {"status": status, "actual_bytes": 16_384 if status == "ok" else 0,
                    "failure_stage": "first_byte" if status != "ok" else None, "ttfb_ms": 27 if status == "ok" else None}

        with patch.object(monitor_module, "time", clock), patch.object(monitor_module, "gap", return_value=False), patch(
                "monitor.query_windows", side_effect=query_fixture), patch.object(
                self.monitor, "active_probe", side_effect=sample):
            self.monitor.start(self.profile, self.environment, {
                "duration": 300, "interval": 30, "max_failures": 3, "boost": True,
                "reserve": TARGET.limit * 6,
            })
            timeline = wait_for(lambda: self.monitor.status() if any(
                event["kind"] == "recovery" for event in self.monitor.status()["events"]) else None, timeout=8)
            failures = [event for event in timeline["events"] if event["kind"] == "failure"]
            recovery = next(event for event in timeline["events"] if event["kind"] == "recovery")
            self.assertEqual(len(failures), 1)
            self.assertEqual(recovery["event_id"], failures[0]["event_id"])
            self.assertEqual(len([event for event in timeline["events"] if event["kind"] == "probe_failure"]), 4)
            self.assertEqual(sum(event["kind"] == "boost_start" for event in timeline["events"]), 1)
            self.assertIn("持续异常", render_report(timeline))
            self.finish()

    @unittest.skipUnless(shutil.which("openssl"), "local CONNECT/TLS fixture requires openssl")
    def test_monitor_uses_selected_connect_path_and_retains_stage_evidence(self):
        from https_probe import transfer
        from probes import Target
        from test_http_connect import HOST, HttpConnectTests

        HttpConnectTests.setUpClass()
        self.addCleanup(HttpConnectTests.doClassCleanups)
        fixture = HttpConnectTests()
        target = Target(TARGET.key, f"https://{HOST}/monitor", TARGET.expected, TARGET.limit, TARGET.seconds)
        response = b"HTTP/1.1 200 OK\r\nContent-Length: 16384\r\n\r\n" + b"x" * TARGET.expected
        with fixture.proxy(origin=response) as server, patch.object(monitor_module, "TARGET", target), patch.object(
                monitor_module, "transfer", partial(transfer, context=fixture.client_context)):
            port = server.server_address[1]
            current = self.store.save_profile({**self.profile["settings"], "port": port}, self.profile)
            session = self.monitor.start(current, self.environment, {"budget": TARGET.limit, "ingress": "http_connect"})
            timeline = wait_for(lambda: self.monitor.status() if self.monitor.status()["summary"].get("active_ok") else None)
            sample = next(point for point in timeline["points"] if point["kind"] == "active")
            self.assertEqual((session["ingress"], session["mode"]), ("http_connect", "explicit_http_connect"))
            self.assertEqual((sample["entry_method"], sample["cadence"], sample["actual_bytes"]),
                             ("http_connect", "base", 16_384))
            self.assertIn("http_connect", [stage["key"] for stage in sample["stages"]])
            self.assertEqual(server.attempts, ["http_connect"])
            self.assertEqual(server.origin_requests, [b"GET /monitor HTTP/1.1\r\n"])
            self.assertIn("HTTP CONNECT", render_report(timeline))
            self.finish()

    def test_event_window_keeps_marks_when_clock_moves_before_session_start(self):
        day = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
        started = day.isoformat(timespec="milliseconds")
        marked = (day - timedelta(minutes=10)).isoformat(timespec="milliseconds")
        stopped = (day - timedelta(minutes=9)).isoformat(timespec="milliseconds")
        event_id = "a" * 32
        with closing(self.store.connect()) as connection, connection:
            connection.execute("INSERT INTO monitor_sessions(id,started_utc,status,ended_utc,context) "
                               "VALUES ('clock',?,'stopped',?,'{}')", (started, stopped))
            connection.execute("INSERT INTO monitor_samples(session_id,utc,kind,status,data) "
                               "VALUES ('clock',?,'event','manual_mark',?)",
                               (marked, json.dumps({"event_id": event_id, "detail": "合成事件"})))
        view = self.monitor.status("clock", event_id=event_id)
        self.assertEqual(view["window"]["start_utc"], marked)
        self.assertEqual(view["window"]["end_utc"], stopped)
        self.assertEqual(view["events"][0]["event_id"], event_id)

    def test_cleanup_preview_only_applies_to_reviewed_expired_closed_sessions(self):
        now = datetime.now(timezone.utc)
        old = (now - timedelta(days=16)).isoformat(timespec="milliseconds")
        recent = (now - timedelta(days=10)).isoformat(timespec="milliseconds")
        with closing(self.store.connect()) as connection, connection:
            for identifier, status, end in (("1", "complete", old), ("2", "complete", recent), ("3", "running", None)):
                connection.execute("INSERT INTO monitor_sessions(id,started_utc,status,ended_utc,context) "
                                   "VALUES (?,?,?,?, '{}')", (identifier, old, status, end))
                connection.executemany("INSERT INTO monitor_samples(session_id,utc,kind,status,data) "
                                       "VALUES (?, ?, ?, 'ok', '{}')",
                                       [(identifier, old, kind) for kind in ("active", "passive", "event")])
        preview = self.monitor.cleanup_preview(14)
        self.assertEqual((preview["count"], preview["days"]), (2, 14))
        with self.assertRaises(ValueError):
            self.monitor.cleanup(14, before=preview["before"], expected_count=1)
        self.assertEqual(self.monitor.cleanup(14, before=preview["before"], expected_count=2), 2)
        with closing(self.store.connect()) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM monitor_samples").fetchone()[0], 7)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM monitor_sessions").fetchone()[0], 3)
