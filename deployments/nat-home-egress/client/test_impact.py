"""Unsaved proposals use the real rule editor, including full order under a filter."""

import unittest
from copy import deepcopy
from unittest.mock import patch

import compose
import editor
import gui
import test_modes
import test_positions
import test_workbench as fx
from setup_ui import EXITS
from test_positions import find
from test_result_ui import labels
from test_workbench import snapshot


def replace(field, value):
    field.delete(0, "end")
    field.insert(0, value)


class Proposals(unittest.TestCase):
    open = test_positions.Positions.open
    insert = test_positions.Positions.insert

    def setUp(self):
        test_positions.Positions.setUp(self)
        match = patch("impact_ui.show")
        compare = patch("compare_ui.show")
        self.match = match.start()
        self.addCleanup(match.stop)
        self.compare = compare.start()
        self.addCleanup(compare.stop)

    def start(self):
        book = self.open()
        self.before = deepcopy(self.app.p)
        self.files = snapshot(self.folder)
        self.history = deepcopy(self.app.draft.history)
        return book

    def unchanged(self):
        self.assertEqual(self.app.p, self.before)
        self.assertEqual(self.files, snapshot(self.folder))
        self.assertEqual(self.app.draft.history, self.history)
        self.assertEqual(self.book.query.get(), "显示")
        self.assertFalse(self.app.error)

    def preview(self, win):
        self.match.reset_mock()
        self.root.update()
        btn = find(win, "preview_impact")
        self.assertTrue(btn.winfo_ismapped())
        btn.invoke()
        self.assertEqual(self.match.call_count, 1)
        self.assertEqual(self.match.call_args.args, (self.book,))
        args = self.match.call_args.kwargs
        self.assertIs(args["parent"], win)
        self.assertEqual(args["before"], self.before)
        self.assertEqual(args["after"]["schema"], 3)
        self.assertNotIn("rule_sets", args["after"])
        self.unchanged()
        return args["after"], args["focus_id"]

    def test_rule_page_launches_matching_and_comparison_for_current_book(self):
        self.start()
        panel = self.book.tree.master.master
        for key, callback in (("match", self.match), ("compare", self.compare)):
            btn = find(panel, key)
            self.assertTrue(btn.winfo_ismapped())
            self.assertGreaterEqual(btn.winfo_width(), btn.winfo_reqwidth() - 1)
            btn.invoke()
            callback.assert_called_once_with(self.book)
        self.unchanged()

    def test_proposed_fourth_row_is_same_in_form_and_review_with_two_visible(self):
        self.start()
        win = self.insert(4)
        self.root.update()
        ip = find(win, "ip")
        self.assertTrue(ip.winfo_ismapped())
        ip.insert(0, "192.0.2.0/24 | 2001:db8::/32")
        after, key = self.preview(win)
        self.assertEqual(after["rule_ids"][3], key)
        self.assertEqual(after["rules"][3]["ip"], ["192.0.2.0/24", "2001:db8::/32"])
        self.assertEqual(after["rules"][3]["domain"], ["full:new.example.org"])
        self.assertEqual(after["rules"][:3] + after["rules"][4:], self.before["rules"])
        win.accept.invoke()
        review = self.root.grab_current()
        pending, key = self.preview(review)
        self.assertEqual(after["rules"], pending["rules"])
        self.assertEqual(pending["rule_ids"][3], key)
        # Even an accidental mutation by a viewer cannot change the pending save.
        pending["rules"].clear()
        review.accept.invoke()
        self.root.update()
        self.assertEqual(self.app.p["rules"], after["rules"])
        self.assertEqual(self.app.p["rule_ids"][3], key)
        self.book.undo()
        self.assertEqual(self.app.p, self.before)

    def test_moving_to_specific_number_previews_final_position_without_saving(self):
        book = self.start()
        book.tree.selection_set(self.ids[1])
        self.root.update()
        book.move_btn.invoke()
        win = self.root.grab_current()
        replace(find(win, "position"), "4")
        after, key = self.preview(win)
        self.assertEqual(key, self.ids[1])
        self.assertEqual(after["rule_ids"][3], key)
        win.accept.invoke()
        review = self.root.grab_current()
        self.assertEqual(self.preview(review), (after, key))
        review.destroy()
        win.destroy()
        self.unchanged()

    def test_quick_moves_and_bulk_actions_always_offer_preview(self):
        for row in self.p["rules"][:2]:
            row["outboundTag"] = "LC"
        book = self.start()
        for action, index in (
            ("up", 1),
            ("down", 0),
            ("top", 1),
            ("bottom", 0),
            ("enable", 1),
            ("disable", 0),
            ("exit", 0),
        ):
            with self.subTest(action=action):
                book.tree.selection_set(self.ids[index])
                self.root.update()
                if action == "exit":
                    book.destination.set(EXITS["HOME"])
                book.batch(action)
                win = self.root.grab_current()
                after, key = self.preview(win)
                self.assertEqual(key, self.ids[index])
                if action in ("enable", "disable"):
                    self.assertEqual(after["rules"][index]["enabled"], action == "enable")
                elif action == "exit":
                    self.assertEqual(after["rules"][index]["outboundTag"], "HOME")
                else:
                    self.assertEqual(after["rule_ids"][:2], self.ids[:2][::-1])
                self.assertEqual(after["rules"][2:], self.before["rules"][2:])
                win.destroy()
        book.tree.selection_set(self.ids[:2])
        book.batch("delete")
        win = self.root.grab_current()
        self.assertIsNone(self.preview(win)[1])
        win.destroy()
        self.unchanged()

    def test_edit_preserves_scope_and_hidden_conditions_and_keeps_protection(self):
        self.p["rules"][0].update(ruleType=2, process=["legacy.exe"], inboundTag=["mixed"], protocol=["tls"])
        book = self.start()
        book.tree.selection_set(self.ids[0])
        self.root.update()
        book.edit_btn.invoke()
        win = self.root.grab_current()
        find(win, "exit").set(EXITS["HOME"])
        after, key = self.preview(win)
        self.assertEqual(key, self.ids[0])
        self.assertEqual(after["rules"][0], dict(self.before["rules"][0], outboundTag="HOME"))
        win.accept.invoke()
        review = self.root.grab_current()
        self.assertEqual(review.winfo_name(), "confirm")
        self.assertEqual(self.preview(review), (after, key))
        review.destroy()
        win.destroy()
        self.unchanged()

    def test_defaults_proposal_comes_from_live_controls(self):
        self.start().defaults()
        win = self.root.grab_current()
        find(win, "exit").set(EXITS["HOME"])
        find(win, "strategy").set("IPOnDemand")
        after, key = self.preview(win)
        self.assertIsNone(key)
        self.assertEqual(after, dict(self.before, default="HOME", domainStrategy="IPOnDemand"))
        win.destroy()
        self.unchanged()

    def test_invalid_edited_ip_blocks_both_preview_and_save(self):
        self.start()
        win = self.insert(4)
        for mask, action in (("192.0.2.0/35", find(win, "preview_impact")), ("2001:db8::/129", win.accept)):
            replace(find(win, "ip"), mask)
            action.invoke()
            self.root.update()
            error = self.root.grab_current()
            self.assertEqual(error.winfo_name(), "error")
            self.assertIn("CIDR", self.app.error)
            error.destroy()
            self.app.error = ""
            self.match.assert_not_called()
            self.unchanged()
        win.destroy()


