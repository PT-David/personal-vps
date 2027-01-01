"""Synthetic desktop checks for #8. No access to user profiles or remote endpoints."""

import time
import unittest
from unittest.mock import patch

import publish
import test_modes
import test_workbench as fixtures
from common import Refused


@unittest.skipUnless(test_modes.CORE, "verified core required")
class Home(unittest.TestCase):
    setUp = fixtures.Workbench.setUp
    add_nodes = fixtures.Workbench.add_nodes
    fresh = fixtures.Workbench.fresh
    pair = fixtures.Workbench.pair
    bind = fixtures.Workbench.bind
    edit = fixtures.Workbench.edit
    open_gui = fixtures.Workbench.open_gui
    activate = fixtures.Workbench.activate
    listener = fixtures.Workbench.listener

    def test_save_is_stable_and_unbind_targets_the_home_row(self):
        self.pair()
        publish.unbind(self.folder, [self.bv], True)
        root, app, idle = self.open_gui()
        for mid in [self.av, self.bv]:
            app.paint_home(mid)
            idle()
            self.assertEqual(app.primary["text"], "保存并更新")
            self.assertTrue(app.quick_bind.winfo_viewable())
            self.assertEqual(app.quick_release.instate(["disabled"]), mid == self.bv)
        self.assertIn("未绑定", app.instructions.get())
        self.assertIn("没有", app.instructions.get())
        app.pick.set(app.p["modes"][self.ah]["name"])
        app.paint_home(self.av)
        idle()
        original = fixtures.snapshot(self.root)
        app.quick_release.invoke()
        idle()
        root.grab_current().destroy()
        self.assertIn(self.av, publish.managed(self.folder))
        app.quick_release.invoke()
        root.grab_current().accept.invoke()
        idle()
        self.assertEqual(set(publish.managed(self.folder)), {self.ah})
        self.assertEqual(fixtures.snapshot(self.root), original)

    def test_unbound_old_copy_is_never_offered_for_overwrite(self):
        d = self.pair()
        publish.unbind(self.folder, [self.bv], True)
        original = fixtures.snapshot(self.root)
        self.edit(d, self.b, "new.example.org", "LC")
        d.publish(d.plan(), [], True)
        root, app, idle = self.open_gui()
        app.paint_home(self.bv)
        idle()
        self.assertEqual(app.scanned[self.bv]["status"], "unverified")
        self.assertIn("别名", app.instructions.get())
        self.assertFalse(app.quick_path.instate(["disabled"]))
        self.assertRaises(Refused, app.enroll)
        self.assertEqual(fixtures.snapshot(self.root), original)

    def test_selected_home_set_controls_scope_and_diagnostics(self):
        test_modes.ordinary_process(self)
        d = self.pair()
        self.activate(self.bv)
        self.edit(d, self.a, "one.example.org", "LC")
        self.edit(d, self.b, "two.example.org", "HOME")
        root, app, idle = self.open_gui()
        with patch("verify_windows.listener", return_value=self.listener()):
            app.paint_home(self.av)
            idle()
            app.check.invoke()
            idle()
            self.assertIn("社交", app.active_summary)
            self.assertIn("same alias", app.current_node.get())
            self.assertNotIn("社交", app.current_node.get())
            self.assertEqual(app.current_mode.get(), d.saved["modes"][self.bv]["name"])
            self.assertTrue(app.mode_field.winfo_viewable())
            self.assertIn("另一", app.tracked)
            self.assertIn("日常", app.progress.get())
            self.assertIn("社交", app.progress.get())
            self.assertEqual(app.draft.sid, self.b)
            app.primary.invoke()
            idle()
            scope = root.grab_current()
            self.assertEqual(scope.winfo_name(), "scope")
            scope.accept.invoke()
            idle()
            review = root.grab_current()
            self.assertEqual(review.included, {self.av, self.ah})
            review.destroy()
            self.assertEqual(app.draft.pending(), ({self.a, self.b}, False))

    def test_native_menu_spans_two_real_watch_intervals(self):
        self.pair()
        root, app, idle = self.open_gui()
        before = fixtures.snapshot(self.folder), fixtures.snapshot(self.root)
        c = app.book.sets
        app.tabs.select(2)
        idle()
        calls = []
        watch = app.watch

        def counted():
            calls.append(time.monotonic())
            watch()

        app.watch = counted
        root.after(3200, app.watch)
        root.tk.call("ttk::combobox::Post", c._w)
        with patch("verification_ui.expire") as expire:
            deadline = time.monotonic() + 15
            while len(calls) < 2 and time.monotonic() < deadline:
                root.update()
                time.sleep(0.02)
            self.assertEqual(len(calls), 2)
            self.assertTrue(app._grab_path().endswith(".popdown"))
            expire.assert_not_called()
            app.failed(Refused("菜单内错误"))
            self.assertIn("菜单内错误", app.status.get())
            app.error = ""
            root.tk.call("ttk::combobox::Unpost", c._w)
            app.tabs.select(0)
            idle()
            with patch.object(publish, "scan", wraps=publish.scan) as scan:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and (not scan.called or app.watching):
                    root.update()
                    time.sleep(0.02)
                self.assertEqual(len(calls), 3)
                self.assertTrue(scan.called)
                self.assertTrue(expire.called)
        self.assertEqual((fixtures.snapshot(self.folder), fixtures.snapshot(self.root)), before)
        app.failed(Refused("正常错误"))
        root.update()
        self.assertEqual(root.grab_current().winfo_name(), "error")
        root.grab_current().destroy()
        app.error = ""
        self.edit(app.draft, self.b, "retry.example.org", "block")
        self.assertTrue(app.draft.dirty)
        # A real pending timer is cancelled by app.close during cleanup.
