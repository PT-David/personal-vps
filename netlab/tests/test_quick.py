from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import socket
import socketserver
import ssl
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
SCRIPT = Path(__file__).resolve().parents[1] / "netlab.py"


class FixtureHandler(socketserver.StreamRequestHandler):
    def handle(self):
        first = self.request.recv(1, socket.MSG_PEEK)
        if not first:
            return  # The line availability check opens and closes without sending data.
        scenario = getattr(self.server, "scenario", "")
        if first == b"C":
            if self.rfile.readline(512) != b"CONNECT speed.cloudflare.com:443 HTTP/1.1\r\n":
                return
            for _ in range(10):
                if self.rfile.readline(512) == b"\r\n":
                    self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    break
            else:
                return
        elif not self.socks_tunnel(scenario):
            return
        self.serve_tls(scenario)

    def socks_tunnel(self, scenario):
        greeting = self.rfile.read(2)
        self.rfile.read(greeting[1])
        if scenario == "handshake_rejected":
            self.wfile.write(b"\x05\xff")
            return False
        if scenario == "handshake_timeout":
            self.request.recv(1)
            return False
        self.wfile.write(b"\x05\x00")
        version, command, _, address_type = self.rfile.read(4)
        if (version, command, address_type) != (5, 1, 3):
            return False
        host = self.rfile.read(self.rfile.read(1)[0])
        port = int.from_bytes(self.rfile.read(2), "big")
        if host != b"speed.cloudflare.com" or port != 443:
            return False
        if scenario == "connect_rejected":
            self.wfile.write(b"\x05\x05\x00\x01")
            return False
        self.wfile.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
        return True

    def serve_tls(self, scenario):
        if scenario == "tls_eof":
            return
        if scenario == "tls_timeout":
            while self.request.recv(4096):
                pass
            return
        try:
            with self.server.context.wrap_socket(self.request, server_side=True) as tls, tls.makefile("rb") as request:
                _, path, _ = request.readline().split()
                while request.readline() not in (b"\r\n", b""):
                    pass
                self.server.requests.append(path)
                if scenario == "no_first_byte":
                    tls.recv(1)
                    return
                head = b"HTTP/1.1 200 OK\r\nConnection: close\r\n"
                if path == b"/cdn-cgi/trace":
                    contents = b"ip=203.0.113.21\nloc=TW\ncolo=HKG\n"
                elif scenario == "incomplete_download" and path == b"/__down?bytes=4000000":
                    tls.sendall(head + b"Content-Length: 4000000\r\n\r\n" + b"x" * 8192)
                    return
                elif path.startswith(b"/__down?bytes="):
                    contents = b"x" * int(path.partition(b"=")[2])
                elif path == b"/slow":
                    tls.sendall(head + b"Content-Length: 4\r\n\r\n12")
                    time.sleep(0.45)
                    return
                elif path == b"/partial":
                    tls.sendall(head + b"Content-Length: 4\r\n\r\n12")
                    return
                else:
                    tls.sendall(head + b"Transfer-Encoding: chunked\r\n\r\n20\r\n" + b"x" * 32 + b"\r\n0\r\n\r\n")
                    return
                tls.sendall(head + f"Content-Length: {len(contents)}\r\n\r\n".encode("ascii") + contents)
        except (OSError, ValueError):
            pass


