"""Synthetic archives with verified manifests only. No real nodes, client profiles or network."""

import gc
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import books
import history
import policy
import publish
from common import Refused, atomic, digest


class ArchiveScope(unittest.TestCase):
    def setUp(self):
        # Both archive suites create standalone Tk roots, without gui.App.
        # Run after destroy and all later cleanups on Tk's owning thread.
        self.addCleanup(gc.collect)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Windows TEMP may use an 8.3 spelling. Start with the canonical fixture
        # root, then let the production checks reject any links below it.
        root = Path(tmp.name).resolve(strict=True)
        self.folder = root / "workbench"
        self.versions = self.folder / "versions"
        self.backups = self.folder / "backups"
        self.backups.mkdir(parents=True)
        self.data = str(root / "synthetic")
        self.a, self.b, self.c = (uuid.uuid4().hex for _ in range(3))
        self.config = {"synthetic": True}
        self.original = self.version(self.b)
        self.mixed = self.version(self.a, self.b)
        self.other = self.version(self.a)
        self.previous = self.version(self.b)
        self.active = self.version(self.a, self.c)
        atomic(self.folder / "current.json", dict(active=self.active, previous=self.previous))
        atomic(self.folder / "managed.json", {})
        history.configure(self.folder, history.preview(self.folder, 2), True, True)

    def version(self, *keys):
        name = publish.uid()
        root = self.versions / name
        (root / "import").mkdir(parents=True)
        project = policy.project()
        project.update(location=dict(root=self.data, data=self.data, core=self.data))
        for mid in keys:
            project["modes"][mid] = dict(name="A" if mid == self.a else "同名", selected={})
            atomic(root / "import" / (mid + ".json"), self.config)
        atomic(root / "project.json", project)
        atomic(
            root / "manifest.json",
            dict(
                utc=f"2001-01-01T00:00:{len(list(self.versions.iterdir())):02d}+00:00",
                files={k: digest(self.config) for k in keys},
                project=digest(project),
                rules=books.fingerprint(project),
            ),
        )
        return name

    def backup(self, mid, version):
        bid = publish.uid()
        path = self.backups / (bid + ".json")
        atomic(path, self.config)
        row = dict(
            version=version,
            old_version=version,
            backup=bid,
            id=mid,
            file=str(uuid.uuid4()) + ".json",
            data=self.data,
            hash=digest(self.config),
            old_hash=digest(self.config),
        )
        records = {mid: row}
        atomic(self.folder / "managed.json", records)
        history.record_backups(self.folder, records)
        history.record_backups(self.folder, records)
        return path

    def scope(self, mid=None):
        return history.preview(self.folder, 2, mid=mid or self.b)

    def test_removed_mode_identical_name_content_and_mixed_versions(self):
        b = self.backup(self.b, self.original)
        self.assertEqual(self.scope()["drop_backups"], 0)
        self.assertEqual(self.scope()["drop_versions"], 0)
        a = self.backup(self.a, self.other)
        atomic(self.folder / "managed.json", {})
        unknown = self.backups / (publish.uid() + ".json")
        atomic(unknown, self.config)
        state = {k: (self.folder / k).read_bytes() for k in ["current.json", "managed.json", history.PREF]}
        p = self.scope()
        self.assertEqual((p["drop_versions"], p["drop_backups"]), (1, 1))
        self.assertEqual(p["mixed"], 1)
        self.assertTrue(p["previous"])
        self.assertIn("已移除", p["choices"][self.b])
        self.assertNotEqual(p["choices"][self.b], p["choices"][self.c])
        self.assertIn("上一版", history.related(self.folder, self.b))
        self.assertRaises(Refused, history.configure, self.folder, p, False, True)
        self.assertRaises(Refused, history.cleanup, self.folder, p)
        self.assertTrue(b.exists())
        r = history.cleanup(self.folder, p, True)
        self.assertEqual((r["versions"], r["backups"]), (1, 1))
        self.assertFalse(b.exists())
        self.assertTrue(a.exists() and unknown.exists())
        global_plan = history.preview(self.folder, 2)
        self.assertEqual(global_plan["drop_backups"], 1)
        self.assertEqual(global_plan["unknown"], 1)
        self.assertEqual(
            {v.name for v in self.versions.iterdir()}, {self.other, self.mixed, self.active, self.previous}
        )
        publish.revision(self.folder, self.previous)
        self.assertEqual(state, {k: (self.folder / k).read_bytes() for k in state})
        self.assertEqual(history.cleanup(self.folder, self.scope(), True)["freed"], 0)

    def test_in_use_partial_retry_and_other_scope_refusal(self):
        plan = self.scope()
        unlink = Path.unlink

        def held(path, *args, **kwargs):
            if path == self.folder / history.STAGE / "project.json":
                raise PermissionError("synthetic private data")
            return unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", held):
            with self.assertRaisesRegex(Refused, "占用"):
                history.cleanup(self.folder, plan, True)
        self.assertRaises(Refused, self.scope, self.a)
        self.assertRaises(Refused, history.cleanup, self.folder, plan, True)
        retry = self.scope()
        self.assertTrue(retry["pending_cleanup"])
        self.assertEqual(history.cleanup(self.folder, retry, True)["versions"], 1)
        self.assertFalse(self.scope()["pending_cleanup"])
        self.assertTrue((self.versions / self.other).exists())

    def test_stale_pending_unknown_and_modified_receipt(self):
        b = self.backup(self.b, self.original)
        atomic(self.folder / "managed.json", {})
        p = self.scope()
        atomic(self.folder / "pending.json", {})
        self.assertRaises(Refused, history.cleanup, self.folder, p, True)
        (self.folder / "pending.json").unlink()
        atomic(b, self.config)
        self.assertRaises(Refused, history.cleanup, self.folder, p, True)
        self.assertEqual(self.scope()["drop_backups"], 0)
        bad = self.versions / self.original / "import" / "unowned"
        bad.write_text("retain")
        self.assertRaises(Refused, self.scope)
        self.assertEqual(bad.read_text(), "retain")

    def test_stable_ids_control_the_modal_and_cancel(self):
        import tkinter as tk
        from types import SimpleNamespace

        import archive_ui
        import widgets

        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.geometry("910x590")
        widgets.theme(root)
        done = []
        app = SimpleNamespace(root=root, folder=self.folder, later=lambda title, fn, cb, *a: cb(fn()))
        bar = SimpleNamespace(app=app, completed=done.append)
        current = history.preview(self.folder)
        win = archive_ui.HistoryDialog(bar, current)
        win.toggle.invoke()
        win.scope.set(current["choices"][self.b])
        self.assertTrue(win.accept.instate(["disabled"]))
        win.preview_btn.invoke()
        root.update()
        self.assertEqual(win.plan["mid"], self.b)
        self.assertIn("混合", win.notes.get())
        self.assertTrue(win.auto_btn.instate(["disabled"]))
        self.assertFalse(win.accept.instate(["disabled"]))
        before = (self.folder / history.PREF).read_bytes()
        win.accept.invoke()
        root.grab_current().destroy()
        self.assertTrue((self.versions / self.original).is_dir())
        win.accept.invoke()
        root.grab_current().accept.invoke()
        root.update()
        self.assertEqual(root.grab_current().winfo_name(), "history_result")
        self.assertEqual(len(done), 1)
        self.assertTrue((self.versions / self.other).is_dir())
        self.assertFalse((self.versions / self.original).exists())
        self.assertEqual((self.folder / history.PREF).read_bytes(), before)

    def test_draft_base_and_unrelated_rule_set_protect_a_single_mode(self):
        import copy

        from common import file_json

        draft = file_json(self.versions / self.original / "project.json")
        atomic(
            self.folder / "draft.json", dict(base=self.original, project=draft, undo=None, utc=publish.now())
        )
        self.assertEqual(self.scope()["drop_versions"], 0)
        self.assertTrue(self.scope()["draft_source"])
        (self.folder / "draft.json").unlink()
        project = books.upgrade(policy.project(), self.folder)
        project["location"] = draft["location"]
        sid = next(iter(project["rule_sets"]))
        project["nodes"] = {tag: dict(exit=tag) for tag in policy.EXITS}
        project["modes"] = {self.b: dict(name="同名", selected={k: k for k in policy.EXITS}, rule_set=sid)}
        project["rule_sets"][uuid.uuid4().hex] = copy.deepcopy(project["rule_sets"][sid])
        base = self.versions / self.original
        manifest = file_json(base / "manifest.json")
        atomic(base / "project.json", project)
        atomic(
            base / "manifest.json", dict(manifest, project=digest(project), rules=books.fingerprint(project))
        )
        plan = self.scope()
        self.assertEqual((plan["drop_versions"], plan["mixed"]), (0, 2))
        history.cleanup(self.folder, plan, True)
        self.assertTrue(base.is_dir())

    def test_v4_last_mode_removed_empty_revision_can_age_out(self):
        from common import file_json

        project = books.upgrade(policy.project(), self.folder)
        project["location"] = file_json(self.versions / self.original / "project.json")["location"]
        base = self.versions / self.original
        (base / "import" / (self.b + ".json")).unlink()
        atomic(base / "project.json", project)
        manifest = file_json(base / "manifest.json")
        atomic(
            base / "manifest.json",
            dict(manifest, files={}, project=digest(project), rules=books.fingerprint(project)),
        )
        self.assertEqual(self.scope()["drop_versions"], 0)
        global_plan = history.preview(self.folder, 2)
        history.cleanup(self.folder, global_plan, True)
        self.assertFalse(base.exists())
        publish.revision(self.folder, self.previous)

    def test_partial_backup_failure_rechecks_before_retry(self):
        b = self.backup(self.b, self.original)
        publish.unbind(self.folder, [self.b], True)
        plan = self.scope()
        unlink = Path.unlink

        def held(path, *args, **kwargs):
            if path == b:
                raise PermissionError("synthetic private data")
            return unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", held):
            with self.assertRaisesRegex(Refused, "占用"):
                history.cleanup(self.folder, plan, True)
        self.assertTrue(b.exists() and (self.versions / self.original).exists())
        result = history.cleanup(self.folder, self.scope(), True)
        self.assertEqual((result["backups"], result["versions"]), (1, 1))
        self.assertFalse(b.exists())

    def test_altered_backup_never_regains_authority_by_equal_content(self):
        b = self.backup(self.b, self.original)
        publish.unbind(self.folder, [self.b], True)
        atomic(b, self.config)
        self.assertEqual(self.scope()["drop_backups"], 0)
        plan = history.preview(self.folder)
        self.assertEqual(plan["drop_backups"], 0)
        history.cleanup(self.folder, plan, True)
        self.assertTrue(b.exists())

    def test_automatic_cleanup_cannot_identify_a_backup_just_by_content(self):
        stray = self.backups / (publish.uid() + ".json")
        atomic(stray, self.config)
        pref = (self.folder / history.PREF).read_bytes()
        p = history.preview(self.folder)
        self.assertEqual((p["unknown"], p["drop_backups"]), (1, 0))
        result = history.after_publish(self.folder, dict(published=True, version=self.active))
        self.assertEqual(result["backups"], 0)
        self.assertEqual((self.folder / history.PREF).read_bytes(), pref)
        self.assertTrue(stray.is_file())

    def test_unsafe_owner_records_block_cleanup_but_not_unbinding(self):
        import os

        b = self.backup(self.b, self.original)
        proof = self.folder / history.OWNERS
        foreign = self.folder.parent / "other"
        os.link(proof, foreign)
        before = foreign.read_bytes()
        self.assertRaises(Refused, history.preview, self.folder)
        publish.unbind(self.folder, [self.b], True)
        self.assertFalse(publish.managed(self.folder))
        self.assertTrue(b.exists())
        self.assertEqual(before, foreign.read_bytes())

    def test_claims_and_labels_are_not_allocation_rights(self):
        old = self.scope()
        self.assertRaises(Refused, history.cleanup, self.folder, dict(old, mid=self.a), True)
        self.assertRaises(Refused, history.cleanup, self.folder, dict(old, mid=None), True)
        self.assertRaises(Refused, history.preview, self.folder, mid="..")
        self.assertRaises(Refused, history.preview, self.folder, mid="同名")
        self.assertTrue((self.versions / self.original).exists())
        self.assertTrue((self.versions / self.other).exists())

    def test_foreign_backup_is_not_parsed_even_if_name_matches(self):
        foreign = self.backups / (publish.uid() + ".json")
        foreign.write_bytes(b"unrecognized bytes")
        plan = self.scope()
        self.assertEqual(plan["unknown"], 1)
        history.cleanup(self.folder, plan, True)
        self.assertEqual(foreign.read_bytes(), b"unrecognized bytes")
