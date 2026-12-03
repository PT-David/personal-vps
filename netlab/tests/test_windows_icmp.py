from pathlib import Path
import struct
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class EchoTests(unittest.TestCase):
    def test_error_reply_and_timeout_are_not_echo_success(self):
        from windows_icmp import classify_reply

        self.assertEqual(classify_reply(0, b"", 11010)["status"], "no_reply")
        self.assertEqual(classify_reply(1, struct.pack("<III", 0, 11003, 0), 0)["status"], "failed")
        self.assertEqual(classify_reply(0, b"", 5)["status"], "failed")

    @unittest.skipUnless(sys.platform == "win32", "native Windows ICMP experiment")
    def test_localhost_echo_and_ipv6_not_applicable(self):
        from windows_icmp import echo_ipv4

        first = time.monotonic()
        result = echo_ipv4("127.0.0.1", 800)
        elapsed = time.monotonic() - first
        self.assertEqual((result["status"], result["icmp_code"]), ("ok", 0), result)
        self.assertGreaterEqual(result["rtt_ms"], 0)
        self.assertLess(elapsed, 2.0)
        self.assertEqual(echo_ipv4("::1")["status"], "not_applicable")
        from probes import ProcessGroup, icmp_probe
        with patch("probes.subprocess.Popen", side_effect=AssertionError("native gateway echo cannot spawn")):
            result = icmp_probe("gateway_icmp", "127.0.0.1", ProcessGroup())
        self.assertEqual((result["status"], result["method"]), ("ok", "ICMP / IcmpSendEcho"))
        print(f"Native loopback ICMP: {elapsed:.4f}s (RTT {result['rtt_ms']}ms)")