@unittest.skipUnless(shutil.which("openssl"), "local TLS fixture requires openssl to generate a temporary certificate")
class HttpsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workspace = tempfile.TemporaryDirectory(prefix="NetLab TLS ")
        cls.addClassCleanup(cls.workspace.cleanup)
        cert = Path(cls.workspace.name) / "ca.pem"
        key = Path(cls.workspace.name) / "key.pem"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
             "-subj", "/CN=speed.cloudflare.com", "-addext", "subjectAltName=DNS:speed.cloudflare.com",
             "-keyout", str(key), "-out", str(cert)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.certificate = cert
        cls.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), FixtureHandler)
        cls.addClassCleanup(cls.server.server_close)
        cls.server.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cls.server.context.load_cert_chain(cert, key)
        cls.server.requests = []
        cls.worker = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.worker.start()
        cls.addClassCleanup(cls.worker.join)
        cls.addClassCleanup(cls.server.shutdown)
        cls.port = cls.server.server_address[1]

    def test_real_https_nonzero_sqlite_and_html_ignores_curl_and_ambient_proxy(self):
        with tempfile.TemporaryDirectory(prefix="NetLab 测试 ") as directory:
            env = {**os.environ, "PATH": directory, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
                   "SSL_CERT_FILE": str(self.certificate), "HTTPS_PROXY": "http://127.0.0.1:1",
                   "ALL_PROXY": "http://127.0.0.1:1", "NO_PROXY": "*"}
            answers = f"\nCS <本地>\n2\n{self.port}\n1\n"
            result = subprocess.run([sys.executable, str(SCRIPT), "--data-dir", directory, "--plain", "start"],
                                    input=answers, encoding="utf-8", capture_output=True, env=env, timeout=25)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            data = Path(directory)
            with closing(sqlite3.connect(data / "data/netlab.sqlite3")) as db:
                row = db.execute("SELECT details, application_bytes, report FROM runs").fetchone()
                self.assertEqual(json.loads(row[0])["modules"]["https"], "complete")
                samples = [json.loads(value) for (value,) in db.execute("SELECT details FROM samples")]
            targets = {s["target"]: s for s in samples}
            self.assertEqual(targets["https_small"]["actual_bytes"], 16_384)
            self.assertEqual(targets["https_download"]["actual_bytes"], 4_000_000)
            self.assertAlmostEqual(targets["https_download"]["mbps"],
                                   32_000_000 / (targets["https_download"]["wall_s"] * 1_000_000))
            self.assertEqual(row[1], sum(s.get("actual_bytes") or 0 for s in samples))
            report = (data / row[2]).read_text(encoding="utf-8")
            self.assertIn("CS &lt;本地&gt;", report)
            self.assertIn("<td>4000000</td>", report)
            self.assertNotIn("203.0.113.21", report)

    def test_tls_preserves_partial_and_timeout_and_bounds_chunked_payload(self):
        from https_probe import transfer
        from probes import ProcessGroup, Target

        context = ssl.create_default_context(cafile=str(self.certificate))
        for path, timeout, status, received in (
            ("partial", 2, "partial", 2), ("slow", 0.25, "timeout_partial", 2), ("overlarge", 2, "budget_limit", 8),
        ):
            with self.subTest(path=path):
                target = Target(path, f"https://speed.cloudflare.com/{path}", 4, 8, timeout)
                sample = transfer(self.port, target, ProcessGroup(), context=context)
                self.assertEqual((sample["status"], sample["actual_bytes"]), (status, received))
        untrusted = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        sample = transfer(self.port, Target("bad", "https://speed.cloudflare.com/slow", 4, 8, 2),
                          ProcessGroup(), context=untrusted)
        self.assertEqual(sample["status"], "tls_verify_failed")

    def test_records_protocol_phases_without_guessing_target_or_losing_partial_metrics(self):
        from https_probe import STAGE_LABELS, transfer
        from probes import ProcessGroup, Target

        context = ssl.create_default_context(cafile=str(self.certificate))
        values = [
            ("handshake_rejected", "socks_handshake", "socks_handshake_failed", 255),
            ("handshake_timeout", "socks_handshake", "timeout", None),
            ("connect_rejected", "socks_connect", "socks_handshake_failed", 5),
            ("tls_eof", "tls", "failed", None),
            ("tls_timeout", "tls", "timeout", None),
            ("no_first_byte", "first_byte", "timeout", None),
        ]
        try:
            for scenario, expected_stage, status, code in values:
                with self.subTest(scenario=scenario):
                    self.server.scenario = scenario
                    sample = transfer(self.port, Target("sample", "https://speed.cloudflare.com/partial", 4, 32, 0.65),
                                      ProcessGroup(), context=context)
                    self.assertEqual(sample["status"], status)
                    self.assertEqual(sample["failure_stage"], expected_stage)
                    self.assertEqual(sample["failure_stage_label"], STAGE_LABELS[expected_stage])
                    rows = {stage["key"]: stage for stage in sample["stages"]}
                    self.assertEqual(list(rows), list(STAGE_LABELS))
                    self.assertEqual(rows["local_tcp"]["status"], "ok")
                    self.assertIsNotNone(rows[expected_stage]["elapsed_ms"])
                    self.assertIsNone(rows["payload"]["elapsed_ms"])
                    if code is not None:
                        self.assertEqual(rows[expected_stage]["code"], code)
                    self.assertIsNone(sample["family"])
            self.server.scenario = ""
            for path, seconds, status, received in (("partial", 2, "partial", 2), ("slow", 0.3, "timeout_partial", 2)):
                sample = transfer(self.port, Target("sample", f"https://speed.cloudflare.com/{path}", 4, 8, seconds),
                                  ProcessGroup(), context=context)
                self.assertEqual((sample["status"], sample["actual_bytes"], sample["failure_stage"]),
                                 (status, received, "payload"))
                self.assertGreater(sample["mbps"], 0)
                self.assertIsNotNone(sample["ttfb_s"])
            sample = transfer(self.port, Target("sample", "https://speed.cloudflare.com/__down?bytes=4", 4, 8, 2),
                              ProcessGroup(), context=context)
            self.assertEqual(sample["status"], "ok")
            self.assertNotIn("failure_stage", sample)
            self.assertEqual([stage["status"] for stage in sample["stages"]], ["ok"] * len(STAGE_LABELS))
            group = ProcessGroup()
            self.server.scenario = "no_first_byte"
            timer = threading.Timer(0.45, group.stop)
            timer.start()
            try:
                cancelled = transfer(self.port, Target("sample", "https://speed.cloudflare.com/partial", 4, 8, 3),
                                     group, context=context)
                self.assertEqual(cancelled["status"], "cancelled")
                self.assertEqual(cancelled["failure_stage"], "first_byte")
            finally:
                timer.cancel()
                timer.join()
        finally:
            self.server.scenario = ""

    def test_budget_skips_unreserved_requests_even_with_a_listening_proxy(self):
        import netlab
        from storage import Store

        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            profile = store.save_profile(
                {"name": "测试", "protocol": "hysteria2", "protocol_raw": "HY2", "transport": "quic_udp",
                 "port": self.port, "tun": "off", "entry_allowed": False}, None,
            )
            before = len(self.server.requests)
            with patch.object(netlab, "LINE_BUDGET", 1):
                self.assertEqual(netlab.run_quick(store, profile, lambda message: None).exit_code, 0)
            self.assertEqual(len(self.server.requests), before)
            with closing(store.connect()) as db:
                count = db.execute("SELECT count(*) FROM samples WHERE status = 'budget_exhausted'").fetchone()[0]
            self.assertEqual(count, 4)

    def test_https_waits_for_start_counter_but_not_for_slow_metadata(self):
        import netlab
        from storage import Store
        from windows_metrics import unavailable_query

        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            profile = store.save_profile(
                {"name": "测试", "protocol": "hysteria2", "protocol_raw": "HY2", "transport": "quic_udp",
                 "port": self.port, "tun": "off", "entry_allowed": False}, None,
            )
            baseline = len(self.server.requests)
            finished = threading.Event()
            ticks = []

            def query(kind, port, processes, **limits):
                if kind != "counters":
                    finished.wait(6.71)
                    return unavailable_query(kind, "timeout", reason="slow_child", attempts=1)
                if not ticks:
                    time.sleep(0.035)
                    self.assertEqual(len(self.server.requests), baseline)
                else:
                    self.assertGreater(len(self.server.requests), baseline)
                when = time.monotonic_ns()
                ticks.append(when)
                row = {"id": "i", "name": "test", "scope": "physical", "rx": 100 * len(ticks), "tx": len(ticks)}
                return {**unavailable_query(kind, "ok"), "started_ns": when, "ended_ns": when, "rows": [row]}

            try:
                with patch.object(netlab, "query_windows", side_effect=query), \
                        patch.object(netlab, "METADATA_SECONDS", 0.12), \
                        patch.dict(os.environ, SSL_CERT_FILE=str(self.certificate)):
                    start = time.monotonic()
                    self.assertEqual(netlab.run_quick(store, profile, lambda message: None).exit_code, 0)
                    self.assertLess(time.monotonic() - start, 4)
            finally:
                finished.set()
            with closing(store.connect()) as db:
                status, details_json, report_path = db.execute("SELECT status, details, report FROM runs").fetchone()
            details = json.loads(details_json)
            self.assertEqual(status, "partial")
            self.assertEqual(details["modules"], {
                "https": "complete", "counters": "ok", "gateways": "timeout", "owners": "timeout"
            })
            usage = details["interface_usage"]
            self.assertEqual(usage["rows"][0]["rx"], 100)
            self.assertLessEqual(ticks[0], usage["workload_ns"][0])
            self.assertGreaterEqual(ticks[1], usage["workload_ns"][1])
            html = (Path(directory) / report_path).read_text(encoding="utf-8")
            self.assertIn("部分完成", html)
            self.assertIn("已覆盖 HTTPS 负载窗口", html)

    def test_slow_initial_counter_is_never_reused_as_a_late_start(self):
        import netlab
        from storage import Store
        from windows_metrics import unavailable_query

        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            profile = store.save_profile(
                {"name": "测试", "protocol": "hysteria2", "protocol_raw": "HY2", "transport": "quic_udp",
                 "port": self.port, "tun": "off", "entry_allowed": False}, None,
            )
            finished = threading.Event()
            count_attempts = []

            def query(kind, port, processes, **limits):
                if kind == "counters":
                    count_attempts.append(kind)
                    finished.wait(6.71)
                return unavailable_query(kind, "timeout", reason="slow_child", attempts=1)

            try:
                with patch.object(netlab, "query_windows", side_effect=query), \
                        patch.object(netlab, "START_SECONDS", 0.06), \
                        patch.dict(os.environ, SSL_CERT_FILE=str(self.certificate)):
                    netlab.run_quick(store, profile, lambda message: None)
            finally:
                finished.set()
            with closing(store.connect()) as db:
                details = json.loads(db.execute("SELECT details FROM runs").fetchone()[0])
            self.assertEqual(count_attempts, ["counters"])
            self.assertEqual(details["modules"]["https"], "complete")
            self.assertEqual(details["interface_usage"]["reason"], "start_unavailable")
            self.assertIsNone(details["interface_usage"]["seconds"])

    @unittest.skipUnless(sys.platform == "win32", "actual Windows cmd and native counters")
    def test_packaged_launchers_do_two_real_windows_quick_runs(self):
        import zipfile
        from package_windows import build
        from test_beta1_data import old_database

        with tempfile.TemporaryDirectory(prefix="NetLab 包测试 ") as directory:
            base = Path(directory)
            archive, _ = build(base / "dist")
            root = base / "中文 下载 包"
            with zipfile.ZipFile(archive) as package:
                package.extractall(root)
            old_database(root)
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "SSL_CERT_FILE": str(self.certificate)}
            commands = (
                ("Start.cmd", f"3\n1\nCS fixture\n2\n{self.port}\n1\n0\ne\n2\ns\n1\n4\n1\n0\n0\n0\ne\n1\ns\n0\n",
                 ["--interactive", "--plain"]),
                ("Quick.cmd", "m\ne\n1\nq\n", ["--interactive", "--plain", "--ingress", "http_connect"]),
                ("Start.cmd", "5\n1\n1\n0\n0\n", ["--plain"]),
            )
            evidence = []
            for filename, inputs, flags in commands:
                result = subprocess.run([os.environ["ComSpec"], "/d", "/c", "call", str(root / filename), *flags],
                                        input=inputs, text=True, encoding="utf-8", errors="replace", cwd=base,
                                        env={**env, "NO_COLOR": "1", "COLUMNS": "48"}, capture_output=True, timeout=45)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                evidence.append(result.stdout)
            console = "\n".join(evidence)
            for title in ("主菜单", "快捷建档", "正在快测", "本次快测", "最近运行"):
                self.assertIn("NetLab  /  " + title, console)
            for line in console.splitlines():
                if "NetLab  /  " in line or line.lstrip().startswith(("[1]", "[2]", "[3]")) or "应用测量" in line:
                    print(f"Windows CLI | {line.strip()}")
            with closing(sqlite3.connect(root / "data/netlab.sqlite3")) as db:
                rows = db.execute("SELECT details, report FROM runs WHERE id NOT IN ('r0','r1','r2','r3','r4') ORDER BY start_utc").fetchall()
                self.assertEqual(db.execute("SELECT count(*) FROM config_versions").fetchone()[0], 4)
                self.assertEqual(db.execute("SELECT application_bytes FROM runs WHERE id='r0'").fetchone()[0], 4_000_000)
                from storage import VERSION as SCHEMA_VERSION
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
            self.assertTrue((root / "reports/quick/2026-12-03/old.html").is_file())
            self.assertEqual(len(list((root / "backups").glob("pre-v2-*.zip"))), 1)
            self.assertEqual(len(list((root / "backups").glob("netlab-*.zip"))), 1)
            exported = list((root / "exports").glob("netlab-share-*.zip"))
            self.assertEqual(len(exported), 1)
            with zipfile.ZipFile(exported[0]) as archive:
                payload = archive.read("run.json")
                self.assertNotIn(b"CS fixture", payload)
                self.assertIn(b"4000000", payload)
            self.assertEqual(len(rows), 2)
            scenarios = (("off", "socks5", "explicit_socks"), ("on", "http_connect", "explicit_http_connect"))
            for (details_json, report_path), (expected_tun, ingress, mode) in zip(rows, scenarios):
                details = json.loads(details_json)
                self.assertEqual(details["environment"]["tun"], expected_tun)
                self.assertEqual(details["mode"], mode)
                self.assertEqual(details["entry_method"], ingress)
                usage = details["interface_usage"]
                self.assertEqual(".".join(details["runtime"]["python"].split(".")[:2]),
                                 f"{sys.version_info.major}.{sys.version_info.minor}")
                self.assertEqual(details["modules"]["https"], "complete", details["modules"])
                self.assertIn(usage["status"], {"ok", "partial"}, usage["reason"])
                self.assertTrue(any(row["rx"] is not None and row["tx"] is not None for row in usage["rows"]))
                self.assertLessEqual(usage["start_ns"], usage["workload_ns"][0])
                self.assertGreaterEqual(usage["end_ns"], usage["workload_ns"][1])
                self.assertTrue((root / report_path).is_file())
                print(f"Windows packaged quick ({ingress}): {usage['status']}; {usage['seconds']:.3f}s window, "
                      f"{details['elapsed_seconds']:.3f}s total")
