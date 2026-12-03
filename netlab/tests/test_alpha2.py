from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class Alpha2Tests(unittest.TestCase):
    def test_protocol_aliases_change_entry_plan_without_verifying_node(self):
        from profiles import entry_checks, normalize_settings

        for label in ("hy2", " HY2 ", "Hysteria2", " Hysteria  2 "):
            cfg = normalize_settings({"protocol": label, "entry": "192.0.2.2", "entry_port": 443})
            self.assertEqual((cfg["protocol"], cfg["protocol_raw"], cfg["transport"]), ("hysteria2", label, "quic_udp"))
            self.assertEqual(entry_checks(cfg), ("icmp", "quic_unmeasured"))
        cfg = normalize_settings({"protocol": "Hysteria 1", "entry": "192.0.2.2", "entry_port": 443})
        self.assertEqual(entry_checks(cfg), ("icmp", "transport_unknown"))
        cfg = normalize_settings({"protocol": "VLESS", "transport": "ws_tcp", "entry": "192.0.2.2", "entry_port": 443})
        self.assertEqual(entry_checks(cfg), ("icmp", "tcp"))
        self.assertEqual(entry_checks({**cfg, "entry_allowed": False}), ())

    def test_portable_data_follow_moved_package_without_overriding_cwd(self):
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder, socket.socket() as refused:
            outside = Path(folder)
            package = outside / "异地 工具"
            app = package / "app"
            app.mkdir(parents=True)
            for path in source.glob("*.py"):
                shutil.copyfile(path, app / path.name)
            refused.bind(("127.0.0.1", 0))
            port = refused.getsockname()[1]
            no_curl = {**os.environ, "PATH": str(outside), "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
            args = [sys.executable, str(app / "netlab.py"), "--plain", "start"]
            run = subprocess.run(args, input=f"\n测试线路\n2\n{port}\noff\n\n", text=True, encoding="utf8",
                                 cwd=outside, env=no_curl, capture_output=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            old = package
            package = old.rename(outside / "移动 后")
            args[1] = str(package / "app/netlab.py")
            args[-1] = "quick"
            run = subprocess.run(args, input="", text=True, encoding="utf8",
                                 cwd=outside, env=no_curl, capture_output=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertEqual(len(list(package.glob("reports/quick/*/*.html"))), 2)
            self.assertEqual(len(list(package.glob("logs/*.json"))), 2)
            self.assertFalse((outside / "data").exists())
            with closing(sqlite3.connect(package / "data/netlab.sqlite3")) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM config_versions").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT status, application_bytes FROM runs").fetchall(),
                                 [("partial", 0), ("partial", 0)])
                self.assertEqual(db.execute("SELECT DISTINCT status FROM samples WHERE target LIKE 'https_%'").fetchall(),
                                 [("not_measured",)])

    def test_alpha1_import_copies_history_once_without_overwriting(self):
        from storage import Store, import_alpha1

        with tempfile.TemporaryDirectory() as folder:
            workspace = Path(folder)
            from test_beta1_data import LEGACY
            source = workspace / "legacy"
            report = source / "reports/quick/2026-12-03/old.html"
            report.parent.mkdir(parents=True)
            report.write_text("旧报告", encoding="utf-8")
            revision = "alpha1-revision"
            stamp = "2026-12-03T00:00:00.000+00:00"
            with closing(sqlite3.connect(source / "netlab.sqlite3")) as db, db:
                db.executescript(LEGACY + "PRAGMA user_version = 1;")
                settings = {"name": "旧档案", "protocol": " HY2 ", "port": 10808, "tun": "off"}
                db.execute("INSERT INTO config_versions VALUES(?,?,?,?)",
                           (revision, "alpha1-profile", stamp, json.dumps(settings)))
                db.execute("INSERT INTO profiles VALUES(?,?)", ("alpha1-profile", revision))
                db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?)",
                           ("alpha1-run", revision, "quick", stamp, stamp, "partial", "{}", 0,
                            report.relative_to(source).as_posix()))
            current = Store(workspace / "current")
            import_alpha1(source, current)
            self.assertEqual(current.latest_profile()["settings"]["protocol"], "hysteria2")
            self.assertEqual(current.latest_profile()["settings"]["protocol_raw"], " HY2 ")
            self.assertEqual(current.latest_profile()["revision"], revision)
            self.assertEqual(current.latest_report().read_text(encoding="utf-8"), "旧报告")
            with self.assertRaises(ValueError):
                import_alpha1(source, current)
            self.assertEqual(report.read_text(encoding="utf-8"), "旧报告")

    def test_curl_diagnostics_keep_previous_failure_reasons_separate(self):
        from probes import ProcessGroup, curl_diagnostics
        executable = "curl.exe"
        processes = ProcessGroup()
        self.assertEqual(curl_diagnostics(None, processes)["status"], "curl_missing")
        for response, status in (
            ((0, b"curl 8.13.0 (Windows) Schannel\n", None), "ok"),
            ((0, b"curl 8.3.0 (Windows) Schannel\n", None), "curl_unsupported"),
            ((0, b"unexpected stdout", None), "curl_bad_version"),
            ((None, b"", "timeout"), "curl_startup_timeout"),
            ((2, b"", None), "curl_start_failed"),
        ):
            with self.subTest(status=status), patch.object(processes, "run", return_value=response):
                self.assertEqual(curl_diagnostics(executable, processes)["status"], status)

    def test_windows_queries_keep_native_status_and_errors_separate(self):
        from probes import ProcessGroup
        from windows_metrics import query_windows
        processes = ProcessGroup()
        results = {
            "counters": {"status": "ok", "started_ns": 12, "ended_ns": 13, "rows": [{"id": "a", "rx": 17}]},
            "gateways": {},
            "owners": {"status": "failed", "reason": "ip_helper_error", "system_code": 5},
        }

        with patch("windows_metrics.sys.platform", "win32"), patch(
                "windows_native.read_native", side_effect=lambda kind, port, mark: results[kind]):
            collected = {kind: query_windows(kind, 10808, processes) for kind in results}
        self.assertEqual(collected["counters"]["rows"][0]["rx"], 17)
        self.assertEqual(collected["gateways"]["reason"], "invalid_native_result")
        self.assertEqual(collected["owners"]["system_code"], 5)
