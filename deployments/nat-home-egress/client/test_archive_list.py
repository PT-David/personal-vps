"""Revision 4 archive selector. Disposable, synthetic manifests and local Tk."""

import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import archive_ui
import history
import publish
import test_archive_scope as fixtures
import widgets
from common import Refused, atomic, file_json


class ArchiveList(unittest.TestCase):
    setUp = fixtures.ArchiveScope.setUp
    version = fixtures.ArchiveScope.version
    backup = fixtures.ArchiveScope.backup

    def snapshot(self):
        return {p.relative_to(self.folder): p.read_bytes() for p in self.folder.rglob("*") if p.is_file()}

    def modal(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.geometry("940x630")
        widgets.theme(root)
        app = SimpleNamespace(root=root, folder=self.folder, later=lambda title, fn, cb, *a: cb(fn()))
        bar = SimpleNamespace(app=app, completed=lambda msg: None)
        win = archive_ui.HistoryDialog(bar, history.preview(self.folder))
        root.update()
        return win

    def test_filter_thirty_same_name_records_invalidates_preview_and_never_falls_back(self):
        past = [publish.uid() for _ in range(32)]
        for mid in past:
            self.version(mid)
        before = self.snapshot()
        win = self.modal()
        self.assertEqual(set(win.ids.values()), {None, self.a, self.c})
        self.assertIn("包含已移除组合的历史和混合版本", win.detail.get())
        self.assertEqual(win.toggle.cget("text"), "历史存档（33）")
        self.assertEqual(win.toggle.cget("style"), "Link.TButton")
        self.assertTrue(win.toggle.winfo_viewable())
        self.assertTrue(win.auto_btn.winfo_viewable())
        self.assertTrue(win.risk.winfo_viewable())
        self.assertIn("保护", win.notes.get())
        self.assertTrue(win.metrics.winfo_viewable())
        self.assertEqual(win.counts[3].cget("text"), archive_ui.amount(win.plan["free"]))
        win.toggle.invoke()
        win.update()
        self.assertFalse(win.metrics.winfo_viewable())
        self.assertTrue(win.prompt.winfo_viewable())
        self.assertEqual(len(win.ids), 33)
        self.assertEqual(win.toggle.cget("text"), "返回当前组合")
        self.assertFalse(win.auto_btn.winfo_viewable())
        self.assertFalse(win.risk.winfo_viewable())
        self.assertNotIn(self.a, win.ids.values())
        self.assertNotIn(self.c, win.ids.values())
        self.assertNotIn(None, win.ids.values())
        self.assertFalse(win.scope.get())
        self.assertTrue(win.accept.instate(["disabled"]))
        win.search.set(past[0][:8])
        self.assertEqual(list(win.ids.values()), [past[0]])
        win.picker.current(0)
        win.preview_btn.invoke()
        self.assertEqual(win.plan["mid"], past[0])
        self.assertEqual(win.plan["drop_versions"], 1)
        self.assertIn("已从", win.notes.get())
        win.update()
        self.assertTrue(win.metrics.winfo_viewable())
        self.assertFalse(win.prompt.winfo_viewable())
        self.assertEqual(win.counts[0].cget("text"), f"{win.plan['versions']} 个版本")
        win.search.set("没有")
        self.assertFalse(win.ids)
        self.assertIsNone(win.plan)
        self.assertTrue(win.preview_btn.instate(["disabled"]))
        win.toggle.invoke()
        self.assertFalse(win.scope.get())
        self.assertIsNone(win.plan)
        self.assertRaises(Refused, win.manual)
        self.assertEqual(set(win.ids.values()), {None, self.a, self.c})
        win.scope.set(archive_ui.ALL)
        win.preview_btn.invoke()
        self.assertIsNone(win.plan["mid"])
        win.accept.invoke()
        prompt = win.grab_current()
        self.assertTrue(
            any(
                "包含已移除组合的历史和混合版本" in str(child.cget("text"))
                for child in prompt.body.winfo_children()
                if child.winfo_class() == "TLabel"
            )
        )
        prompt.destroy()
        win.destroy()
        self.assertEqual(before, self.snapshot())

    def test_history_link_hidden_after_last_historical_record_is_gone(self):
        for _ in range(2):
            current = self.version(self.a, self.c)
            atomic(self.folder / "current.json", dict(active=current, previous=self.active))
            self.active = current
        history.after_publish(self.folder, dict(published=True, version=current))
        self.assertFalse(history.preview(self.folder)["removed"])
        before = self.snapshot()
        win = self.modal()
        self.assertEqual(set(win.ids.values()), {None, self.a, self.c})
        self.assertFalse(win.toggle.winfo_manager())
        self.assertFalse(win.finder.winfo_viewable())
        self.assertNotIn("已移除", win.detail.get())
        win.toggle.invoke()
        self.assertFalse(win.history_only)
        win.scope.set(win.catalog[self.a])
        win.update()
        self.assertFalse(win.auto_btn.winfo_viewable())
        self.assertTrue(win.accept.instate(["disabled"]))
        self.assertFalse(win.metrics.winfo_viewable())
        win.preview_btn.invoke()
        win.update()
        self.assertFalse(win.toggle.winfo_manager())
        self.assertTrue(win.notes.get())
        self.assertEqual(win.plan["mid"], self.a)
        self.assertTrue(win.auto_btn.instate(["disabled"]))
        win.destroy()
        self.assertEqual(before, self.snapshot())

    def test_reactivated_last_history_owner_requires_a_fresh_explicit_selection(self):
        win = self.modal()
        win.toggle.invoke()
        win.scope.set(win.catalog[self.b])
        current = self.version(self.a, self.b, self.c)
        atomic(self.folder / "current.json", dict(active=current, previous=self.active))
        before = self.snapshot()
        win.preview_btn.invoke()
        win.update()
        self.assertFalse(win.history_only)
        self.assertFalse(win.scope.get())
        self.assertFalse(win.toggle.winfo_viewable())
        self.assertFalse(win.finder.winfo_viewable())
        self.assertTrue(win.accept.instate(["disabled"]))
        self.assertTrue(win.auto_btn.instate(["disabled"]))
        self.assertIsNone(win.plan)
        self.assertIn(self.b, win.ids.values())
        self.assertEqual(before, self.snapshot())
        win.destroy()

    def test_draft_and_old_authority_occupy_different_lists(self):
        self.backup(self.b, self.original)
        draft = file_json(self.versions / self.active / "project.json")
        extra = publish.uid()
        draft["modes"][extra] = dict(name="仅临时保存", selected={})
        atomic(
            self.folder / "draft.json", dict(base=self.active, project=draft, undo=None, utc=publish.now())
        )
        win = self.modal()
        self.assertIn(extra, win.ids.values())
        self.assertIn("仅草稿", win.plan["choices"][extra])
        self.assertIn("旧绑定", win.plan["choices"][self.b])
        win.toggle.invoke()
        win.picker.current(0)
        win.preview_btn.invoke()
        self.assertTrue(win.accept.instate(["disabled"]))
        self.assertIn("旧绑定", win.notes.get())
        self.assertIn("不可", win.detail.get())
        win.destroy()

    def test_normal_publication_ages_out_names_but_keeps_old_authorities(self):
        self.backup(self.b, self.original)
        self.assertIn(self.b, history.preview(self.folder)["old_bindings"])
        old = [publish.uid() for _ in range(32)]
        for key in old:
            self.version(key)
        mixed = self.version(self.b, self.c)
        new = self.version(self.a, self.c)
        atomic(self.folder / "current.json", dict(active=new, previous=mixed))
        self.assertEqual(len(history.preview(self.folder)["removed"]), 33)
        result = history.after_publish(self.folder, dict(published=True, version=new))
        self.assertGreaterEqual(result["versions"], 32)
        current = history.preview(self.folder)
        self.assertEqual(current["removed"], [self.b])
        self.assertTrue((self.versions / self.original).exists())
        self.assertTrue((self.versions / mixed).exists())
        publish.unbind(self.folder, [self.b], True)
        self.assertNotIn(self.b, history.preview(self.folder)["old_bindings"])
        held = history.preview(self.folder, mid=self.b)
        self.assertTrue(held["previous"])
        self.assertTrue(held["mixed"])
        self.assertEqual(held["drop_versions"], 1)
        self.assertEqual(history.cleanup(self.folder, held, True)["versions"], 1)
        self.assertIn(self.b, history.preview(self.folder)["removed"])
        nxt = self.version(self.a, self.c)
        # The fixture normally derives timestamps from the directory count.
        # Cleanup reduced that count, so give the last publication a later date.
        manifest = self.versions / nxt / "manifest.json"
        atomic(manifest, dict(file_json(manifest), utc=publish.now()))
        atomic(self.folder / "current.json", dict(active=nxt, previous=new))
        history.after_publish(self.folder, dict(published=True, version=nxt))
        self.assertFalse(history.preview(self.folder)["removed"])
        self.assertRaises(Refused, history.preview, self.folder, mid=self.b)

    def test_interrupted_last_version_retains_search_entry_until_retry(self):
        old = publish.uid()
        self.version(old)
        new = self.version(self.a, self.c)
        later = self.version(self.a, self.c)
        atomic(self.folder / "current.json", dict(active=later, previous=new))
        plan = history.preview(self.folder, mid=old)
        unlink = Path.unlink

        def hold(path, *args, **kwargs):
            if path == self.folder / history.STAGE / "project.json":
                raise PermissionError()
            return unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", hold):
            self.assertRaises(Refused, history.cleanup, self.folder, plan, True)
        win = self.modal()
        self.assertIn(old, win.plan["removed"])
        label = win.plan["choices"][old]
        self.assertIn("待续", label)
        win.toggle.invoke()
        win.scope.set(label)
        win.preview_btn.invoke()
        self.assertTrue(win.plan["pending_cleanup"])
        self.assertFalse(win.accept.instate(["disabled"]))
        self.assertIn("中断", win.detail.get())
        self.assertIn("自动消失", history.cleanup(self.folder, win.plan, True)["remaining"])
        win.destroy()
        self.assertNotIn(old, history.preview(self.folder)["choices"])

    def test_delayed_full_preview_never_overrides_a_new_choice(self):
        win = self.modal()
        requests = []
        win.app.later = lambda title, fn, callback, *_: requests.append((fn(), callback))
        win.preview_btn.invoke()
        win.toggle.invoke()
        win.toggle.invoke()
        win.scope.set(next(k for k, m in win.ids.items() if m == self.a))
        for plan, callback in requests:
            callback(plan)
        self.assertEqual(win.ids[win.scope.get()], self.a)
        self.assertTrue(win.accept.instate(["disabled"]))
        self.assertIsNone(win.plan)
        win.destroy()

    def test_historical_filter_does_not_widen_after_other_window_has_deleted_last_version(self):
        mid = publish.uid()
        self.version(mid)
        self.version(self.a)
        self.version(self.a)
        win = self.modal()
        win.toggle.invoke()
        win.scope.set(next(k for k, m in win.ids.items() if m == mid))
        win.preview_btn.invoke()
        self.assertEqual(win.plan["mid"], mid)
        history.cleanup(self.folder, win.plan, True)
        self.assertRaises(Refused, win.preview)
        self.assertIsNone(win.plan)
        self.assertTrue(win.accept.instate(["disabled"]))
        win.destroy()
