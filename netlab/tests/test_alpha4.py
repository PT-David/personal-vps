from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class InProcessTests(unittest.TestCase):
    def test_native_does_not_start_a_child_and_retains_phase_times(self):
        from probes import ProcessGroup
        from windows_metrics import query_windows

        def sample(kind, port, mark):
            mark("dll_begin")
            mark("dll_end")
            at = mark("api_begin")
            end = mark("api_end")
            mark("decode_end")
            return {"status": "ok", "rows": [{"id": "a", "rx": 10}], "started_ns": at, "ended_ns": end}

        with patch("windows_metrics.sys.platform", "win32"), \
                patch("windows_native.read_native", create=True, side_effect=sample), \
                patch("probes.subprocess.Popen", side_effect=AssertionError("native must not spawn")):
            result = query_windows("counters", 10808, ProcessGroup())
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["execution"], "in_process")
        self.assertEqual(result["stage"], "decode_end")
        self.assertGreaterEqual(result["timings"]["api_s"], 0)

    def test_expired_call_never_restarts_a_native_method(self):
        import time
        from probes import ProcessGroup
        from windows_metrics import query_windows

        with patch("windows_metrics.sys.platform", "win32"), patch("windows_native.read_native", create=True) as native:
            result = query_windows("counters", 10808, ProcessGroup(), deadline=time.monotonic() - 1)
        self.assertEqual(result["status"], "timeout")
        self.assertEqual(result["attempts"], 0)
        native.assert_not_called()
