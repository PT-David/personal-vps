"""Issue #12. Full-order insertion, explicit positioning and reversible rule edits."""

import unittest
from copy import deepcopy

import editor
import gui
import policy
import test_editor
import test_modes
import test_workbench as fx
from common import Refused


def find(parent, key):
    if parent.winfo_name() == key:
        return parent
    for child in parent.winfo_children():
        got = find(child, key)
        if got is not None:
            return got


def news(name="新增"):
    return dict(enabled=True, remarks=name, domain=["full:news.example.org"], outboundTag="HOME")


class Positions(unittest.TestCase):
    setUp = test_editor.Editing.setUp

    def test_strict_full_table_index_no_clipping_and_empty(self):
        p = editor.prepare(policy.project())
        self.assertEqual(editor.position_index("1", 1), 0)
        for n in ("-1", "0", "1.5", "2", "", "1e0", "4" * 10000, "9_1"):
            with self.assertRaisesRegex(Refused, "1 到 1"):
                editor.position_index(n, 1)
        for n in (-1, True, 1, 0.5):
            self.assertRaises(Refused, editor.edit_rule, p, news(), index=n)
        self.assertEqual(p["rules"], [])
        original = editor.edit_rule(p, news(), index=0)
        head = editor.edit_rule(p, news(), index=0)
        tail = editor.edit_rule(p, news(), index=2)
        self.assertEqual(p["rule_ids"], [head, original, tail])
        self.assertRaises(Refused, editor.move_rule, p, tail, 3)
        editor.move_rule(p, tail, 0)
        self.assertEqual(p["rule_ids"], [tail, head, original])
        editor.move_rule(p, tail, 2)
        self.assertEqual(p["rule_ids"], [head, original, tail])

    def test_protection_uses_fields_not_names(self):
        p = self.p
        editor.edit_rule(p, dict(news(), enabled=False, outboundTag="block"), index=2)
        editor.edit_rule(p, dict(news(), domain=["full:" + policy.TARGETS["LC"]], outboundTag="LC"), index=3)
        p["rules"][4]["remarks"] = "直连 阻断 出口核对"
        before = deepcopy(p)
        key = editor.edit_rule(p, news(), index=0)
        notes = "".join(editor.position_notes(before, p, key))
        for word in ("阻断", "本机直连", "内置对照"):
            self.assertIn(word, notes)
        self.assertNotIn("直连 阻断 出口核对", notes)
        self.assertNotIn("已失效", notes)
        p = deepcopy(before)
        key = editor.edit_rule(p, news(), index=len(p["rules"]))
        self.assertIn("全匹配", "".join(editor.position_notes(before, p, key)))
        p = deepcopy(before)
        key = editor.edit_rule(p, news(), index=editor.insertion(p))
        self.assertFalse(editor.position_notes(before, p, key))

    def open(self):
        self.p["rules"][1]["enabled"] = False
        self.p["rules"][2]["remarks"] = "隐藏三"
        self.p["rules"][3]["remarks"] = "隐藏四"
        for row in self.p["rules"][:2]:
            row["remarks"] = "显示"
        editor.edit_rule(self.p, news("隐藏五"))
        root = self.root = gui.tk.Tk()
        app = self.app = gui.App(root, self.folder, auto=False)
        self.addCleanup(app.close)
        app.commit(self.p, "")
        app.tabs.select(2)
        root.geometry("940x630")
        root.update()
        self.book = app.book
        self.book.query.set("显示")
        root.update()
        self.assertEqual(self.book.tree.get_children(), tuple(self.ids[:2]))
        return self.book

    def insert(self, num):
        self.book.add_btn.invoke()
        w = self.root.grab_current()
        find(w, "domains").insert("1.0", "full:new.example.org")
        field = find(w, "position")
        self.assertEqual(field.get(), "6")
        field.delete(0, "end")
        field.insert(0, str(num))
        return w

    def test_filtered_insert_4_preview_cancel_reveal_reopen_and_undo(self):
        b = self.open()
        original = deepcopy(self.app.p)
        files = fx.snapshot(self.folder)
        win = self.insert(4)
        self.assertIn("第 3 条", win.neighbors.get())
        self.assertIn("隐藏四", win.neighbors.get())
        win.accept.invoke()
        review = self.root.grab_current()
        self.assertEqual(review.winfo_name(), "position_preview")
        msg = review.contents.get("1.0", "end")
        self.assertIn("第 5 条", msg)
        self.assertIn("隐藏四", msg)
        review.destroy()
        self.assertEqual(files, fx.snapshot(self.folder))
        win.accept.invoke()
        self.root.grab_current().accept.invoke()
        self.root.update()
        p = self.app.p
        key = p["rule_ids"][3]
        self.assertEqual(p["rules"][3]["domain"], ["full:new.example.org"])
        self.assertEqual(p["rules"][:3] + p["rules"][4:], original["rules"])
        self.assertEqual(p["rule_ids"][:3] + p["rule_ids"][4:], original["rule_ids"])
        self.assertEqual({k: p["origins"][k] for k in original["rule_ids"]}, original["origins"])
        self.assertEqual(b.query.get(), "显示")
        self.assertFalse(b.tree.exists(key))
        b.clear_filter()
        self.assertEqual(b.tree.selection(), (key,))
        d = editor.Draft(self.folder)
        self.assertEqual(d.p, p)
        d.undo()
        self.assertEqual(d.p, original)

    def test_invalid_input_and_protection_preview_are_nonmutating(self):
        self.open()
        snapshot = fx.snapshot(self.folder)
        win = self.insert(8)
        self.assertIn("1 到 7", win.neighbors.get())
        win.accept.invoke()
        self.root.update()
        error = self.root.grab_current()
        self.assertEqual(error.winfo_name(), "error")
        self.assertIn("1 到 7", self.app.error)
        error.destroy()
        self.app.error = ""
        field = find(win, "position")
        field.delete(0, "end")
        field.insert(0, "7")
        win.accept.invoke()
        review = self.root.grab_current()
        self.assertIn("全匹配", review.contents.get("1.0", "end"))
        review.destroy()
        win.destroy()
        self.assertEqual(snapshot, fx.snapshot(self.folder))

    def test_anchor_multi_no_guess_and_move_outside_filter(self):
        b = self.open()
        b.tree.selection_set(self.ids[:2])
        b.add_btn.invoke()
        win = self.root.grab_current()
        self.assertEqual(len(find(win, "position_mode")["values"]), 2)
        win.destroy()
        b.tree.selection_set(self.ids[1])
        self.root.update()
        b.add_btn.invoke()
        win = self.root.grab_current()
        mode = find(win, "position_mode")
        for option, expected in ((2, "2"), (3, "3"), (0, "6")):
            mode.current(option)
            mode.event_generate("<<ComboboxSelected>>")
            self.root.update()
            self.assertEqual(find(win, "position").get(), expected)
        win.destroy()
        before = deepcopy(self.app.p)
        b.move_btn.invoke()
        win = self.root.grab_current()
        field = find(win, "position")
        field.delete(0, "end")
        field.insert(0, "6")
        win.accept.invoke()
        self.root.grab_current().accept.invoke()
        self.root.update()
        self.assertEqual(self.app.p["rule_ids"][-1], self.ids[1])
        self.assertEqual(self.app.p["origins"], before["origins"])
        b.undo()
        self.assertEqual(self.app.p, before)


