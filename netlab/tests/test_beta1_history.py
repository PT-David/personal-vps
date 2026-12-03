from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def observation(**changes):
    settings = {"device_id": "dev", "line_id": "line", "node_id": "node", "network_id": "net",
                "protocol": "hysteria2", "transport": "quic_udp", "tun": "off"}
    sample = {"target": "https_download", "target_url": "https://fixture.invalid/download", "direction": "download", "method": "SOCKS", "family": "IPv4",
              "expected_bytes": 4_000_000, "actual_bytes": 4_000_000, "status": "ok", "mbps": 10.0,
              "total_s": 3.2, "ttfb_s": 0.2}
    return {"settings": settings, "sample": sample, "revision": "rev", "mode": "quick",
            "details": {"path_verification": "unknown"}, "start_utc": "2026-12-03T00:00:00+00:00", **changes}


class HistoryViewTests(unittest.TestCase):
    def test_comparison_excludes_different_or_unknown_conditions(self):
        from history import condition, render_observations

        current = observation()
        same = observation()
        variants = [observation()]
        variants[0]["sample"]["family"] = None
        for key, value in (("network_id", "other"), ("tun", "on"), ("protocol", "vless")):
            different = observation()
            different["settings"][key] = value
            variants.append(different)
        for key, value in (("method", "other"), ("target", "another"), ("family", "IPv6")):
            different = observation()
            different["sample"][key] = value
            variants.append(different)
        self.assertEqual(condition(current), condition(same))
        self.assertTrue(all(condition(row) != condition(current) for row in variants))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            current_report = root / "reports/quick/2026-12-03/new.html"
            other_dir = root / "reports/quick/2026-12-02"
            other_dir.mkdir(parents=True)
            (other_dir / "旧 #.html").write_text("test", encoding="utf-8")
            same["report"] = "reports/quick/2026-12-02/旧 #.html"
            variants[0]["report"] = "../../sensitive.html"
            html = render_observations(root, current_report, current, [same, *variants])
        self.assertEqual(html.count("<circle"), 2)
        self.assertIn("记录条件相同", html)
        self.assertIn("条件不同", html)
        self.assertIn("条件未知", html)
        self.assertIn("%23.html", html)
        self.assertNotIn("sensitive.html", html)

    def test_interface_defaults_keep_raw_duplicates_accessible(self):
        from history import partition_interfaces

        common = {"rx": 120, "tx": 20}
        rows = [
            {"id": "filter", "scope": "virtual", **common},
            {"id": "wlan", "scope": "physical", **common},
            {"id": "loop", "scope": "loopback", "rx": 0, "tx": 0},
            {"id": "route", "scope": "virtual", "rx": 30, "tx": 8},
        ]
        featured, folded = partition_interfaces(rows, {"route", "filter"}, {})
        self.assertEqual([row["id"] for row in featured], ["wlan", "route"])
        self.assertEqual([row["id"] for row in folded], ["filter", "loop"])
        self.assertEqual(len(featured) + len(folded), len(rows))

    def test_quick_with_disabled_selection_does_not_record_or_choose_another_line(self):
        from contextlib import closing
        import os
        import subprocess
        from storage import Store
        from test_beta1_data import old_database

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            old_database(root)
            store = Store(root)
            store.set_active("p1", False)
            script = Path(__file__).resolve().parents[1] / "netlab.py"
            result = subprocess.run(
                [sys.executable, str(script), "--data-dir", str(root), "--plain", "quick"],
                stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=10,
            )
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn("没有选中的启用档案", result.stdout)
            with closing(store.connect()) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM runs").fetchone()[0], 5)

    def test_history_menu_filters_and_opens_only_the_selected_report(self):
        from data_menu import history_menu
        from storage import Store
        from test_beta1_data import old_database

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _, report = old_database(root)
            store = Store(root)
            from io import StringIO
            from terminal import Terminal
            stream = StringIO()
            opened = []
            ui = Terminal(StringIO("f\n6\n1\n1\no\n0\n0\n"), stream, plain=True)
            history_menu(store, ui, opened.append)
            messages = stream.getvalue().splitlines()
            self.assertEqual(opened, [report.resolve()])
            self.assertTrue(any("实收数据" in item and "4,000,000 B" in item for item in messages))
            self.assertTrue(any("请求耗时" in item and "4.250 秒" in item for item in messages))
