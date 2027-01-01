"""Single-core sampling. No public requests and no client or network changes."""

from contextlib import contextmanager
from ipaddress import IPv4Address
import threading
import unittest
from unittest.mock import patch

import editor
import publish
import removal
import single_core
import test_modes
import test_save30
import verify_windows as verify
from common import Refused, file_json


@contextmanager
def observed(idle=True, listeners=()):
    with patch.object(single_core, "stopped", return_value=idle) as stopped, patch.object(
        verify, "rows", return_value=list(listeners)
    ) as rows:
        yield stopped, rows


@unittest.skipUnless(test_modes.CORE, "requires pinned core")
class Guard(unittest.TestCase):
    def fixture(self, state):
        x, child = test_save30.setup("three" if state == "ordinary" else "bound", "baseline")
        self.addCleanup(x.doCleanups)
        if state == "removed":
            publish.unbind(x.folder, [child], True)
            removal.apply(x.d, removal.preview(x.d, child), confirm=True)
            x.d = editor.Draft(x.folder)
            self.assertNotIn(child, x.d.saved["modes"])
            self.assertFalse(any(m.get("tun_of") for m in x.d.saved["modes"].values()))
        test_save30.edit(x.d)
        x.d.publish(x.d.plan(), [x.hy], True)
        x.activate(x.hy)
        x.d = editor.Draft(x.folder)
        return x

    def test_never_start_before_positive_idle_evidence_in_all_three_states(self):
        for state in ("ordinary", "paired", "removed"):
            x = self.fixture(state)
            for fault in ("running", "denied", "unknown", "port", "second"):
                with self.subTest(state=state, fault=fault), observed() as (stopped, rows), patch.object(
                    verify, "reference", side_effect=AssertionError("tried to start another core")
                ) as start:
                    if fault == "running":
                        stopped.return_value = False
                    elif fault == "denied":
                        stopped.side_effect = PermissionError()
                    elif fault == "unknown":
                        rows.side_effect = OSError()
                    else:
                        rows.return_value = [("::", x.port + int(fault == "second"), 888)]
                    with self.assertRaisesRegex(Refused, "单核心"):
                        verify.establish(x.folder, x.hy)
                    start.assert_not_called()
            with self.subTest(state=state, allowed=True), observed(), patch.object(
                verify, "reference", side_effect=[IPv4Address("192.0.2.1"), IPv4Address("192.0.2.2")]
            ) as start:
                self.assertEqual(len(verify.establish(x.folder, x.hy).values), 2)
                self.assertEqual(start.call_count, 2)

    def test_cannot_call_reference_directly_with_an_active_client(self):
        x = self.fixture("ordinary")
        with observed(False), patch("subprocess.Popen", side_effect=AssertionError("unexpected Xray")):
            with self.assertRaisesRegex(Refused, "单核心"):
                verify.reference(x.d.saved["location"], file_json(x.copies[x.hy]), "LC")

    def test_restart_or_cancel_prevents_further_requests_and_success(self):
        x = self.fixture("ordinary")
        for event in ("cancel", "restart", "ownership", "before"):
            with self.subTest(event=event), observed() as (stopped, rows):
                cancel = threading.Event()
                if event == "before":
                    cancel.set()

                def attempt(*args, **kwargs):
                    if event == "cancel":
                        cancel.set()
                    elif event == "ownership":
                        rows.side_effect = PermissionError()
                    else:
                        stopped.return_value = False
                    return IPv4Address("192.0.2.2")

                with patch.object(verify, "reference", side_effect=attempt) as start:
                    self.assertRaises(Refused, verify.establish, x.folder, x.hy, cancel=cancel)
                    self.assertEqual(start.call_count, int(event != "before"))

    def test_ephemeral_port_reuse_never_collides_with_main_or_secondary(self):
        from unittest.mock import MagicMock

        with patch("socket.socket") as open_socket:
            pool = [MagicMock() for _ in range(3)]
            for sock, port in zip(pool, [51001, 51000, 51002], strict=True):
                sock.__enter__.return_value = sock
                sock.getsockname.return_value = ("127.0.0.1", port)
            open_socket.side_effect = pool
            self.assertEqual(verify._loopback_port({51000, 51001}), 51002)
            for sock in pool:
                sock.bind.assert_called_once_with(("127.0.0.1", 0))
                sock.__exit__.assert_called_once()

    def test_local_launch_denial_is_not_a_skippable_echo_site_failure(self):
        x = self.fixture("ordinary")
        loc = x.d.saved["location"]
        with observed(), patch("subprocess.Popen", side_effect=PermissionError()):
            with self.assertRaisesRegex(Refused, "单核心"):
                verify.reference(loc, file_json(x.copies[x.hy]), "LC")
        from sampling import Interrupted
        with observed(), patch.object(verify, "_sample", side_effect=[
            IPv4Address("192.0.2.1"), PermissionError()
        ]):
            with self.assertRaisesRegex((verify.Gate, Interrupted), "单核心"):
                verify.establish(x.folder, x.hy)

    def test_short_lived_actual_core_reaped_and_discarded_on_cancel_or_restart(self):
        # Use a real local Xray and a synthetic fixed HY2 outbound. Never issue an exit request.
        import os
        import socket
        import subprocess
        import sampling

        original, real_rows = subprocess.Popen, verify.rows
        x = self.fixture("ordinary")
        loc, cfg = x.d.saved["location"], file_json(x.copies[x.hy])
        for event in ("success", "cancel", "restarted", "monitor_denied", "late_denied", "station_failed"):
            with self.subTest(event=event), observed() as (stopped, rows):
                cancel, created = threading.Event(), []
                port = verify._loopback_port(single_core.sampling_guard(loc))

                def launch(*args, **kwargs):
                    created.append(original(*args, **kwargs))
                    return created[-1]

                def table():
                    if os.name == "nt":
                        return [row for row in real_rows() if row[1] == port]
                    with socket.socket() as probe:
                        try:
                            probe.bind(("127.0.0.1", port))
                        except OSError:
                            return [("127.0.0.1", port, created[0].pid)]
                    return []

                def owner(*args):
                    return "127.0.0.1", created[0].pid, 777

                def request(host, actual, *args):
                    self.assertEqual((host, actual), ("127.0.0.1", port))
                    self.assertIsNone(created[0].poll())
                    with self.assertRaisesRegex(Refused, "独占权"):
                        verify.reference(loc, cfg, "LC")
                    if event == "station_failed":
                        raise Refused("synthetic station failure")
                    if event == "late_denied":
                        stopped.side_effect = PermissionError()
                    if event in ("cancel", "restarted", "monitor_denied"):
                        if event == "cancel":
                            cancel.set()
                        elif event == "restarted":
                            stopped.return_value = False
                        else:
                            rows.side_effect = PermissionError()
                        # Require cleanup *during* the outstanding request.
                        created[0].wait(timeout=4)
                    return IPv4Address("192.0.2.42")

                rows.side_effect = table
                with (
                    patch.object(verify, "_loopback_port", return_value=port),
                    patch.object(verify, "listener", side_effect=owner),
                    patch.object(verify, "owner", side_effect=owner),
                    patch.object(subprocess, "Popen", side_effect=launch),
                    patch.object(verify, "query", side_effect=request) as ask,
                ):
                    if event == "success":
                        self.assertEqual(verify.reference(loc, cfg, "LC"), IPv4Address("192.0.2.42"))
                    else:
                        refusal = Refused if event == "station_failed" else sampling.Interrupted
                        with self.assertRaises(refusal):
                            verify.reference(loc, cfg, "LC", cancel=cancel)
                    ask.assert_called_once()
                self.assertEqual(len(created), 1)
                self.assertIsNotNone(created[0].returncode)
                self.assertFalse(table())
                self.assertNotIn("sample-guard", {t.name for t in threading.enumerate()})

    def test_cancel_button_and_late_completion_never_publish_a_reference(self):
        import test_validation

        case = test_validation.Validation()
        case.setUp()
        self.addCleanup(case.doCleanups)
        root, app, idle, panel = case.open_gui()
        cancel = panel.actions.children["cancel"]
        started, release = threading.Event(), threading.Event()

        def pending(*args, **kwargs):
            started.set()
            release.wait(5)
            return IPv4Address("192.0.2.45")

        with patch.object(verify, "reference", side_effect=pending) as attempt:
            panel.start_btn.invoke()
            self.assertEqual(cancel.cget("text"), "取消取样")
            self.assertTrue(started.wait(5))
            cancel.invoke()
            release.set()
            idle()
            self.assertEqual(attempt.call_count, 1)
        self.assertIsNone(app.reference)
        self.assertIn("已取消", panel.detail.get())
        self.assertEqual(cancel.cget("text"), "关闭")
        self.assertTrue(panel.accept.instate(["disabled"]))
        self.assertFalse(any(v.get() for v in panel.ips["sample"].values()))
        self.assertEqual({v.get() for v in panel.values["sample"].values()}, {"已取消"})
        self.assertFalse(panel.start_btn.instate(["disabled"]))
        with observed(False), patch.object(verify, "reference", side_effect=AssertionError("running")) as sample:
            panel.start_btn.invoke()
            idle()
            sample.assert_not_called()
            self.assertIn("单核心", panel.detail.get())
            self.assertFalse(panel.start_btn.instate(["disabled"]))
            self.assertTrue(panel.accept.instate(["disabled"]))
        with observed(), patch.object(verify, "reference", side_effect=[
            IPv4Address("192.0.2.1"), IPv4Address("192.0.2.2")
        ]):
            panel.start_btn.invoke()
            idle()
            self.assertIsNotNone(app.reference)
