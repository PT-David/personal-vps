"""Small-window regression with simulated Tk scaling, not native Windows DPI."""

import unittest
from copy import deepcopy
from unittest.mock import patch

import gui
import policy
import test_modes
import test_workbench as fixtures


def controls(parent):
    for child in parent.winfo_children():
        yield child
        yield from controls(child)


@unittest.skipUnless(test_modes.CORE, "verified core required")
class Layout(unittest.TestCase):
    setUp = fixtures.Workbench.setUp
    add_nodes = fixtures.Workbench.add_nodes
    fresh = fixtures.Workbench.fresh
    pair = fixtures.Workbench.pair
    bind = fixtures.Workbench.bind
    open_gui = fixtures.Workbench.open_gui

    def check_widgets(self, frame, names, hints=()):
        found = set()
        seen_hints = set()
        for item in controls(frame):
            name = item.winfo_name()
            if name not in names and not (item.winfo_class() == "TLabel" and item["text"] in hints):
                continue
            found.add(name)
            if item.winfo_class() == "TLabel":
                seen_hints.add(item["text"])
            with self.subTest(widget=name):
                self.assertTrue(item.winfo_viewable())
                self.assertGreaterEqual(item.winfo_width(), item.winfo_reqwidth())
                self.assertGreaterEqual(item.winfo_height(), item.winfo_reqheight())
                parent = item.master
                while parent is not None:
                    x = item.winfo_rootx() - parent.winfo_rootx()
                    y = item.winfo_rooty() - parent.winfo_rooty()
                    self.assertGreaterEqual(x, 0)
                    self.assertGreaterEqual(y, 0)
                    self.assertLessEqual(x + item.winfo_width(), parent.winfo_width())
                    self.assertLessEqual(y + item.winfo_height(), parent.winfo_height())
                    parent = parent.master
        self.assertEqual(len(set(hints) - seen_hints), 0)
        self.assertFalse(set(names) - found, set(names) - found)

    def scenario(self, scale):
        d = self.pair()
        d.rename_set("很长的中文规则集名称" * 4)
        p = deepcopy(d.p)
        mode = p["modes"][self.bv]
        policy.put_mode(p, "很长的中文测试组合名称" * 5, mode["selected"], self.bv)
        for tag, node in mode["selected"].items():
            p["nodes"][node]["alias"] = "独立测试的长中文节点别名" * 5 + tag
        d.change(p)
        before = fixtures.snapshot(self.root)
        # Reuse the disposable auto=False fixture after setting Tk scaling.
        # Pixel-sized fonts still need a native Windows display check.
        instance = gui.tk.Tk()
        instance.tk.call("tk", "scaling", 96 * scale / 72)
        with patch.object(gui.tk, "Tk", return_value=instance):
            root, app, idle = self.open_gui()
        root.geometry("940x630")
        app.paint_home(self.bv)
        idle()
        self.assertEqual((root.winfo_width(), root.winfo_height()), (940, 630))
        self.assertAlmostEqual(float(root.tk.call("tk", "scaling")), 96 * scale / 72, delta=0.04)
        self.check_widgets(root, ["faq"])
        root.focus_force()
        idle()
        with patch.object(app, "help_page") as help_page:
            root.event_generate("<F1>")
            idle()
            help_page.assert_called_once_with()
        self.check_widgets(
            app.home,
            [
                "primary",
                "check",
                "rules",
                "edit",
                "new",
                "duplicate",
                "delete",
                "more",
                "copy_path",
                "bind",
                "unbind_home",
                "refresh",
            ],
            [app.message.get(), app.progress.get(), app.pair.get(), app.instructions.get()],
        )
        self.assertTrue(app.modes.bbox(self.bv))
        app.tabs.select(1)
        idle()
        self.check_widgets(app.lib, ["add", "rename", "delete", "refresh"])
        app.tabs.select(3)
        idle()
        self.check_widgets(
            app.advanced,
            [
                "unbind",
                "restore",
                "rollback",
                "diagnose",
                "checks",
                "test",
                "redacted",
                "help",
                "history",
                "stop_auto",
            ],
            [app.path_info.get(), app.archive.status.get()],
        )
        app.tabs.select(2)
        idle()
        book = app.book
        tree = book.tree
        tree.focus_force()
        idle()
        tree.selection_remove(*tree.selection())
        self.assertFalse(tree.selection())
        tree.event_generate("<Control-a>")
        idle()
        self.assertEqual(tree.selection(), tree.get_children())
        self.assertEqual(len(tree.selection()), 1)
        self.check_widgets(
            app.rules_page,
            [
                "new_set",
                "copy_set",
                "rename_set",
                "refs",
                "drop_set",
                "save",
                "add",
                "delete",
                "more_rules",
                "rule_details",
                "default",
                "match",
            ],
            [book.detail.get(), book.msg.get(), book.selected.get()],
        )
        book.more_btn.invoke()
        idle()
        more = root.grab_current()
        self.check_widgets(more, ["clear_rows"])
        more.event_generate("<Escape>")
        idle()
        self.assertIsNone(root.grab_current())
        tree.focus_force()
        idle()
        tree.event_generate("<Return>")
        idle()
        win = root.grab_current()
        self.assertEqual(win.winfo_name(), "rule_details")
        self.assertIn("很长的中文规则集名称" * 4, win.contents.get("1.0", "end"))
        win.event_generate("<Escape>")
        idle()
        self.assertIsNone(root.grab_current())
        tree.focus_force()
        idle()
        tree.event_generate("<Delete>")
        idle()
        win = root.grab_current()
        self.assertEqual(win.winfo_name(), "confirm")
        win.accept.invoke()
        idle()
        self.assertFalse(tree.get_children())
        tree.focus_force()
        idle()
        tree.event_generate("<Control-z>")
        idle()
        self.assertEqual(len(tree.get_children()), 1)
        self.assertEqual(fixtures.snapshot(self.root), before)

    def test_100(self):
        self.scenario(1)

    def test_125(self):
        self.scenario(1.25)

    def test_150(self):
        self.scenario(1.5)
