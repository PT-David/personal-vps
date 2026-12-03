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
        greeting = self.rfile.read(2)
        if not greeting:
            return  # Line availability check opens and closes without a SOCKS message.
        self.rfile.read(greeting[1])
        self.wfile.write(b"\x05\x00")
        version, command, _, address_type = self.rfile.read(4)
        if (version, command, address_type) != (5, 1, 3):
            return
        host = self.rfile.read(self.rfile.read(1)[0])
        port = int.from_bytes(self.rfile.read(2), "big")
        if host != b"speed.cloudflare.com" or port != 443:
            return
        self.wfile.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
        try:
            with self.server.context.wrap_socket(self.request, server_side=True) as tls, tls.makefile("rb") as request:
                _, path, _ = request.readline().split()
                while request.readline() not in (b"\r\n", b""):
                    pass
                self.server.requests.append(path)
                head = b"HTTP/1.1 200 OK\r\nConnection: close\r\n"
                if path == b"/cdn-cgi/trace":
                    contents = b"ip=203.0.113.21\nloc=TW\ncolo=HKG\n"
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
            answers = f"CS <本地>\n2\n{self.port}\noff\n\n"
            result = subprocess.run([sys.executable, str(SCRIPT), "--data-dir", directory, "--plain", "quick"],
                                    input=answers, encoding="utf-8", capture_output=True, env=env, timeout=25)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            data = Path(directory)
            with closing(sqlite3.connect(data / "data/netlab.sqlite3")) as db:
                row = db.execute("SELECT status, application_bytes, report FROM runs").fetchone()
                self.assertEqual(row[0], "complete")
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
                self.assertEqual(netlab.run_quick(store, profile, lambda message: None), 0)
            self.assertEqual(len(self.server.requests), before)
            with closing(store.connect()) as db:
                count = db.execute("SELECT count(*) FROM samples WHERE status = 'budget_exhausted'").fetchone()[0]
            self.assertEqual(count, 4)

    def test_https_progresses_while_windows_snapshot_waits(self):
        import netlab
        from storage import Store

        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            profile = store.save_profile(
                {"name": "测试", "protocol": "hysteria2", "protocol_raw": "HY2", "transport": "quic_udp",
                 "port": self.port, "tun": "off", "entry_allowed": False}, None,
            )
            starting_requests = len(self.server.requests)

            def slow_snapshot(port, processes, *, counters_only=False):
                if not counters_only:
                    deadline = time.monotonic() + 3
                    while len(self.server.requests) == starting_requests and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertGreater(len(self.server.requests), starting_requests)
                return {"status": "ok", "interfaces": [], "owners": [], "queries": []}

            with patch.object(netlab, "windows_snapshot", side_effect=slow_snapshot), \
                    patch.dict(os.environ, SSL_CERT_FILE=str(self.certificate)):
                self.assertEqual(netlab.run_quick(store, profile, lambda message: None), 0)
            with closing(store.connect()) as db:
                self.assertEqual(db.execute("SELECT status FROM runs").fetchone()[0], "complete")