@unittest.skipUnless(test_modes.CORE, "verified core required")
class ImpactPreview(unittest.TestCase):
    setUp = fx.Workbench.setUp
    add_nodes = fx.Workbench.add_nodes
    fresh = fx.Workbench.fresh
    bind = fx.Workbench.bind

    def test_real_match_from_fourth_position_review_projects_correct_generated_order(self):
        d = self.fresh()
        p = deepcopy(d.p)
        for i in range(5):
            editor.edit_rule(
                p, dict(fx.site(f"site{i}.example.org", "LC"), remarks="显示" if i < 2 else "隐藏"), index=i
            )
        d.change(p)
        root = gui.tk.Tk()
        app = gui.App(root, self.folder, auto=False)
        self.addCleanup(app.close)
        app.tabs.select(2)
        book = app.book
        book.query.set("显示")
        root.update()
        before = deepcopy(app.p)
        files = snapshot(self.root.parent)
        self.assertEqual(len(book.tree.get_children()), 2)
        book.add_btn.invoke()
        win = root.grab_current()
        find(win, "domains").insert("1.0", "full:news.example.org")
        find(win, "ip").insert(0, "192.0.2.0/24 | 2001:db8::/32")
        replace(find(win, "position"), "4")
        win.accept.invoke()
        review = root.grab_current()
        self.assertEqual(review.winfo_name(), "position_preview")
        find(review, "preview_impact").invoke()
        preview = root.grab_current()
        self.assertEqual(preview.winfo_name(), "match")
        for target in ("news.example.org", "192.0.2.255", "2001:db8::1"):
            preview.target.set(target)
            preview.accept.invoke()
            root.update()
            self.assertIn("第 4 条", labels(preview.table)[-1])
            self.assertEqual(labels(preview.table)[-2], "家宽")
            self.assertIn("家宽", preview.title_text.get())
            self.assertFalse(preview.expanded)
            preview.details.invoke()
            root.update()
            self.assertTrue(preview.expanded)
            details = "".join(labels(preview.more))
            for marker in ("调整后", "调整前", "草稿", "最近生成", "默认"):
                self.assertIn(marker, details)
        preview.target.set("site2.example.org")
        preview.accept.invoke()
        self.assertIn("第 3 条", labels(preview.table)[-1])
        summary = "".join(labels(preview.content))
        self.assertIn("第 4 条不会执行", summary)
        self.assertIn("清除筛选", summary)
        preview.destroy()
        self.assertIs(root.grab_current(), review)
        self.assertEqual(app.p, before)
        self.assertEqual(files, snapshot(self.root.parent))
        review.accept.invoke()
        root.update()
        self.assertEqual(app.p["rules"][3]["domain"], ["full:news.example.org"])
        for cfg in compose.generate(app.draft.project).values():
            ordered = [r for r in cfg["routing"]["rules"] if r.get("domain") or r.get("ip")]
            self.assertEqual(ordered[2]["domain"], ["full:site2.example.org"])
            self.assertEqual(ordered[3]["domain"], ["full:news.example.org"])
            self.assertEqual(ordered[4]["ip"], ["192.0.2.0/24", "2001:db8::/32"])
            self.assertEqual(ordered[5]["domain"], ["full:site3.example.org"])
            self.assertEqual([r["outboundTag"] for r in ordered[3:5]], ["HOME", "HOME"])
        book.undo()
        self.assertEqual(app.p, before)
        self.assertFalse(app.error)
