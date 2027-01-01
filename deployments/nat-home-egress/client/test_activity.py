"""Synthetic three bound + one unbound. No network requests or client switches by the tool."""

import unittest
from unittest.mock import patch

import sources
import test_modes
import test_publication as fx
import test_workbench
import verification_ui
import verify_windows
from common import atomic


@unittest.skipUnless(test_modes.CORE, "verified core required")
class Activity(unittest.TestCase):
    setUp = fx.Publication.setUp
    add_nodes = fx.Publication.add_nodes
    bind = fx.Publication.bind
    open_gui = fx.Publication.open_gui
    listener = test_workbench.Workbench.listener
    activate = test_workbench.Workbench.activate

    def test_selection_runtime_and_home_are_distinct(self):
        test_modes.ordinary_process(self)
        self.activate(self.av)
        root, app, idle = self.open_gui()
        row = lambda k: app.modes.item(k, "values")[6]
        self.assertIn("未核对", app.message.get())
        self.assertIn("检查 v2rayN 当前节点", app.check["text"])
        with (
            patch("verify_windows.listener", return_value=self.listener()),
            patch("verify_windows.query", side_effect=AssertionError("must not request")) as query,
        ):
            original = test_workbench.snapshot(self.root)
            app.check.invoke()
            idle()
            self.assertIn("v2rayN 当前选中", app.message.get())
            self.assertIn("same alias", app.message.get())
            self.assertRegex(app.message.get(), r"最后核对.*\d\d:\d\d")
            self.assertEqual(row(self.av), "正在使用，配置一致")
            for key in [self.hy, self.hop, self.bv]:
                self.assertEqual(row(key), "未选用")
                app.paint_home(key)
                idle()
                self.assertEqual(row(self.av), "正在使用，配置一致")
            self.assertEqual(original, test_workbench.snapshot(self.root))
            self.app["IndexId"] = self.old_id
            atomic(self.root / "guiConfigs/guiNConfig.json", self.app)
            app.check.invoke()
            idle()
            self.assertEqual(row(self.bv), "已选中，待重载")
            self.assertEqual(row(self.av), "未选用")
            self.assertIn("重载", app.instructions.get())
            self.assertIn("重载", app.tracked)
            self.assertNotIn("same alias", str(verification_ui.redacted(app)))
            sources.live_path(self.root).write_bytes(self.copies[self.bv].read_bytes())
            app.diagnose()
            idle()
            self.assertEqual(row(self.bv), "正在使用，配置一致")
            self.assertIn("未绑定", app.modes.item(self.bv, "values")[5])
            self.assertFalse(query.called)

    def test_diagnostics_show_verdict_first_and_keep_every_combination_in_details(self):
        test_modes.ordinary_process(self)
        from tkinter.scrolledtext import ScrolledText

        self.activate(self.av)
        root, app, idle = self.open_gui()
        app.paint_home(self.av)
        before = test_workbench.snapshot(self.root)
        with (
            patch("verify_windows.listener", return_value=self.listener()),
            patch("verify_windows.query", side_effect=AssertionError("offline only")),
        ):
            app.check.invoke()
            idle()
            self.assertEqual(app.log.get("1.0", "1.end"), "正在使用，配置一致")
            self.assertIn("lead", app.log.tag_names("1.0"))
            self.assertNotIn("绑定状态", app.log.get("1.0", "end"))
            app.show_checks()
            idle()
            win = root.grab_current()
            self.assertEqual(win.winfo_name(), "diagnostic_details")

            def contents(parent):
                for child in parent.winfo_children():
                    if isinstance(child, ScrolledText):
                        yield child
                    else:
                        yield from contents(child)

            (details,) = contents(win.body)
            self.assertEqual(str(details.cget("state")), "disabled")
            self.assertEqual(len(details.tag_ranges("heading")), 2 * len(app.p["modes"]))
            report = details.get("1.0", "end")
            for m in app.p["modes"].values():
                self.assertIn(m["name"], report)
            self.assertIn("加载核对", report)
            self.assertIn("绑定状态", report)
            self.assertIn("出口验证", report)
            win.destroy()
            idle()
        self.assertEqual(before, test_workbench.snapshot(self.root))

    def test_unverified_listener_ordinary_and_lost_file(self):
        self.activate(self.av)
        root, app, idle = self.open_gui()
        row = lambda k: app.modes.item(k, "values")[6]
        app.paint_home(self.av)
        with patch("verify_windows.listener", side_effect=PermissionError):
            app.check.invoke()
            idle()
            self.assertIn("进程", row(self.av))
            self.assertNotIn("正在使用", app.message.get())
        with patch("verify_windows.listener", side_effect=verify_windows.Gate("reload", "时间不一致")):
            app.check.invoke()
            idle()
            self.assertEqual(row(self.av), "已选中，待重载")
        self.app["IndexId"] = "1"
        atomic(self.root / "guiConfigs/guiNConfig.json", self.app)
        self.copies[self.hy].unlink()
        with patch("verify_windows.listener", return_value=self.listener()):
            app.check.invoke()
            idle()
            self.assertIn("普通节点", app.message.get())
            self.assertEqual(row(self.av), "未选用")
            self.assertIn("异常", row(self.hy))
