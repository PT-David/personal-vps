"""Read-only review windows on a disposable Tk interpreter, with synthetic projects."""

import unittest
from copy import deepcopy
from unittest.mock import patch

import compare_ui
import editor
import gui
import impact_ui
import policy
import test_modes
import test_workbench as fx
from test_positions import find


def labels(parent):
    result = []
    for child in parent.winfo_children():
        if child.winfo_class() in ("Label", "TLabel"):
            result.append(str(child.cget("text")))
        result.extend(labels(child))
    return result


@unittest.skipUnless(test_modes.CORE, "isolated Xray required")
class Results(unittest.TestCase):
    setUp = fx.Workbench.setUp
    bind = fx.Workbench.bind
    open_gui = fx.Workbench.open_gui
    add_nodes = fx.Workbench.add_nodes
    pair = fx.Workbench.pair
    fresh = fx.Workbench.fresh
    activate = fx.Workbench.activate

    def scenario(self, scale, wide=False):
        d = self.pair()
        self.activate(self.av)
        d.select(self.b)
        p = deepcopy(d.p)
        name = ("知识库与项目组｜自定 · 1.2 " * 3).strip()
        policy.put_mode(p, name, p["modes"][self.bv]["selected"], self.bv)
        d.change(p)
        snapshot = fx.snapshot(self.root.parent)
        root = gui.tk.Tk()
        root.tk.call("tk", "scaling", scale * 96 / 72)
        with patch.object(gui.tk, "Tk", return_value=root):
            root, app, idle = self.open_gui()
        root.geometry("1120x740" if wide else "940x630")
        root.focus_force()
        app.tabs.select(2)
        book = app.book
        book.choose(self.a, self.av)
        idle()
        win = compare_ui.show(book)
        win.geometry("1080x650" if wide else "900x580")
        opts = {v: k for k, v in win.choices.items()}
        win.left.set(opts[self.a, self.av])
        win.right.set(opts[self.a, self.ah])
        win.target.set("example.org")
        win.run.invoke()
        idle()
        self.assertIn("家宽", win.title_text.get())
        self.assertEqual([k for k, _, _, changed in win.view.rows if changed], ["协议", "端口跳跃"])
        self.assertEqual([k for k, _, _, _ in win.view.rows], ["预计出口", "命中规则", "协议", "端口跳跃"])
        self.assertFalse(win.expanded)
        for cell in win.table.winfo_children():
            if cell.winfo_class() == "Label":
                self.assertLessEqual(cell.winfo_height(), cell.winfo_reqheight() + 30)
                self.assertGreaterEqual(cell.winfo_height(), cell.winfo_reqheight())
                self.assertLessEqual(cell.winfo_rooty() + cell.winfo_height(), win.actions.winfo_rooty())
        for c in (win.selectors[0], win.selectors[1], win.network_box):
            root.tk.call("ttk::combobox::Post", c._w)
            try:
                idle()
                for _ in range(2):
                    app.watch()
                    idle()
                    self.assertTrue(app._grab_path().endswith(".popdown"))
            finally:
                root.tk.call("ttk::combobox::Unpost", c._w)
                idle()
            self.assertIs(root.grab_current(), win)
            self.assertEqual(win.target.get(), "example.org")
        self.assertEqual(win.network_box.get(), "TCP")
        win.right.set(win.left.get())
        idle()
        self.assertIn("相同", win.title_text.get())
        self.assertEqual(labels(win.table).count("家宽"), 1)
        win.right.set(opts[self.b, self.bv])
        win.geometry("760x515")
        idle()
        self.assertIn(name, labels(win))
        win.right.set(opts[self.a, self.ah])
        idle()
        self.assertNotIn(name, labels(win))
        self.assertFalse(win.selectors[1].full.winfo_ismapped())
        win.right.set(opts[self.b, self.bv])
        idle()
        self.assertTrue(win.selectors[1].full.winfo_ismapped())
        self.assertIn(name, labels(win))
        win.details.invoke()
        idle()
        win.canvas.focus_force()
        idle()
        self.assertIs(root.focus_get(), win.canvas)
        win.canvas.yview_moveto(0)
        win.canvas.event_generate("<Next>")
        idle()
        self.assertGreater(win.canvas.yview()[0], 0)
        self.assertLess(win.canvas.yview()[1], 1)

        def state():
            return win.left.get(), win.right.get(), win.target.get(), win.net.get(), win.port.get()

        saved, inputs = win.canvas.yview(), state()
        find(win, "compare_faq").invoke()
        idle()
        popup = root.grab_current()
        self.assertEqual(popup.winfo_name(), "faq_panel")
        popup.field.focus_force()
        idle()
        self.assertIs(root.focus_get(), popup.field)
        self.assertEqual(win.canvas.yview(), saved)
        popup.field.event_generate("<Escape>")
        idle()
        self.assertIs(root.grab_current(), win)
        self.assertIs(root.focus_get(), win.canvas)
        self.assertEqual(state(), inputs)
        self.assertEqual(win.canvas.yview()[0], saved[0])
        self.assertEqual(win.canvas.yview(), saved)
        # Send the same key to the restored control, without setting focus again.
        root.focus_get().event_generate("<Next>")
        idle()
        self.assertGreater(win.canvas.yview()[0], saved[0])
        self.assertEqual(state(), inputs)
        win.target.set("new.example.org")
        self.assertFalse(win.results)
        self.assertNotIn("两边预计", win.title_text.get())
        win.destroy()
        after = deepcopy(app.p)
        key = editor.edit_rule(after, dict(fx.site("new.example.org", "block"), remarks="新规则"), index=0)
        preview = impact_ui.show(book, before=app.p, after=after, focus_id=key)
        preview.target.set("new.example.org")
        preview.field.focus_force()
        idle()
        preview.field.event_generate("<Return>")
        idle()
        self.assertTrue(preview.locate.instate(["disabled"]))
        self.assertIn("阻断", preview.title_text.get())
        self.assertIn("尚未保存", labels(preview))
        self.assertFalse(preview.expanded)
        preview.details.invoke()
        idle()
        self.assertTrue(preview.expanded)
        preview.focus_force()
        idle()
        preview.event_generate("<Escape>")
        idle()
        self.assertFalse(preview.winfo_exists())
        self.assertEqual(snapshot, fx.snapshot(self.root.parent))
        self.assertFalse(app.error)

    def test_regular(self):
        self.scenario(1)

    def test_medium(self):
        self.scenario(1.25, True)

    def test_large(self):
        self.scenario(1.5)