@unittest.skipUnless(test_modes.CORE, "verified core required")
class Scoped(unittest.TestCase):
    setUp = fx.Workbench.setUp
    add_nodes = fx.Workbench.add_nodes
    fresh = fx.Workbench.fresh
    pair = fx.Workbench.pair
    bind = fx.Workbench.bind
    edit = fx.Workbench.edit

    def test_partial_publish_and_reopen_preserve_other_rule_set_and_copy(self):
        d = self.pair()
        self.edit(d, self.b, "draft.example.org", "HOME")
        pending = deepcopy(d.project["rule_sets"][self.b])
        copy = self.copies[self.bv].read_bytes()
        d.select(self.a)
        p = deepcopy(d.p)
        for i in range(5):
            editor.edit_rule(p, fx.site(f"example{i}.org", "LC"), index=i)
        d.change(p)
        old = deepcopy(p)
        rid = editor.edit_rule(p, news(), index=editor.position_index("4", 7))
        d.change(p)
        d = editor.Draft(self.folder)
        d.select(self.a)
        self.assertEqual(d.p["rule_ids"][3], rid)
        d.undo()
        self.assertEqual(d.p, old)
        d.change(p)
        plan = d.plan()
        self.assertEqual(set(plan["eligible"]), {self.av, self.ah})
        d.publish(plan, [self.av], True)
        self.assertEqual(d.saved["rule_sets"][self.a]["rule_ids"][3], rid)
        self.assertEqual(d.project["rule_sets"][self.b], pending)
        self.assertEqual(copy, self.copies[self.bv].read_bytes())
