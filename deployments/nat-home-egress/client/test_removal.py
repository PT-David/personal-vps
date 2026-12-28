"""Deletion never writes to the disposable v2rayN fixtures."""

import sqlite3
import unittest
import uuid
from contextlib import closing
from copy import deepcopy
from unittest.mock import patch

import editor
import history
import policy
import publish
import removal
import sources
import test_modes
import test_workbench as fx
from common import Refused, atomic, packed


@unittest.skipUnless(test_modes.CORE, "requires verified core")
class Removal(unittest.TestCase):
    setUp = fx.Workbench.setUp
    add_nodes = fx.Workbench.add_nodes
    fresh = fx.Workbench.fresh
    bind = fx.Workbench.bind
    pair = fx.Workbench.pair
    edit = fx.Workbench.edit
    activate = fx.Workbench.activate
    open_gui = fx.Workbench.open_gui

    def prepared(self):
        d = self.pair()
        self.activate(self.av)
        publish.unbind(self.folder, [self.bv], True)
        return d

    def remove(self, d, mid=None, drop=True):
        plan = removal.preview(d, mid or self.bv)
        return removal.apply(d, plan, drop, True)

    def gone(self, mid):
        d = editor.Draft(self.folder)
        for p in (d.saved, d.project):
            self.assertNotIn(mid, p["modes"])
        self.assertNotIn(mid, packed(d.stacks))
        root, _, manifest = publish.current(self.folder)
        self.assertNotIn(mid, manifest["files"])
        self.assertFalse((root / "import" / (mid + ".json")).exists())
        return d

    def test_delete_saves_only_removal_and_rejects_replay_preserving_a_and_unrelated_drafts(self):
        d = self.prepared()
        self.edit(d, self.a, "keep.example.org", "HOME")
        self.edit(d, self.b, "remove.example.org", "block")
        c = d.add_set("社交", copy=True)
        self.edit(d, c, "independent.example.org", "LC")
        prior = deepcopy(d.project)
        old = d.base
        copies = fx.snapshot(self.root)
        records = publish.managed(self.folder)
        orig = fx.snapshot(self.folder)
        plan = removal.preview(d, self.bv)
        self.assertTrue(plan["exclusive"] and plan["can_remove"])
        self.assertIn("社交", plan["details"])
        self.assertRaises(Refused, removal.apply, d, plan, True)
        self.assertEqual(fx.snapshot(self.folder), orig)
        removal.apply(d, plan, True, True)
        self.assertRaises(Refused, removal.apply, d, plan, True, True)
        d = self.gone(self.bv)
        self.assertNotIn(self.b, packed(d.stacks))
        self.assertEqual(d.project["nodes"], prior["nodes"])
        for k in [self.a, c]:
            self.assertEqual(d.project["rule_sets"][k], prior["rule_sets"][k])
        self.assertNotIn(self.b, d.saved["rule_sets"])
        self.assertEqual(publish.state(self.folder)["previous"], old)
        self.assertEqual(fx.snapshot(self.root), copies)
        self.assertEqual(publish.managed(self.folder), records)
        self.assertEqual(d.pending(), ({self.a, c}, False))
        self.assertIn("社交", removal.restoring(d, publish.revision(self.folder, old)[1]))
        d.select(c)
        d.undo()
        self.assertNotIn("independent.example.org", packed(d.p))
        d.select(self.a)
        d.publish(d.plan(), [self.av], True)
        d = self.gone(self.bv)
        self.assertIn("keep.example.org", packed(d.saved))
        d.select(self.a)
        d.publish(d.plan(), [self.ah], True)
        self.gone(self.bv)
        self.assertEqual(publish.managed(self.folder).keys(), records.keys())

    def test_unpublished_draft_only_and_no_external_import(self):
        d = self.fresh()
        self.edit(d, self.a, "pending.example.org", "block")
        self.b = d.add_set("复制", copy=True)
        p = deepcopy(d.p)
        self.bv = policy.put_mode(p, "临时", p["modes"][self.av]["selected"])
        d.change(p)
        original = fx.snapshot(self.folder / "versions")
        external = fx.snapshot(self.root)
        self.remove(d)
        d = self.gone(self.bv)
        self.assertEqual(fx.snapshot(self.folder / "versions"), original)
        self.assertEqual(fx.snapshot(self.root), external)
        self.assertIn("pending.example.org", packed(d.project))
        self.assertNotIn(self.b, packed(d.project))

    def test_shared_by_saved_or_draft_second_reference_never_drop(self):
        d = self.prepared()
        d.select(self.b)
        p = deepcopy(d.p)
        other = policy.put_mode(p, "另一组合", p["modes"][self.av]["selected"])
        d.change(p)
        self.assertFalse(removal.preview(d, self.bv)["exclusive"])
        self.assertRaises(Refused, self.remove, d)
        d.publish(d.plan(), [], True)
        p = deepcopy(d.p)
        del p["modes"][other]
        d.change(p)
        self.assertRaises(Refused, self.remove, d)
        self.remove(d, drop=False)
        d = self.gone(self.bv)
        self.assertIn(self.b, d.project["rule_sets"])
        self.assertIn(other, d.saved["modes"])
        self.assertNotIn(other, d.project["modes"])

    def test_active_unbound_and_unknown_custom_are_blocked_even_after_preview(self):
        d = self.pair()
        self.activate(self.av)
        blocked = removal.preview(d, self.bv)
        self.assertFalse(blocked["can_remove"])
        self.assertRaises(Refused, removal.apply, d, blocked, True, True)
        self.activate(self.bv)
        publish.unbind(self.folder, [self.bv], True)
        self.assertFalse(removal.preview(d, self.bv)["can_remove"])
        self.activate(self.av)
        ok = removal.preview(d, self.bv)
        self.assertTrue(ok["can_remove"])
        self.app["IndexId"] = "missing"
        atomic(self.root / "guiConfigs/guiNConfig.json", self.app)
        self.assertFalse(removal.preview(d, self.bv)["can_remove"])
        self.assertRaises(Refused, removal.apply, d, ok, True, True)
        self.assertIn(self.bv, publish.current(self.folder)[1]["modes"])

    def test_duplicate_same_alias_and_same_bytes_are_not_authority(self):
        d = self.prepared()
        src = self.copies[self.bv]
        copy = src.with_name(str(uuid.uuid4()) + ".json")
        copy.write_bytes(src.read_bytes())
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            db.execute(
                "INSERT INTO ProfileItem(IndexId,Address,CoreType,ConfigType,Remarks) VALUES('repeat',?,2,2,'same alias')",
                (copy.name,),
            )
            db.commit()
        snapshot = fx.snapshot(self.root)
        self.assertIn("2 份", removal.preview(d, self.bv)["details"])
        self.remove(d)
        self.assertEqual(fx.snapshot(self.root), snapshot)
        self.gone(self.bv)

    def test_drift_missing_or_removed_custom_requires_only_target_unbind(self):
        d = self.pair()
        self.activate(self.av)
        path = self.copies[self.bv]
        key = publish.managed(self.folder)[self.bv]["id"]
        path.write_bytes(b"{}")
        self.assertIn("异常", removal.preview(d, self.bv)["details"])
        self.assertRaises(Refused, self.remove, d)
        path.unlink()
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            db.execute("DELETE FROM ProfileItem WHERE IndexId=?", (key,))
            db.commit()
        self.assertFalse(removal.preview(d, self.bv)["can_remove"])
        publish.unbind(self.folder, [self.bv], True)
        snap = fx.snapshot(self.root)
        self.remove(d)
        self.gone(self.bv)
        self.assertEqual(set(publish.managed(self.folder)), {self.av, self.ah})
        self.assertEqual(fx.snapshot(self.root), snap)

    def test_stale_plan_cannot_remove_new_draft_or_altered_binding(self):
        d = self.prepared()
        plan = removal.preview(d, self.bv)
        self.edit(editor.Draft(self.folder), self.a, "keep.example.org", "HOME")
        self.assertRaises(Refused, removal.apply, d, plan, True, True)
        d = editor.Draft(self.folder)
        plan = removal.preview(d, self.bv)
        publish.enroll(self.folder, self.bv, "i2", True)
        self.assertRaises(Refused, removal.apply, d, plan, True, True)

    def test_pending_after_crash_requires_exact_explicit_recovery_then_retry(self):
        d = self.prepared()
        self.edit(d, self.a, "keep.example.org", "HOME")
        original = fx.snapshot(self.root)
        write = publish.atomic

        def interrupt(path, doc):
            write(path, doc)
            if path.name == "current.json":
                raise KeyboardInterrupt()

        with patch.object(publish, "atomic", interrupt):
            self.assertRaises(KeyboardInterrupt, self.remove, d)
        d = editor.Draft(self.folder)
        self.assertRaises(Refused, removal.preview, d, self.av)
        self.assertIn("社交", removal.recovery_summary(d))
        after = publish.state(self.folder)
        old = self.folder / "versions" / after["previous"] / "import" / (self.bv + ".json")
        data = old.read_bytes()
        old.write_bytes(b"{}")
        self.assertRaises(Refused, publish.recover, self.folder, True)
        self.assertEqual(publish.state(self.folder), after)
        self.assertTrue((self.folder / "pending.json").is_file())
        old.write_bytes(data)
        publish.recover(self.folder, True)
        d = editor.Draft(self.folder)
        self.assertIn(self.bv, d.project["modes"])
        self.remove(d)
        d = self.gone(self.bv)
        self.assertIn("keep.example.org", packed(d.project))
        self.assertEqual(fx.snapshot(self.root), original)

    def test_no_silent_discard_of_unrelated_draft_or_cleanup_preference(self):
        d = self.prepared()
        history.configure(self.folder, history.preview(self.folder, 2), True, True)
        auto = history.preferences(self.folder)
        self.edit(d, self.b, "private.example.org", "HOME")
        self.remove(d, drop=False)
        d = self.gone(self.bv)
        self.assertEqual(history.preferences(self.folder), auto)
        self.assertIn("private.example.org", packed(d.project))
        self.assertNotIn("private.example.org", packed(d.saved))
        self.assertIn(self.b, d.stacks)
        d.undo()
        self.gone(self.bv)

    def test_actual_undo_point_and_recovery_dialog_lists_recreated_objects(self):
        d = self.prepared()
        before = fx.snapshot(self.root)
        self.remove(d)
        root, app, idle = self.open_gui()
        app.rollback()
        idle()
        win = root.grab_current()
        details = win.contents.get("1.0", "end")
        self.assertIn("智能｜社交｜VLESS", details)
        self.assertIn("规则集　社交", details)
        win.destroy()
        self.gone(self.bv)
        app.rollback()
        root.grab_current().accept.invoke()
        idle()
        self.assertIn(self.bv, app.draft.project["modes"])
        self.assertNotIn(self.bv, publish.managed(self.folder))
        self.assertEqual(fx.snapshot(self.root), before)
        app.rollback()
        root.grab_current().accept.invoke()
        idle()
        self.gone(self.bv)

    def test_generated_only_and_last_mode_reversible_without_node_or_file_loss(self):
        d = self.fresh()
        self.app["IndexId"] = "1"
        atomic(self.root / "guiConfigs/guiNConfig.json", self.app)
        publish.unbind(self.folder, [self.av, self.ah], True)
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            db.execute("DELETE FROM ProfileItem WHERE ConfigType=2")
            db.commit()
        original = fx.snapshot(self.root)
        self.remove(d, self.ah, False)
        d = self.gone(self.ah)
        self.remove(d, self.av, False)
        d = self.gone(self.av)
        self.assertFalse(d.project["modes"])
        self.assertEqual(d.project["nodes"], self.p["nodes"])
        self.assertTrue(history.preview(self.folder, 1, mid=self.av)["previous"])
        publish.rollback(self.folder, workspace=d)
        self.assertIn(self.av, editor.Draft(self.folder).project["modes"])
        publish.rollback(self.folder, workspace=editor.Draft(self.folder))
        self.gone(self.av)
        self.assertEqual(fx.snapshot(self.root), original)

    def test_verified_backup_provenance_survives_detach_and_cleanup(self):
        d = self.pair()
        self.activate(self.av)
        self.edit(d, self.b, "prior.example.org", "HOME")
        d.publish(d.plan(), [self.bv], True)
        path = self.folder / "backups" / (publish.managed(self.folder)[self.bv]["backup"] + ".json")
        self.assertTrue(path.exists())
        self.assertEqual(history.preview(self.folder, 1, mid=self.bv)["drop_backups"], 0)
        publish.unbind(self.folder, [self.bv], True)
        before = fx.snapshot(self.root)
        self.remove(d)
        plan = history.preview(self.folder, 1, mid=self.bv)
        self.assertEqual((plan["drop_backups"], plan["drop_versions"]), (1, 0))
        self.assertTrue(plan["previous"])
        result = history.cleanup(self.folder, plan, True)
        self.assertEqual(result["backups"], 1)
        self.assertFalse(path.exists())
        self.assertEqual(fx.snapshot(self.root), before)
        self.gone(self.bv)

    def test_failure_before_pointer_change_is_retriable(self):
        d = self.prepared()
        self.edit(d, self.a, "pending.example.org", "direct")
        before = fx.snapshot(self.root)
        real = publish.atomic

        def fail_once(path, doc):
            if path.name == "current.json" and doc["active"] != d.base:
                raise PermissionError()
            real(path, doc)

        with patch.object(publish, "atomic", fail_once):
            self.assertRaises(Refused, self.remove, d)
        self.assertFalse((self.folder / "pending.json").exists())
        self.assertIn(self.bv, editor.Draft(self.folder).saved["modes"])
        self.remove(editor.Draft(self.folder))
        d = self.gone(self.bv)
        self.assertIn("pending.example.org", packed(d.project))
        self.assertEqual(fx.snapshot(self.root), before)

    def test_no_auto_read_of_previous_app_directory(self):
        self.pair()
        with patch.object(sources, "legacy", side_effect=AssertionError("manual migration only")):
            root, app, idle = self.open_gui()
            app.guide(3)
            idle()
            self.assertTrue(app.importer.options)

    def test_active_pointer_switched_but_runtime_still_old_b(self):
        d = self.pair()
        self.activate(self.bv)
        self.edit(d, self.b, "new.example.org", "HOME")
        d.publish(d.plan(), [], True)
        publish.unbind(self.folder, [self.bv], True)
        for key in (publish.managed(self.folder)[self.av]["id"], "1"):
            self.app["IndexId"] = key
            atomic(self.root / "guiConfigs/guiNConfig.json", self.app)
            self.assertFalse(removal.preview(d, self.bv)["can_remove"])
        self.activate(self.av)
        self.assertTrue(removal.preview(d, self.bv)["can_remove"])
