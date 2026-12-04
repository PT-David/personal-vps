from contextlib import contextmanager
from pathlib import Path
import shutil
import socket
import socketserver
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from https_probe import STAGE_LABELS, transfer
from probes import ProcessGroup, Target, background


HOST = "fixture.invalid"
ACCEPT = b"HTTP/1.1 200 Connection Established\r\n\r\n"


class ProxyFixture(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(3)
        try:
            self.exchange()
        except OSError:
            pass  # A cancelled or rejected client can close while the fixture is waiting.

    def exchange(self):
        first = self.request.recv(1, socket.MSG_PEEK)
        if not first:
            return
        method = "socks5" if first == b"\x05" else "http_connect"
        self.server.attempts.append(method)
        if self.server.mode not in ("mixed", method):
            self.request.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n" if method == "socks5" else b"\x05\xff")
            return
        if method == "socks5":
            if self.rfile.read(3) != b"\x05\x01\x00":
                return
            self.request.sendall(b"\x05\x00")
            expected = b"\x05\x01\x00\x03" + bytes([len(HOST)]) + HOST.encode() + b"\x01\xbb"
            if self.rfile.read(len(expected)) != expected:
                return
            self.request.sendall(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
        else:
            request = []
            while (line := self.rfile.readline(1024)) not in (b"\r\n", b""):
                request.append(line)
            self.server.connect_requests.append(request)
            self.server.connect_seen.set()
            if self.server.reply is None:
                self.request.recv(1)
                return
            for part in self.server.reply:
                self.request.sendall(part)
                if len(self.server.reply) > 1:
                    time.sleep(0.01)
        if self.server.origin is None:
            return
        with self.server.tls.wrap_socket(self.request, server_side=True) as tls, tls.makefile("rb") as request:
            first = request.readline()
            while request.readline() not in (b"\r\n", b""):
                pass
            self.server.origin_requests.append(first)
            tls.sendall(self.server.origin)


@unittest.skipUnless(shutil.which("openssl"), "local TLS fixture requires openssl")
class HttpConnectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        workspace = tempfile.TemporaryDirectory(prefix="NetLab CONNECT ")
        cls.addClassCleanup(workspace.cleanup)
        certificate, key = (Path(workspace.name) / name for name in ("cert.pem", "key.pem"))
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", f"/CN={HOST}", "-addext", f"subjectAltName=DNS:{HOST}",
                        "-keyout", str(key), "-out", str(certificate)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cls.server_context.load_cert_chain(certificate, key)
        cls.client_context = ssl.create_default_context(cafile=str(certificate))

    @contextmanager
    def proxy(self, mode="http_connect", *, reply=(ACCEPT,),
              origin=b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\n1234"):
        with socketserver.ThreadingTCPServer(("127.0.0.1", 0), ProxyFixture) as server:
            server.daemon_threads = True
            server.mode, server.reply, server.origin = mode, reply, origin
            server.tls = self.server_context
            server.attempts, server.connect_requests, server.origin_requests = [], [], []
            server.connect_seen = threading.Event()
            worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
            worker.start()
            try:
                yield server
            finally:
                server.shutdown()
                worker.join()

    def probe(self, server, ingress="http_connect", *, group=None, context=None, expected=4, limit=8, seconds=2, port=443):
        target = Target("sample", f"https://{HOST}:{port}/evidence?v=1", expected, limit, seconds)
        return transfer(server.server_address[1], target, group or ProcessGroup(),
                        context=context or self.client_context, ingress=ingress)

    def test_http_only_uses_authority_form_then_verified_origin_tls(self):
        reply = (b"HTTP/1.1 103 Early Hints\r\nLink: </ignored>\r\n\r\nHTTP/1.1 2",
                 b"04 No Content\r\nContent-Length: 999\r\nTransfer-Encoding: chunked\r\n\r",
                 b"\n")
        with self.proxy(reply=reply) as server:
            sample = self.probe(server, port=8443)
        self.assertEqual(server.attempts, ["http_connect"])
        self.assertEqual(server.connect_requests, [[b"CONNECT fixture.invalid:8443 HTTP/1.1\r\n",
                                                     b"Host: fixture.invalid:8443\r\n"]])
        self.assertEqual(server.origin_requests, [b"GET /evidence?v=1 HTTP/1.1\r\n"])
        self.assertEqual((sample["entry_method"], sample["method"], sample["status"], sample["http"], sample["actual_bytes"]),
                         ("http_connect", "HTTPS / HTTP CONNECT / stdlib", "ok", 200, 4))
        self.assertEqual([stage["key"] for stage in sample["stages"]],
                         ["local_tcp", "http_connect", "tls", "request", "first_byte", "headers", "payload", "finish"])
        self.assertEqual((sample["stages"][1]["status"], sample["stages"][1]["code"]), ("ok", 204))

    def test_socks_only_and_mixed_keep_the_selected_method_and_stage_layout(self):
        for mode, ingress in (("socks5", "socks5"), ("mixed", "socks5"), ("mixed", "http_connect")):
            with self.subTest(mode=mode, ingress=ingress), self.proxy(mode) as server:
                sample = self.probe(server, ingress)
                self.assertEqual(server.attempts, [ingress])
                self.assertEqual((sample["entry_method"], sample["status"], sample["actual_bytes"]), (ingress, "ok", 4))
                if ingress == "socks5":
                    self.assertEqual(sample["method"], "HTTPS / SOCKS5h / stdlib")
                    self.assertEqual([stage["key"] for stage in sample["stages"]], list(STAGE_LABELS))

    def test_incompatible_listener_has_one_loopback_attempt_and_no_fallback(self):
        for mode, ingress in (("socks5", "http_connect"), ("http_connect", "socks5")):
            with self.subTest(mode=mode), self.proxy(mode) as server, \
                    patch("https_probe.socket.create_connection", wraps=socket.create_connection) as dial:
                sample = self.probe(server, ingress)
                self.assertNotEqual(sample["status"], "ok")
                self.assertEqual(sample["entry_method"], ingress)
                self.assertEqual(server.attempts, [ingress])
                self.assertEqual(server.origin_requests, [])
                self.assertEqual([call.args[0] for call in dial.call_args_list], [server.server_address])

    def test_proxy_denial_reports_only_proxy_code_and_never_attempts_tls(self):
        for reply, code, error in ((b"HTTP/1.1 403 Forbidden\r\n\r\n", 403, "http_connect_rejected"),
                                   (b"HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Basic\r\n\r\n",
                                    407, "http_connect_authentication_required")):
            with self.subTest(code=code), self.proxy(reply=(reply,), origin=None) as server:
                sample = self.probe(server)
                self.assertEqual((sample["status"], sample["failure_stage"], sample["error"]),
                                 ("http_connect_failed", "http_connect", error))
                self.assertEqual((sample["stages"][1]["code"], sample["stages"][2]["status"]), (code, "not_measured"))
                self.assertIsNone(sample["http"])
                self.assertEqual(server.attempts, ["http_connect"])

    def test_invalid_and_truncated_responses_do_not_start_tls(self):
        cases = ((b"HTTP/2.0 200 OK\r\n\r\n", "http_connect_invalid_response"),
                 (b"HTTP/1.1 2000 OK\r\n\r\n", "http_connect_invalid_response"),
                 (b"HTTP/1.1 200 OK\r\nInvalid Header: yes\r\n\r\n", "http_connect_invalid_response"),
                 (b"HTTP/1.1 200 OK\r\nX-First: a\r\n folded\r\n\r\n", "http_connect_invalid_response"),
                 (b"HTTP/1.1 200 OK\r\n", "http_connect_reply_eof"))
        for response, error in cases:
            with self.subTest(response=response), self.proxy(reply=(response,), origin=None) as server:
                sample = self.probe(server)
                self.assertEqual((sample["status"], sample["failure_stage"], sample["error"]),
                                 ("http_connect_failed", "http_connect", error))
                self.assertEqual(sample["stages"][2]["status"], "not_measured")

    def test_header_cap_counts_informational_and_final_response_together(self):
        interim = b"HTTP/1.1 100 Continue\r\nX-Padding: " + b"x" * 9000 + b"\r\n\r\n"
        final = b"HTTP/1.1 200 OK\r\nX-Padding: " + b"x" * 9000 + b"\r\n\r\n"
        with self.proxy(reply=(interim + final,), origin=None) as server:
            sample = self.probe(server)
        self.assertEqual((sample["status"], sample["failure_stage"], sample["error"], sample["actual_bytes"]),
                         ("http_connect_failed", "http_connect", "http_connect_headers_too_large", 0))

    def test_connect_wait_obeys_shared_cutoff_and_cancel(self):
        with self.proxy(reply=None) as server:
            sample = self.probe(server, group=ProcessGroup(time.monotonic() + 0.5), seconds=5)
        self.assertEqual((sample["status"], sample["failure_stage"], sample["actual_bytes"]),
                         ("timeout", "http_connect", 0))
        self.assertLess(sample["wall_s"], 2)
        with self.proxy(reply=None) as server:
            group = ProcessGroup()
            job = background(self.probe, server, group=group, seconds=5)
            try:
                self.assertTrue(server.connect_seen.wait(2))
            finally:
                group.stop()
            sample = job.result(timeout=2)
        self.assertEqual((sample["status"], sample["failure_stage"], sample["actual_bytes"]),
                         ("cancelled", "http_connect", 0))

    def test_successful_tunnel_still_verifies_tls_and_applies_origin_payload_limit(self):
        with self.proxy() as server:
            sample = self.probe(server, context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
        self.assertEqual((sample["status"], sample["failure_stage"], sample["actual_bytes"]), ("tls_verify_failed", "tls", 0))
        for payload, limit, status, used in ((b"12", 8, "partial", 2), (b"1234", 2, "budget_limit", 2)):
            with self.subTest(status=status), self.proxy(origin=b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\n" + payload) as server:
                sample = self.probe(server, limit=limit)
                self.assertEqual((sample["status"], sample["failure_stage"], sample["actual_bytes"]),
                                 (status, "payload", used))
                self.assertEqual(server.attempts, ["http_connect"])

    def test_plaintext_after_connect_headers_reaches_tls_and_is_rejected(self):
        # The bytes after the CONNECT header are already tunnel data, even in the same TCP read.
        plaintext = b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\n1234"
        with self.proxy(reply=(ACCEPT + plaintext,)) as server:
            sample = self.probe(server)
        self.assertEqual((sample["status"], sample["failure_stage"], sample["actual_bytes"]), ("failed", "tls", 0))
        self.assertEqual(sample["stages"][1]["code"], 200)
        self.assertIsNone(sample["http"])
