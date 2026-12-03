import sys
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def counter(sample_ns, rows, *, method="GetIfTable2"):
    return {"status": "ok", "method": method, "started_ns": sample_ns, "ended_ns": sample_ns, "rows": rows}


def adapter(key="a", rx=25, tx=35):
    return {"id": key, "name": key, "scope": "physical", "rx": rx, "tx": tx}


class WindowTests(unittest.TestCase):
    def test_only_a_covered_window_calculates_rates_and_keeps_changes_separate(self):
        from windows_metrics import compare_counters

        earlier = counter(1_000_000_000, [adapter(), adapter("reset"), adapter("gone")])
        later = counter(3_000_000_000, [adapter(rx=2_000_025, tx=1_000_035), adapter("reset", 1), adapter("new")])
        result = compare_counters(earlier, later, (1_500_000_000, 2_500_000_000))
        self.assertEqual(result["status"], "partial")
        by_id = {row["id"]: row for row in result["rows"]}
        self.assertEqual((by_id["a"]["rx_mbps"], by_id["a"]["tx_mbps"]), (8.0, 4.0))
        self.assertEqual(by_id["reset"]["reason"], "counter_reset")
        self.assertEqual(by_id["gone"]["reason"], "interface_gone")
        self.assertEqual(by_id["new"]["reason"], "interface_new")
        self.assertIsNone(by_id["reset"]["rx"])
        self.assertIsNone(by_id["new"]["tx_mbps"])

    def test_late_start_or_mixed_source_never_produces_a_rate(self):
        from windows_metrics import compare_counters

        begin = counter(20, [adapter()])
        end = counter(50, [adapter(rx=100)])
        for first, last, expected in (
            (begin, end, "window_uncovered"),
            (counter(0, [adapter()], method="alternative"), end, "source_changed"),
            ({"status": "timeout", "rows": []}, end, "start_unavailable"),
        ):
            with self.subTest(reason=expected):
                result = compare_counters(first, last, (10, 40))
                self.assertEqual(result["reason"], expected)
                self.assertFalse(any(row["rx_mbps"] is not None for row in result["rows"]))


@unittest.skipUnless(sys.platform == "win32", "real Windows IP Helper API")
class WindowsNativeTests(unittest.TestCase):
    def test_real_ip_helper_counts_gateways_and_ipv4_socket_owner(self):
        import os
        import socket
        from windows_metrics import query_windows
        from probes import ProcessGroup

        with socket.create_server(("127.0.0.1", 0)) as listener, \
                patch("probes.subprocess.Popen", side_effect=OSError("simulated child startup failure")):
            port = listener.getsockname()[1]
            counts = query_windows("counters", port, ProcessGroup(), seconds=3)
            gateways = query_windows("gateways", port, ProcessGroup(), seconds=3)
            owners = query_windows("owners", port, ProcessGroup(), seconds=3)
        self.assertEqual(counts["status"], "ok", counts)
        self.assertGreaterEqual(counts["ended_ns"], counts["started_ns"])
        self.assertTrue(any(isinstance(row["rx"], int) and isinstance(row["tx"], int) for row in counts["rows"]))
        self.assertEqual(gateways["status"], "ok", gateways)
        self.assertEqual(owners["status"], "ok", owners)
        self.assertIn(os.getpid(), owners["rows"])


class CancellationTests(unittest.TestCase):
    def test_process_group_cancels_and_reaps_a_running_child(self):
        import time
        from probes import ProcessGroup, background

        group = ProcessGroup(time.monotonic() + 4)
        child = background(group.run, [sys.executable, "-c", "import time; time.sleep(6.71)"], 3)
        until = time.monotonic() + 1
        while not group.children and time.monotonic() < until:
            time.sleep(0.01)
        try:
            self.assertTrue(group.children)
        finally:
            group.stop()
        self.assertEqual(child.result(timeout=1)[2], "cancelled")
        self.assertFalse(group.children)
