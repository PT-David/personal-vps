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
        same = publish.update(self.p, self.folder, publish.plan(self.p, self.folder), [], True)
        self.assertFalse(same["published"])
        self.assertIsNone(history.after_publish(self.folder, same))
        self.assertEqual(history.preview(self.folder)["versions"], 4)
        # Emulate the existing v3 client between its independent publish and draft completion hooks.
        p = editor.prepare(deepcopy(self.p))
        p["rules"][2]["domain"] = ["full:changed.example"]
        atomic(
            self.folder / "draft.json",
            dict(base=publish.state(self.folder)["active"], project=p, utc=publish.now(), undo=None),
        )
        d = editor.Draft(self.folder)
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

    def _assert_service(self, expected, state):
        self.assertEqual(publish.state(self.folder), state)
        self.assertEqual(self.files(), expected)
        self.assertTrue(all(v["status"] == "bound" for v in publish.scan(self.folder).values()))
        for version in state.values():
            self.assertEqual(len(publish.revision(self.folder, version)[2]["files"]), 3)

    def _fault(self, step, auto, at):
        import history

        old = publish.state(self.folder)["previous"]
        result = self.step(step)
        before, state = self.files(), publish.state(self.folder)
        plan = history.preview(self.folder, 1)
        self.assertEqual(plan["drop_versions"], 1)
        action = "rmdir" if isinstance(at, str) else "unlink"
        method = getattr(common.Path, action)
        count = 0

        def fail(path, *args, **kwargs):
            nonlocal count
            if self.folder in path.parents and (
                self.versions in path.parents or self.folder / "cleanup" in (path, *path.parents)
            ):
                if action == "unlink" and path.suffix == ".json":
                    count += 1
                if (action == "unlink" and count == at) or (action == "rmdir" and path.name == at):
                    raise PermissionError("private test fixture")
            return method(path, *args, **kwargs)

        with patch.object(common.Path, action, fail):
            if auto:
                message = history.after_publish(self.folder, result)["warning"]
            else:
                with self.assertRaises(Refused) as e:
                    history.cleanup(self.folder, plan, True)
                message = str(e.exception)
        self.assertNotIn("private test fixture", message)
        self._assert_service(before, state)
        retry = history.preview(self.folder, 1)
        self.assertTrue(retry["pending_cleanup"])
        self.assertTrue(history.summary(self.folder)["pending_cleanup"])
        self.assertFalse((self.versions / old).exists())
        self.assertEqual(retry["versions"], 2)
        self.assertRaises(Refused, history.cleanup, self.folder, plan, True)
        return result, retry

    def test_retry_partial_deletes(self):
        import history

        self.start()
        self.step(1)
        step = 1
        for auto in (False, True):
            history.configure(self.folder, history.preview(self.folder, 1), auto, True)
            for at in (2, 4, "import", "cleanup"):
                with self.subTest(auto=auto, at=at):
                    step += 1
                    result, plan = self._fault(step, auto, at)
                    before, state = self.files(), publish.state(self.folder)
                    if at == "cleanup":
                        self.assertEqual(plan["free"], 0)
                    cleaned = (
                        history.after_publish(self.folder, result)
                        if auto
                        else history.cleanup(self.folder, plan, True)
                    )
                    self.assertEqual(cleaned["freed"], plan["free"])
                    self.assertFalse((self.folder / "cleanup").exists())
                    self.assertFalse((self.folder / "cleanup.json").exists())
                    again = history.preview(self.folder, 1)
                    self.assertFalse(again["pending_cleanup"])
                    self.assertEqual(
                        history.cleanup(self.folder, again, True), dict(versions=0, backups=0, freed=0)
                    )
                    self._assert_service(before, state)
        before = self.files()
        self.assertTrue(publish.apply(self.folder, self.vl, True, True))
        self.assertNotEqual(before[self.vl], self.files()[self.vl])
        self.assertTrue(publish.apply(self.folder, self.vl, True))
        self.assertEqual(before, self.files())
        self.assertTrue(publish.rollback(self.folder))
        self.assertEqual(before, self.files())

    def test_pending_ownership_and_references(self):
        import history

        old = self.start()
        self.step(1)
        self._fault(2, False, 2)
        stage = self.folder / "cleanup"
        ticket = self.folder / "cleanup.json"
        keep = (stage / "project.json").read_bytes()
        state = publish.state(self.folder)
        managed = publish.managed(self.folder)
        for name, value in [
            ("pending.json", {}),
            ("current.json", dict(state, previous=old)),
            ("managed.json", {**managed, self.vl: dict(managed[self.vl], old_version=old)}),
            ("draft.json", dict(base=old, project=self.p, undo=None, utc=publish.now())),
            ("cleanup.json", dict(file_json(ticket), version="../external")),
            ("cleanup/unknown.json", {}),
            ("cleanup/import/extra.json", {}),
        ]:
            with self.subTest(name=name):
                plan = history.preview(self.folder, 1)
                path = self.folder / name
                original = path.read_bytes() if path.exists() else None
                atomic(path, value)
                self.assertRaises(Refused, history.preview, self.folder, 1)
                self.assertRaises(Refused, history.cleanup, self.folder, plan, True)
                self.assertEqual((stage / "project.json").read_bytes(), keep)
                if original is None:
                    path.unlink()
                else:
                    common.atomic_bytes(path, original)
        link = self.root / "held"
        os.link(stage / "project.json", link)
        self.assertRaises(Refused, history.preview, self.folder)
        link.unlink()
        with (stage / "project.json").open("wb") as file:
            file.write(b"{}")
        self.assertRaises(Refused, history.preview, self.folder)
        with (stage / "project.json").open("wb") as file:
            file.write(keep)
        original = self.folder / "held-stage"
        stage.rename(original)
        try:
            stage.symlink_to(original, target_is_directory=True)
        except OSError:
            pass
        else:
            self.assertRaises(Refused, history.preview, self.folder)
            self.assertTrue(stage.is_symlink())
            stage.unlink()
        finally:
            original.rename(stage)
        ticket.rename(self.folder / "held-ticket")
        self.assertRaises(Refused, history.preview, self.folder)
        (self.folder / "held-ticket").rename(ticket)
        self.assertTrue(history.cleanup(self.folder, history.preview(self.folder), True)["freed"])

    def test_process_exit_and_reopen(self):
        """Force the writer to exit without running its exception handler or context cleanup."""
        import subprocess
        import sys

        import history

        worker = """
import os,sys
from pathlib import Path
import history

folder, fault = Path(sys.argv[1]), sys.argv[2]
stage = folder / history.STAGE
rename,unlink,rmdir = Path.rename,Path.unlink,Path.rmdir

def move(path, to):
    if to==stage and fault=="prepared":
        os._exit(73)
    result=rename(path,to)
    if to==stage and fault=="moved":
        os._exit(73)
    return result

def remove(path,*a,**kw):
    result=unlink(path,*a,**kw)
    if stage in path.parents and fault=="partial":
        os._exit(73)
    return result

def finish(path):
    result=rmdir(path)
    if path==stage and fault=="empty":
        os._exit(73)
    return result

Path.rename,Path.unlink,Path.rmdir=move,remove,finish
history.cleanup(folder,history.preview(folder,1),True)
"""
        self.start()
        self.step(1)
        for step, fault in enumerate(("prepared", "moved", "partial", "empty"), 2):
            with self.subTest(fault=fault):
                self.step(step)
                state, before = publish.state(self.folder), self.files()
                run = subprocess.run(
                    [sys.executable, "-B", "-c", worker, str(self.folder), fault],
                    cwd=common.Path(__file__).parent,
                    timeout=30,
                )
                self.assertEqual(run.returncode, 73)
                self.assertTrue((self.folder / "cleanup.json").is_file())
                self._assert_service(before, state)
                plan = history.preview(self.folder, 1)
                self.assertTrue(plan["pending_cleanup"])
                if fault == "prepared":
                    # The source still exists. A more conservative choice must keep it.
                    plan = history.preview(self.folder, 10)
                    self.assertEqual(history.cleanup(self.folder, plan, True)["freed"], 0)
                    self.assertEqual(history.preview(self.folder, 1)["versions"], 3)
                    plan = history.preview(self.folder, 1)
                history.cleanup(self.folder, plan, True)
                self.assertEqual(history.preview(self.folder, 1)["free"], 0)
                self.assertFalse((self.folder / "cleanup.json").exists())
                self.assertFalse((self.folder / "cleanup").exists())
                self._assert_service(before, state)

    def test_next_publication_retries(self):
        import history

        self.start()
        self.step(1)
        history.configure(self.folder, history.preview(self.folder, 1), True, True)
        self._fault(2, True, 4)
        self.assertIsNone(history.after_publish(self.folder, {"published": False}))
        self.assertTrue(history.preview(self.folder)["pending_cleanup"])
        result = self.step(3)
        before, state = self.files(), publish.state(self.folder)
        cleaned = history.after_publish(self.folder, result)
        self.assertEqual(cleaned["versions"], 2)
        self._assert_service(before, state)
        self.assertEqual(history.preview(self.folder)["free"], 0)
        self.assertFalse(history.preview(self.folder)["pending_cleanup"])

    def test_unclaimed_and_busy_locks(self):
        import history

        self.start()
        lock = self.folder / "publishing.lock"
        for data in [b"", b"unknown lock", b"archive-cleanup-v1 0 1\\n"]:
            lock.write_bytes(data)
            self.assertRaises(Refused, history.preview, self.folder)
            self.assertEqual(lock.read_bytes(), data)
            lock.unlink()
        with common.transaction(self.folder, archive=True):
            self.assertRaises(Refused, history.preview, self.folder)
            with self.assertRaises(Refused), common.transaction(self.folder):
                self.fail("writer was not locked")
        external = self.root / "user-note"
        external.write_text("untouched")
        try:
            lock.symlink_to(external)
        except OSError:
            pass
        else:
            self.assertRaises(Refused, history.preview, self.folder)
            self.assertTrue(lock.is_symlink())
            lock.unlink()
        stage = self.folder / history.STAGE
        stage.mkdir()
        (stage / "notes").write_text("untouched")
        self.assertRaises(Refused, history.preview, self.folder)
        self.assertEqual((stage / "notes").read_text(), "untouched")
        self.assertEqual(external.read_text(), "untouched")

    def test_empty_retry_in_settings(self):
        import time

        import gui
        import history

        self.start()
        self.step(1)
        self._fault(2, False, "cleanup")
        root = gui.tk.Tk()
        app = gui.App(root, self.folder, auto=False)
        self.addCleanup(app.close)

        def drain():
            end = time.monotonic() + 20
            while time.monotonic() < end:
                root.update()
                if not app.busy:
                    return
                time.sleep(0.02)
            self.fail("settings did not finish")

        app.tabs.select(3)
        drain()
        app.archive.open()
        drain()
        win = root.grab_current()
        self.assertEqual(win.plan["free"], 0)
        self.assertIn("中断", win.detail.get())
        self.assertTrue(win.accept.instate(["!disabled"]))
        win.accept.invoke()
        root.grab_current().actions.children["cancel"].invoke()
        drain()
        self.assertTrue(history.preview(self.folder)["pending_cleanup"])
        win.accept.invoke()
        root.grab_current().accept.invoke()
        drain()
        self.assertFalse(history.preview(self.folder)["pending_cleanup"])
        self.assertFalse(app.error)

    def test_legacy_partial_guidance(self):
        import history

        old = self.start()
        self.step(1)
        self.step(2)
        root = self.versions / old
        path = root / "import" / (self.vl + ".json")
        content = path.read_bytes()
        path.unlink()
        for attempt in (history.summary, history.preview):
            with self.assertRaisesRegex(Refused, "F1") as err:
                attempt(self.folder)
            self.assertIn(old, str(err.exception))
            self.assertTrue((root / "project.json").is_file())
            self.assertFalse((self.folder / "cleanup.json").exists())
        path.write_bytes(content)
        for name in ("manifest.json", "project.json"):
            existing = root / name
            saved = existing.read_bytes()
            existing.unlink()
            with self.assertRaisesRegex(Refused, "F1"):
                history.preview(self.folder, 1)
            existing.write_bytes(saved)
        self.assertEqual(history.preview(self.folder, 1)["drop_versions"], 1)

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
