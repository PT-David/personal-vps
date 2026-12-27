"""Retention regressions using only local synthetic projects and disposable archives."""

import os
import unittest
import uuid
import weakref
from copy import deepcopy
from unittest.mock import patch

import common
import editor
import publish
import test_editor
import test_modes
from common import Refused, atomic, file_json


@unittest.skipUnless(test_modes.CORE, "requires verified core")
class History(unittest.TestCase):
    setUp = test_editor.Publication.setUp
    add_nodes = test_modes.Cases.add_nodes
    files = test_editor.Publication.files

    def start(self):
        publish.enroll_many(self.folder, self.choices, True)
        self.fast = [mid for mid in self.paths if mid != self.vl]
        self.versions = self.folder / "versions"
        self.backups = self.folder / "backups"
        return publish.state(self.folder)["active"]

    def step(self, i, mids=None):
        self.p["rules"][2]["domain"] = [f"full:v{i}.example"]
        diff = publish.plan(self.p, self.folder)
        return publish.update(self.p, self.folder, diff, mids or list(self.paths), True)

    def test_lagging_copy_keeps_both_full_revisions_after_long_run(self):
        old = self.start()
        held = self.step(1)["version"]
        recent = [self.step(i, self.fast)["version"] for i in range(2, 14)]
        before = self.files()
        self.assertEqual((len(list(self.versions.iterdir())), len(list(self.backups.iterdir()))), (14, 27))
        import history

        plan = history.preview(self.folder)
        self.assertEqual(
            (plan["versions"], plan["backups"], plan["keep"], plan["enabled"]), (14, 27, 10, False)
        )
        self.assertEqual((plan["drop_versions"], plan["drop_backups"]), (2, 24))
        self.assertGreater(plan["free"], 0)
        self.assertRaises(Refused, history.cleanup, self.folder, plan)
        self.assertEqual(len(list(self.versions.iterdir())), 14)
        self.assertEqual(history.cleanup(self.folder, plan, True)["freed"], plan["free"])
        self.assertEqual({p.name for p in self.versions.iterdir()}, {old, held, *recent[-10:]})
        self.assertEqual(self.files(), before)
        self.assertEqual(len(list(self.backups.iterdir())), 3)
        self.assertEqual(history.cleanup(self.folder, history.preview(self.folder), True)["freed"], 0)
        for key in (old, held):
            self.assertEqual(len(publish.revision(self.folder, key)[2]["files"]), 3)
        self.assertTrue(publish.apply(self.folder, self.vl, True, True))
        self.assertEqual(self.files()[self.vl], self.original[self.vl])
        self.assertTrue(publish.apply(self.folder, self.vl, True))
        self.assertTrue(all(a["status"] == "bound" for a in publish.scan(self.folder).values()))
        for key in self.paths:
            prior = self.files()
            self.assertTrue(publish.apply(self.folder, key, True, True))
            self.assertNotEqual(prior[key], self.files()[key])
            self.assertTrue(all(prior[m] == self.files()[m] for m in self.paths if m != key))
        physical = self.files()
        self.assertEqual(publish.rollback(self.folder)["rules"][2]["domain"], ["full:v12.example"])
        self.assertEqual(self.files(), physical)

    def test_explicit_opt_in_then_success_only(self):
        self.start()
        self.step(1)
        self.step(2)
        import history

        plan = history.preview(self.folder, 2)
        self.assertRaises(Refused, history.configure, self.folder, plan, True)
        self.assertIsNone(history.after_publish(self.folder, self.step(3)))
        self.assertEqual(history.preview(self.folder)["versions"], 4)
        self.assertRaises(Refused, history.configure, self.folder, plan, True, True)
        history.configure(self.folder, history.preview(self.folder, 2), True, True)
        self.assertEqual(history.preview(self.folder)["versions"], 4)
        d = editor.Draft(self.folder)
        same = publish.update(self.p, self.folder, publish.plan(self.p, self.folder), [], True)
        self.assertFalse(same["published"])
        self.assertIsNone(history.after_publish(self.folder, same))
        self.assertEqual(history.preview(self.folder)["versions"], 4)
        p = deepcopy(d.p)
        p["rules"][2]["domain"] = ["full:changed.example"]
        d.change(p)
        result = publish.update(p, self.folder, publish.plan(p, self.folder), list(self.paths), True)
        self.assertIn("warning", history.after_publish(self.folder, result))
        self.assertEqual(history.preview(self.folder)["versions"], 5)
        d.after_publish()
        cleaned = history.after_publish(self.folder, result)
        self.assertGreater(cleaned["freed"], 0)
        self.assertEqual(history.preview(self.folder)["versions"], 2)
        self.assertEqual(history.preview(self.folder)["backups"], 3)
        history.disable(self.folder)
        self.assertIsNone(history.after_publish(self.folder, self.step(4)))
        self.assertEqual(history.preview(self.folder)["versions"], 3)

    def test_draft_and_time_order_protect_extra_versions(self):
        import history

        base = self.start()
        d = editor.Draft(self.folder)
        edited = deepcopy(d.p)
        edited["rules"][2]["domain"] = ["full:unsaved.example"]
        d.change(edited)
        draft = (self.folder / "draft.json").read_bytes()
        others = [self.step(i)["version"] for i in range(1, 6)]
        # Older releases only specified whole UTC seconds. Ties at the boundary must survive together.
        for key, second in zip([base, *others], [0, 4, 4, 1, 2, 5]):
            path = self.versions / key / "manifest.json"
            m = file_json(path)
            m["utc"] = f"2024-01-01T00:00:0{second}+00:00"
            atomic(path, m)
        plan = history.preview(self.folder, 2)
        history.cleanup(self.folder, plan, True)
        self.assertEqual(
            {p.name for p in self.versions.iterdir()}, {base, others[0], others[1], others[3], others[4]}
        )
        self.assertEqual((self.folder / "draft.json").read_bytes(), draft)
        re = editor.Draft(self.folder)
        self.assertTrue(re.warning)
        re.recover()
        self.assertEqual(re.p, edited)

    def test_recheck_damage_unknown_links_stale_preview(self):
        import history

        first = self.start()
        self.step(1)
        self.step(2)
        self.step(3)
        old = self.versions / first
        expected = self.files()
        keep = self.backups / "notes.txt"
        keep.write_text("foreign")
        foreign = self.backups / (uuid.uuid4().hex + ".json")
        atomic(foreign, dict(unrelated=True))
        # Even an identical export is not an owned backup unless its name matches our UUID4 writer.
        unknown = self.backups / ("0" * 32 + ".json")
        unknown.write_bytes(self.original[self.vl])
        outsider = self.versions / "other"
        outsider.mkdir()
        (outsider / "notes").write_text("foreign")
        plan = history.preview(self.folder, 1)
        self.assertGreater(plan["free"], 0)
        for path, wrong in [
            (self.folder / "current.json", dict(active=first, previous="unknown")),
            (self.folder / "managed.json", {self.vl: dict(backup="../../other")}),
            (
                self.folder / "draft.json",
                dict(base=uuid.uuid4().hex, project=self.p, undo=None, utc=publish.now()),
            ),
            (old / "manifest.json", dict(file_json(old / "manifest.json"), utc="bad")),
            (old / "import" / (self.vl + ".json"), dict(damaged=True)),
            (self.folder / "pending.json", {}),
            (old / "unknown.txt", {}),
        ]:
            original = path.read_bytes() if path.exists() else None
            atomic(path, wrong)
            with self.subTest(name=path.name):
                self.assertRaises(Refused, history.cleanup, self.folder, plan, True)
                self.assertTrue(old.is_dir())
                self.assertEqual(len(list(self.backups.glob("*.json"))), 11)
            if original is None:
                path.unlink()
            else:
                common.atomic_bytes(path, original)
        plan = history.preview(self.folder, 1)
        hard = self.root / "linked"
        os.link(old / "project.json", hard)
        try:
            self.assertRaises(Refused, history.cleanup, self.folder, plan, True)
            self.assertEqual(hard.read_bytes(), (old / "project.json").read_bytes())
        finally:
            hard.unlink()
        link = self.versions / "foreign-link"
        try:
            link.symlink_to(self.root, target_is_directory=True)
        except OSError:
            pass  # Windows junction exercised separately without requiring Developer Mode.
        else:
            self.assertRaises(Refused, history.preview, self.folder)
            link.unlink()
        plan = history.preview(self.folder, 1)
        publish.unbind(self.folder, [self.vl], True)
        self.assertRaises(Refused, history.cleanup, self.folder, plan, True)
        self.assertTrue(old.is_dir())
        with common.transaction(self.folder):
            self.assertRaises(Refused, history.preview, self.folder)
        history.cleanup(self.folder, history.preview(self.folder, 1), True)
        self.assertEqual(keep.read_text(), "foreign")
        self.assertEqual(file_json(foreign), dict(unrelated=True))
        self.assertEqual(unknown.read_bytes(), self.original[self.vl])
        self.assertEqual((outsider / "notes").read_text(), "foreign")
        self.assertEqual(self.files(), expected)

    def test_failed_cleanup_cannot_undo_publication(self):
        import history

        self.start()
        self.step(1)
        history.configure(self.folder, history.preview(self.folder, 1), True, True)
        result = self.step(2)
        physical = self.files()
        v = publish.state(self.folder)
        original = common.Path.unlink

        def fail(path, *args, **kwargs):
            if path.parent == self.backups:
                raise PermissionError("private data in error")
            return original(path, *args, **kwargs)

        with patch.object(common.Path, "unlink", fail):
            outcome = history.after_publish(self.folder, result)
        self.assertTrue(outcome["warning"])
        self.assertNotIn("private data", outcome["warning"])
        self.assertEqual(self.files(), physical)
        self.assertEqual(publish.state(self.folder), v)
        self.assertTrue(all(i["status"] == "bound" for i in publish.scan(self.folder).values()))

    def test_new_preferences_require_preview_and_approval_in_settings(self):
        import time

        import gui
        import history

        self.start()
        self.step(1)
        self.step(2)
        root = gui.tk.Tk()
        app = gui.App(root, self.folder, auto=False)
        self.addCleanup(app.close)

        def idle():
            until = time.monotonic() + 25
            while time.monotonic() < until:
                root.update()
                if not app.busy:
                    break
                time.sleep(0.025)
            self.assertFalse(app.busy)
            self.assertFalse(app.error)

        app.tabs.select(3)
        idle()
        self.assertTrue(hasattr(app, "archive"), "settings provide no storage preview")
        app.archive.open()
        idle()
        win = root.grab_current()
        win.limit.set("2")
        root.update()
        self.assertTrue(win.accept.instate(["disabled"]))
        win.preview_btn.invoke()
        idle()
        self.assertEqual(win.plan["drop_versions"], 1)
        self.assertFalse(history.preferences(self.folder)["enabled"])
        with patch.object(
            history, "transaction", side_effect=AssertionError("Background must not take write lock")
        ):
            display = history.summary(self.folder)
        self.assertEqual(display["versions"], 3)
        self.assertNotIn("token", display)
        self.assertRaises(Refused, history.cleanup, self.folder, display, True)
        controls = [weakref.ref(v) for v in (win.limit, win.summary, win.detail)]
        win.auto_btn.invoke()
        idle()
        self.assertTrue(all(f() is None for f in controls), "closed history retained Tk variables")
        self.assertTrue(history.preferences(self.folder)["enabled"])
        self.assertEqual(len(list(self.versions.iterdir())), 3)
        self.assertFalse(root.grab_current())
        # Regular publish cleans up once, only after the draft has been handled.
        new = deepcopy(app.p)
        new["rules"][2]["domain"] = ["full:revised.example"]
        app.commit(new, "synthetic change")
        app.generate()
        idle()
        root.grab_current().accept.invoke()
        idle()
        self.assertFalse(app.draft.dirty)
        self.assertFalse((self.folder / "draft.json").exists())
        self.assertEqual(len(list(self.versions.iterdir())), 2)
        self.assertTrue(all(r["status"] == "bound" for r in publish.scan(self.folder).values()))

    @unittest.skipUnless(os.name == "nt", "Windows junction")
    def test_directory_junction_refused(self):
        import subprocess

        import history

        self.start()
        link = self.versions / "junction"
        subprocess.run(
            ["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(self.root)],
            check=True,
            capture_output=True,
        )
        try:
            self.assertRaises(Refused, history.preview, self.folder)
            self.assertTrue(self.path.exists())
        finally:
            link.rmdir()
