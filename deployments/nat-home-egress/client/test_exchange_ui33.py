"""Real Tk events, including close during background validation and cancel before delivery."""

import gc
import time
import tkinter as tk
import unittest
from threading import Event
from unittest.mock import patch

import gui
import test_modes
from test_exchange33 import A, B, Fixture, key, snapshot


@unittest.skipUnless(test_modes.CORE, "pinned core required")
class Window(unittest.TestCase):
    def setUp(self):
        self.x = x = Fixture()
        self.addCleanup(x.case.doCleanups)
        self.root = root = tk.Tk()
        self.app = gui.App(root, x.folder, auto=False)
        self.addCleanup(self.close)
        self.wait(lambda: not self.app.busy)
        self.app.paint_home(A)
        self.app.mode_details()
        self.root.update()
        self.details = root.grab_current()

    def close(self):
        self.app.close()
        self.app = self.root = self.details = None
        gc.collect()

    def wait(self, ready):
        until = time.monotonic() + 15
        while time.monotonic() < until:
            self.root.update()
            if ready():
                return
            time.sleep(0.01)
        self.fail("stalled " + self.app.error)

    def opened(self):
        self.details.actions.children["ppm_export"].invoke()
        self.wait(lambda: not self.app.busy)
        win = self.root.grab_current()
        self.assertEqual(win.winfo_name(), "ppm", self.app.error)
        self.wait(lambda: win.done)
        return win

    def test_default_selection_reuse_and_missing_mapping_no_write_before_confirm(self):
        x = self.x
        x.send("initial.json")
        before = snapshot(x.root)
        win = self.opened()
        self.assertTrue(win.accept.instate(["disabled"]))
        self.assertEqual(win.preview.selected, (A,))
        win.pick(x.listing)
        self.wait(lambda: win.done and not self.app.busy)
        self.assertEqual(win.preview.missing, ())
        win.modes.selection_set(B)
        win.toggle()
        self.wait(lambda: win.done)
        self.assertEqual(win.preview.selected, (A, B))
        self.assertEqual(win.preview.lines[x.home].selected, key(4))
        win.accept.invoke()
        self.root.update()
        confirm = self.root.grab_current()
        self.assertEqual(confirm.winfo_name(), "ppm_preview")
        with patch("tkinter.filedialog.asksaveasfilename", return_value=""):
            confirm.accept.invoke()
            self.root.update()
        self.assertEqual(snapshot(x.root), before)
        self.assertFalse(self.app.busy)
        self.root.grab_current().destroy()

    def test_cancel_background_job_and_reopen_do_not_show_previous_answers(self):
        import exchange

        gate = Event()
        started = Event()
        run = exchange.Session.preview

        def slow(*args, **kwargs):
            started.set()
            gate.wait(3)
            return run(*args, **kwargs)

        with patch.object(exchange.Session, "preview", slow):
            self.details.actions.children["ppm_export"].invoke()
            self.wait(started.is_set)
            win = self.root.grab_current()
            self.assertTrue(win.accept.instate(["disabled"]))
            win.destroy()
            gate.set()
        self.app.mode_details()
        self.details = self.root.grab_current()
        fresh = self.opened()
        self.assertIsNot(fresh, win)
        self.assertFalse(fresh.preview.blob)
        self.assertFalse(self.app.error)

    def test_replaced_catalog_and_disabled_actions(self):
        x = self.x
        x.send("initial.json")
        win = self.opened()
        win.pick(x.listing)
        self.wait(lambda: win.done and not self.app.busy)
        self.assertTrue(win.preview.blob)
        win.pick(x.case.root / "guiConfigs/guiNConfig.json")
        self.wait(lambda: not self.app.busy)
        self.assertEqual(self.root.grab_current().winfo_name(), "error")
        self.root.grab_current().destroy()
        self.wait(lambda: win.done)
        self.assertFalse(win.preview.blob)
        self.assertTrue(win.accept.instate(["disabled"]))
        win.modes.selection_set(A)
        win.toggle()
        self.wait(lambda: win.done)
        self.assertFalse(win.preview)
        self.assertTrue(win.accept.instate(["disabled"]))
        win.destroy()
