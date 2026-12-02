import os
from pathlib import Path
import shutil
import socket
import socketserver
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
SCRIPT = Path(__file__).resolve().parents[1] / "netlab.py"


class QuickTests(unittest.TestCase):
    def test_first_run_and_reuse_save_offline_reports_after_socks_failure(self):
        with tempfile.TemporaryDirectory(prefix="NetLab 测试 ") as directory, socket.socket() as refused:
            refused.bind(("127.0.0.1", 0))
            port = refused.getsockname()[1]
            data = Path(directory)
            for answers in (f"CS <本地>\nHY2\n{port}\n\n\n\n", ""):
                run = subprocess.run(
                    [sys.executable, str(SCRIPT), "--data-dir", directory, "--plain", "quick"],
                    input=answers, text=True, encoding="utf-8", capture_output=True,
                    env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=20,
                )
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertEqual(len(list(data.glob("reports/quick/*/*.html"))), 2)
            self.assertIn("CS &lt;本地&gt;", next(data.glob("reports/quick/*/*.html")).read_text(encoding="utf-8"))
            with sqlite3.connect(data / "netlab.sqlite3") as db:
                self.assertEqual(db.execute("SELECT count(*) FROM config_versions").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT count(*) FROM runs WHERE status = 'partial'").fetchone()[0], 2)
                self.assertEqual(db.execute("SELECT count(*) FROM samples WHERE status = 'socks_unavailable'").fetchone()[0], 2)
                self.assertEqual(db.execute("SELECT sum(application_bytes) FROM runs").fetchone()[0], 0)

    @unittest.skipUnless(shutil.which("curl"), "curl is required for the loopback fixture")
    def test_curl_preserves_partial_bytes_and_rejects_oversized_chunked_body(self):
        from probes import ProcessGroup, Target, curl_version, transfer

        curl = shutil.which("curl")
        processes = ProcessGroup()
        if curl_version(curl, processes)[1] < (8, 4, 0):
            self.skipTest("curl 8.4+ is required for bounded-response test")

        class SocksFixture(socketserver.StreamRequestHandler):
            def handle(self):
                greeting = self.rfile.read(2)
                self.rfile.read(greeting[1])
                self.wfile.write(b"\x05\x00")
                address_type = self.rfile.read(4)[3]
                length = {1: 4, 4: 16}.get(address_type)
                if length is None:
                    length = self.rfile.read(1)[0]
                self.rfile.read(length + 2)
                self.wfile.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
                request = self.rfile.readline()
                while self.rfile.readline() not in (b"\r\n", b""):
                    pass
                common = b"HTTP/1.1 200 OK\r\nConnection: close\r\n"
                if b"/full " in request:
                    response = common + b"Content-Length: 4\r\n\r\n1234"
                elif b"/partial " in request:
                    response = common + b"Content-Length: 4\r\n\r\n12"
                else:
                    response = common + b"Transfer-Encoding: chunked\r\n\r\n20\r\n" + b"x" * 32 + b"\r\n0\r\n\r\n"
                try:
                    self.wfile.write(response)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        with socketserver.ThreadingTCPServer(("127.0.0.1", 0), SocksFixture) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                for path, status, received in (("full", "ok", 4), ("partial", "partial", 2), ("large", "budget_limit", None)):
                    with self.subTest(path=path):
                        target = Target(path, f"http://127.0.0.1/{path}", 4, 8, 2)
                        sample = transfer(curl, server.server_address[1], target, processes)
                        self.assertEqual(sample["status"], status)
                        if received is None:
                            self.assertLessEqual(sample["actual_bytes"], 8)
                        else:
                            self.assertEqual(sample["actual_bytes"], received)
            finally:
                server.shutdown()
                worker.join()
