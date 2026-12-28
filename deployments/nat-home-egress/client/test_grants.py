"""Old authorizations remain accessible without changing a single external byte."""

import sqlite3
import unittest
from contextlib import closing
from copy import deepcopy

import editor
import grants
import history
import policy
import publish
import sources
import test_modes
import test_publication as fx
from common import Refused, atomic
from test_workbench import snapshot


@unittest.skipUnless(test_modes.CORE, "verified core required")
class OldGrants(unittest.TestCase):
    add_nodes = fx.Publication.add_nodes
    bind = fx.Publication.bind
    open_gui = fx.Publication.open_gui
    edit = fx.Publication.edit

    def setUp(self):
        fx.Publication.setUp(self)
        publish.enroll(self.folder, self.bv, self.old_id, True)
        self.records = publish.managed(self.folder)
        self.orig = snapshot(self.root)
        self.source = self.d.base

    def rollback(self):
        publish.rollback(self.folder, workspace=self.d)
        self.d = editor.Draft(self.folder)

    def orphan(self):
        self.rollback()
        self.edit(self.d, self.a, "late.example.org", "HOME")
        self.d.publish(self.d.plan(), [], True)
        self.d = editor.Draft(self.folder)
        self.assertNotIn(
            self.bv, publish.revision(self.folder, publish.state(self.folder)["previous"])[1]["modes"]
        )
        self.assertEqual(set(self.d.saved["modes"]), self.first)
        self.assertEqual(self.records, publish.managed(self.folder))
        return grants.list_old(self.d)[self.bv]

    def test_rollback_roundtrip_preserves_authorization_then_publish_and_reopen(self):
        self.rollback()
        self.assertEqual(set(grants.list_old(self.d)), {self.bv})
        self.rollback()
        self.assertEqual(grants.list_old(self.d), {})
        self.assertEqual(publish.scan(self.folder)[self.bv]["status"], "bound")
        item = self.orphan()
        self.assertEqual(item["state"], "一致")
        self.assertIn(self.source, item["detail"])
        self.assertIn(self.old_id, item["detail"])
        self.assertEqual(snapshot(self.root), self.orig)
        self.assertTrue(history.preview(self.folder, 1, mid=self.bv)["linked"])
        self.assertRaises(Refused, grants.detach, self.d, item)
        grants.detach(self.d, item, True)
        self.assertFalse(history.preview(self.folder, 1, mid=self.bv)["linked"])
        self.assertRaises(Refused, grants.detach, self.d, item, True)
        self.unchanged()

    def unchanged(self):
        self.assertEqual(snapshot(self.root), self.orig)
        self.assertEqual(publish.managed(self.folder), {k: self.records[k] for k in self.first})

    def test_modified_file_same_record_then_missing_file_then_removed_row(self):
        old = self.orphan()
        path = self.copies[self.bv]
        atomic(path, {"modified": True})
        self.assertRaises(Refused, grants.detach, self.d, old, True)
        changed = grants.list_old(self.d)[self.bv]
        self.assertEqual(changed["state"], "被修改")
        path.unlink()
        self.assertRaises(Refused, grants.detach, self.d, changed, True)
        missing = grants.list_old(self.d)[self.bv]
        self.assertEqual(missing["state"], "已丢失")
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            db.execute("DELETE FROM ProfileItem WHERE IndexId=?", (self.old_id,))
            db.commit()
        self.assertRaises(Refused, grants.detach, self.d, missing, True)
        self.orig = snapshot(self.root)
        grants.detach(self.d, grants.list_old(self.d)[self.bv], True)
        self.unchanged()

    def test_same_name_and_bytes_need_explicit_grant(self):
        self.orphan()
        d = self.d
        d.select(self.a)
        b = d.add_set("社交", copy=True)
        p = deepcopy(d.p)
        prior = publish.revision(self.folder, self.source)[1]
        p["rules"] = prior["rule_sets"][self.b]["rules"]
        p["rule_ids"] = p["rule_ids"][: len(p["rules"])]
        p["origins"] = {k: p["origins"][k] for k in p["rule_ids"]}
        p["default"] = prior["rule_sets"][self.b]["default"]
        replacement = policy.put_mode(p, "社交 VLESS", p["modes"][self.av]["selected"])
        d.change(p)
        d.publish(d.plan({b}), [], True)
        self.assertNotEqual(replacement, self.bv)
        self.assertTrue(publish.scan(self.folder)[replacement]["matches"])
        self.assertFalse(publish.scan(self.folder)[replacement]["available"])
        self.assertRaises(Refused, publish.enroll, self.folder, replacement, self.old_id, True)
        grants.detach(d, grants.list_old(d)[self.bv], True)
        self.unchanged()
        self.assertEqual(publish.scan(self.folder)[replacement]["status"], "found")
        publish.enroll(self.folder, replacement, self.old_id, True)
        self.assertEqual(snapshot(self.root), self.orig)

    def test_expired_record_or_return_to_current_refuses(self):
        self.rollback()
        old = grants.list_old(self.d)[self.bv]
        altered = deepcopy(self.records)
        altered[self.bv]["id"] = "different"
        atomic(self.folder / "managed.json", altered)
        self.assertRaises(Refused, grants.detach, self.d, old, True)
        atomic(self.folder / "managed.json", self.records)
        self.rollback()
        self.assertRaises(Refused, grants.detach, self.d, old, True)
        self.assertEqual(publish.managed(self.folder), self.records)

    def test_dialog_cancel_old_orphan_is_visible_until_single_confirm(self):
        root, app, idle = self.open_gui()
        app.tabs.select(3)
        idle()
        self.assertFalse(app.old_bindings_btn.winfo_ismapped())
        app.rollback()
        content = root.grab_current().contents.get("1.0", "end")
        for term in ["从当前项目消失", "社交 VLESS", "仍保留", "重新出现"]:
            self.assertIn(term, content)
        root.grab_current().accept.invoke()
        idle()
        app.tabs.select(3)
        idle()
        self.assertTrue(app.old_bindings_btn.winfo_ismapped())
        app.old_bindings_btn.invoke()
        idle()
        win = root.grab_current()
        win.tree.selection_set(self.bv)
        idle()
        win.accept.invoke()
        root.grab_current().destroy()
        idle()
        self.assertEqual(self.records, publish.managed(self.folder))
        win.accept.invoke()
        root.grab_current().accept.invoke()
        idle()
        self.assertFalse(app.old_bindings_btn.winfo_ismapped())
        self.unchanged()
