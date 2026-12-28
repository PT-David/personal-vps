"""Tk affordances, pending callbacks and menu grabs on disposable windows."""

import os
import time
import tkinter as tk
import unittest
from tkinter import ttk

import widgets


class Hints(unittest.TestCase):
    def setUp(self):
        root = self.root = tk.Tk()
        self.addCleanup(root.destroy)
        widgets.theme(root)
        self.errors = []
        root.report_callback_exception = lambda kind, error, tb: self.errors.append(kind)
        root.geometry("640x340+10+10")
        self.desktop = os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true"
        if self.desktop:
            # Separate test cases must not inherit a real hover over a table or
            # its overlay while exercising keyboard focus on the same window.
            root.update()
            root.event_generate("<Motion>", x=633, y=2, warp=True)
            root.update()
        bar = widgets.line(root)
        self.check = widgets.button(bar, "检查 v2rayN 当前节点", lambda: None, key="check")
        self.action = widgets.button(bar, "保存并更新", lambda: None, "Primary", "primary")
        self.quick = widgets.button(bar, "重新识别", lambda: None, "Link", "refresh")
        self.remove = widgets.button(bar, "删除组合", lambda: None, "Link", "delete")
        self.choice = tk.StringVar(root)
        self.combo = widgets.combo(widgets.line(root), self.choice, ["日常", "备用"])
        root.update()
        root.focus_force()
        root.update()

    def pause(self, duration=0.59):
        end = time.monotonic() + duration
        while time.monotonic() < end:
            self.root.update()
            time.sleep(0.01)
        self.root.update()
        self.assertFalse(self.errors)

    def visible(self):
        return [
            w for w in self.root.winfo_children() if w.winfo_name() == "quick_hint" and w.winfo_viewable()
        ]

    def test_variants_and_legend_keep_controls_distinct(self):
        style = ttk.Style(self.root)
        self.assertEqual(self.remove["style"], "Danger.TButton")
        self.assertIn("underline", str(style.lookup("Link.TButton", "font")))
        self.assertNotEqual(style.lookup("TButton", "background"), widgets.PAPER)
        for item in (self.check, self.action, self.quick, self.remove):
            key = item["style"]
            self.assertNotEqual(
                style.lookup(key, "background"), style.lookup(key, "background", ("active",))
            )
            self.assertNotEqual(
                style.lookup(key, "background"), style.lookup(key, "background", ("disabled",))
            )
            self.assertNotEqual(
                style.lookup(key, "bordercolor"), style.lookup(key, "bordercolor", ("focus",))
            )
        dialog = widgets.confirm(self.root, "清理", "仅处理已预览内容", "确认清理", lambda: None, True)
        self.assertEqual(dialog.accept["style"], "Danger.TButton")
        dialog.destroy()

    def test_keyboard_and_hover_never_move_focus(self):
        self.check.focus_force()
        self.pause()
        (tip,) = self.visible()
        self.assertIn("监听", tip["text"])
        self.assertIn("公网", tip["text"])
        self.assertEqual(self.root.focus_get(), self.check)
        self.assertIsNone(self.root.grab_current())
        self.check.event_generate("<Escape>")
        self.root.update()
        self.assertFalse(self.visible())
        self.quick.event_generate("<Enter>")
        self.pause()
        (tip,) = self.visible()
        self.assertIn("副本", tip["text"])
        self.assertEqual(self.root.focus_get(), self.check)
        self.assertGreaterEqual(tip.winfo_x(), 0)
        self.assertLessEqual(tip.winfo_x() + tip.winfo_width(), self.root.winfo_width())
        self.assertGreaterEqual(
            tip.winfo_y(), self.quick.winfo_rooty() - self.root.winfo_rooty() + self.quick.winfo_height()
        )
        self.quick.event_generate("<Leave>")
        self.root.update()
        self.assertFalse(self.visible())

    def test_native_popdown_modal_and_destroy_clear_pending_hints(self):
        self.check.focus_force()
        self.pause()
        self.assertTrue(self.visible())
        self.root.tk.call("ttk::combobox::Post", self.combo._w)
        self.root.update()
        self.assertFalse(self.visible())
        self.action.event_generate("<Enter>")
        self.pause()
        self.assertFalse(self.visible())
        self.assertTrue(str(self.root.tk.call("grab", "current", self.root._w)).endswith(".popdown"))
        self.root.tk.call("ttk::combobox::Unpost", self.combo._w)
        self.quick.event_generate("<Enter>")
        self.quick.destroy()
        win = widgets.Dialog(self.root, "测试", "example", 500, 230)
        target = widgets.button(widgets.line(win.body), "解除绑定", lambda: None, key="unbind")
        win.present("关闭", win.destroy)
        self.action.event_generate("<Enter>")
        self.pause()
        self.assertFalse(self.visible())
        target.focus_force()
        self.pause()
        self.assertEqual(self.root.grab_current(), win)
        self.assertEqual(self.root.focus_get(), target)
        self.assertTrue(win.nametowidget("quick_hint").winfo_viewable())
        child = widgets.confirm(win, "解除绑定", "保留外部副本", "解除绑定", lambda: None)
        self.root.update()
        self.assertNotIn("quick_hint", win.children)
        self.assertEqual(self.root.grab_current(), child)
        child.destroy()
        self.root.update()
        self.assertEqual(self.root.grab_current(), win)
        win.destroy()
        self.root.update()
        self.assertFalse(self.visible())
        self.assertFalse(self.errors)

    def test_keyboard_table_hint_and_actual_cell(self):
        table = widgets.grid(self.root, [("名称", 96), ("状态", 407)])
        widgets.sync(table, [("row", ("很长的组合名称" * 8, "正常"), "")])
        widgets.hint(table, "补写须主动勾选。")
        self.root.update()
        table.focus("row")
        table.focus_force()
        self.root.update()
        self.assertEqual(self.root.focus_get(), table)
        self.pause(0.9)
        self.assertEqual([w["text"] for w in self.visible()], ["补写须主动勾选。"])
        x, y, w, h = table.bbox("row", "#1")
        cx, cy = x + w // 2, y + h // 2
        self.assertEqual((table.identify_row(cy), table.identify_column(cx)), ("row", "#1"))
        # On a disposable Windows desktop keep the system pointer over the target,
        # so a real Leave event cannot cancel a synthetic hover.
        move = self.desktop
        seen = []
        for event in ("<Enter>", "<Motion>", "<Leave>", "<FocusOut>"):
            table.bind(event, lambda e, name=event: seen.append(name), add="+")
        table.event_generate("<Motion>", x=cx, y=cy, warp=move)
        if not move:
            table.event_generate("<Enter>", x=cx, y=cy)
        self.pause(0.85)
        if move:
            self.assertEqual(table.winfo_containing(*table.winfo_pointerxy()), table)
        self.assertEqual([w["text"] for w in self.visible()], ["很长的组合名称" * 8], seen[-8:])
        widgets.sync(table, [])
        self.root.update()
        self.assertFalse(self.visible())
        self.assertFalse(self.errors)
