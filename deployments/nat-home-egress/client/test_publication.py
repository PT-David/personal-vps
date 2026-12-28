"""Issue #8. Synthetic A (three bound) and B (one unbound), no external requests."""

import unittest
from copy import deepcopy
from unittest.mock import patch

import editor
import policy
import publish
import test_modes
import test_workbench
import workbench_ui
from common import Refused, atomic
from test_workbench import site, snapshot


@unittest.skipUnless(test_modes.CORE, "requires verified core")
class Publication(unittest.TestCase):
    add_nodes = test_modes.Cases.add_nodes
    bind = test_workbench.Workbench.bind
    open_gui = test_workbench.Workbench.open_gui
    edit = test_workbench.Workbench.edit

    def setUp(self):
        test_modes.Cases.setUp(self)
        self.add_nodes("3456")
        self.av = self.vl
        self.hy, self.hop = policy.presets(self.p)
        self.first = {self.av, self.hy, self.hop}
        self.p["rules"] = [site("example.org", "LC")]
        publish.save(self.p, self.folder)
        self.copies = {}
        self.bind([self.av, self.hy, self.hop])
        d = self.d = editor.Draft(self.folder)
        self.a = d.sid
        d.rename_set("日常")
        self.b = d.add_set("社交", copy=True)
        p = deepcopy(d.p)
        editor.edit_rule(p, site("example.org", "HOME"), p["rule_ids"][0])
        self.bv = policy.put_mode(p, "社交 VLESS", p["modes"][self.av]["selected"])
        d.change(p)
        d.publish(d.plan({self.a, self.b}), [], True)
        self.bind([self.bv])
        self.old_id = publish.managed(self.folder)[self.bv]["id"]
        publish.unbind(self.folder, [self.bv], True)

    def test_unbound_previous_copy_never_grants_authority(self):
        before = snapshot(self.root)
        self.assertEqual(publish.scan(self.folder)[self.bv]["status"], "found")
        p = deepcopy(self.d.p)
        editor.edit_rule(p, site("example.org", "LC"), p["rule_ids"][0])
        self.d.change(p)
        plan = self.d.plan()
        self.assertEqual(plan["changed"], [self.bv])
        self.assertFalse(plan["eligible"])
        self.d.publish(plan, [], True)
        b = publish.scan(self.folder)[self.bv]
        self.assertEqual(b["status"], "unverified")
        self.assertTrue(b["old_match"])
        self.assertFalse(b["available"])
        self.assertRaises(Refused, publish.enroll, self.folder, self.bv, self.old_id, True)
        self.assertEqual(before, snapshot(self.root))
        self.assertEqual(set(publish.managed(self.folder)), self.first)
        atomic(self.copies[self.bv], {"external": True})
        b = publish.scan(self.folder)[self.bv]
        self.assertEqual(b["status"], "unverified")
        self.assertFalse(b["old_match"])
        self.assertFalse(b["available"])

    def test_home_and_rule_editor_choose_different_scopes_without_moving_focus(self):
        self.edit(self.d, self.b, "other.example.org", "HOME")
        root, app, idle = self.open_gui()
        app.paint_home(self.av)
        idle()
        before = snapshot(self.folder), snapshot(self.root)
        with patch.object(app, "preview_scope") as preview:
            workbench_ui.scope(app, self.av)
            idle()
            scope = root.grab_current()
            self.assertEqual(scope.winfo_name(), "scope")
            self.assertFalse(scope.chosen)
            scope.accept.invoke()
            preview.assert_called_once_with(set(), False)
            self.assertEqual(app.draft.sid, self.b)
            workbench_ui.scope(app)
            preview.assert_called_with({self.b}, False)
            self.assertEqual(before, (snapshot(self.folder), snapshot(self.root)))
            self.edit(app.draft, self.a, "new.example.org", "HOME")
            app.draft.select(self.b)
            workbench_ui.scope(app, self.av)
            idle()
            scope = root.grab_current()
            self.assertEqual(scope.chosen, {self.a})
            scope.accept.invoke()
            preview.assert_called_with({self.a}, False)
            self.assertEqual(app.draft.pending(), ({self.a, self.b}, False))
            review = workbench_ui.Review(app, app.draft.plan({self.a}))
            self.assertEqual(review.included, self.first)
            self.assertIn("社交", review.deferred)
            self.assertEqual(review.changes.item(self.bv, "values")[2], "配置不变")
            old = snapshot(self.folder), snapshot(self.root)
            review.destroy()
            idle()
            self.assertEqual(old, (snapshot(self.folder), snapshot(self.root)))

    def test_backlog_requires_selection_even_when_new_changes_overlap(self):
        self.edit(self.d, self.a, "new.example.org", "HOME")
        self.d.publish(self.d.plan(), [self.av], True)
        previous = publish.state(self.folder)
        before = {mid: path.read_bytes() for mid, path in self.copies.items()}
        root, app, idle = self.open_gui()
        plan = app.draft.plan()
        self.assertFalse(plan["creates_version"])
        self.assertEqual(set(plan["backlog"]), {self.hy, self.hop})
        review = workbench_ui.Review(app, plan)
        self.assertFalse(review.included)
        self.assertIn("待补写", review.changes.item(self.hy, "values"))
        review.changes.focus_force()
        review.changes.focus(self.hy)
        idle()
        review.changes.event_generate("<space>")
        idle()
        self.assertEqual(review.included, {self.hy})
        review.accept.invoke()
        idle()
        self.assertEqual(publish.state(self.folder), previous)
        for mid in (self.av, self.hop, self.bv):
            self.assertEqual(self.copies[mid].read_bytes(), before[mid])
        self.assertNotEqual(self.copies[self.hy].read_bytes(), before[self.hy])
        self.edit(app.draft, self.a, "again.example.org", "HOME")
        review = workbench_ui.Review(app, app.draft.plan())
        self.assertEqual(set(review.plan["changed"]), self.first)
        self.assertEqual(review.included, {self.av, self.hy})
        self.assertIn("待补写", review.changes.item(self.hop, "values"))
        review.destroy()

    def test_name_only_and_shared_changes_have_distinct_evidence(self):
        self.d.select(self.a)
        self.d.rename_set("社交")
        root, app, idle = self.open_gui()
        review = workbench_ui.Review(app, app.draft.plan())
        self.assertIn("改名", review.summary)
        self.assertFalse(review.included)
        self.assertNotEqual(
            review.changes.item(self.av, "values")[4], review.changes.item(self.bv, "values")[4]
        )
        review.destroy()
        p = deepcopy(app.p)
        node = p["modes"][self.av]["selected"]["LC"]
        p["nodes"][node]["alias"] = "共享节点名称"
        app.draft.change(p)
        review = workbench_ui.Review(app, app.draft.plan(set(), shared=True))
        self.assertEqual(review.referenced, {self.av, self.bv})
        self.assertFalse(review.included)
        self.assertIn("共享节点名称", review.details())
        self.assertTrue(
            all(self.copies[m].name[-13:] not in str(review.changes.item(m)) for m in self.first)
        )
        review.destroy()

    def test_unbind_rechecks_the_requested_single_record_under_lock(self):
        before = publish.managed(self.folder)
        files = snapshot(self.root)
        actual = before[self.av]
        self.assertRaises(Refused, publish.unbind, self.folder, [self.av, self.hy], True, expected=actual)
        self.assertRaises(Refused, publish.unbind, self.folder, [self.av], True, expected=before[self.hy])
        self.assertEqual(publish.managed(self.folder), before)
        publish.unbind(self.folder, [self.av], True, expected=actual)
        del before[self.av]
        self.assertEqual(publish.managed(self.folder), before)
        self.assertEqual(snapshot(self.root), files)

    def test_review_detail_shows_local_exit_change_without_writing(self):
        self.d.select(self.b)
        p = deepcopy(self.d.p)
        editor.edit_rule(p, site("example.org", "LC"), p["rule_ids"][0])
        self.d.change(p)
        root, app, idle = self.open_gui()
        original = snapshot(self.folder), snapshot(self.root)
        review = workbench_ui.Review(app, app.draft.plan())
        self.assertIn("第 1 条，目标由家宽出口改为莱卡云出口", review.details())
        review.actions.children["details"].invoke()
        idle()
        details = root.grab_current()
        self.assertEqual(details.winfo_name(), "details")
        details.accept.invoke()
        idle()
        self.assertIs(root.grab_current(), review)
        review.destroy()
        idle()
        self.assertEqual(original, (snapshot(self.folder), snapshot(self.root)))
