"""8.2 behavior, redraw costs and worker races, only synthetic data."""

from contextlib import closing
from copy import deepcopy
import sqlite3
import threading
import time
import tkinter as tk
import tkinter.font as fonts
import unittest
import weakref
from unittest.mock import patch

import common
import editor
import publish
import sources
import test_modes
import test_sources19
from test_workbench import snapshot
from common import Refused
import toolbar
import widgets


class Sizing(unittest.TestCase):
    def setUp(self):
        root = self.root = tk.Tk()
        self.addCleanup(root.destroy)
        widgets.theme(root)
        toolbar.install(root)
        root.geometry("720x320")
        t = self.t = widgets.grid(root, [("名称", 130), ("规则集", 94), ("其他", 160)])
        toolbar.panel(t, (0, 1))
        self.rows = [(str(i), ("长名称节点" * 9 + str(i), "日常" * 8, str(i)), "") for i in range(3)]
        widgets.sync(t, self.rows)
        root.update()
        self.calls = []
        trace = root.register(
            lambda cmd, *_: self.calls.append(cmd) if "measure TkDefaultFont" in cmd else None
        )
        root.tk.call("trace", "add", "execution", "font", "enter", trace)
        self.addCleanup(root.tk.call, "trace", "remove", "execution", "font", "enter", trace)

    def check_width(self):
        t = self.t
        for (iid, col), text in t.full_cells.items():
            limit = t.column(col, "width") - 16
            measure = fonts.nametofont("TkDefaultFont", root=t).measure
            if measure(text) > limit:
                i = 0
                while i < len(text) and measure(text[: i + 1] + "…") <= limit:
                    i += 1
                text = text[:i] + "…"
            self.assertEqual(t.set(iid, col), text)

    def test_no_full_measurements_for_selection_remapping_or_unchanged_data(self):
        t = self.t
        self.check_width()
        self.calls.clear()
        for i in range(3):
            x, y, _, _ = t.bbox(str(i))
            for event in ("<ButtonPress-1>", "<ButtonRelease-1>"):
                t.event_generate(event, x=x + 10, y=y + 5, time=1000 * i + 1000)
            self.root.update()
            self.assertEqual(t.selection(), (str(i),))
        self.assertEqual(len(self.calls), 0)
        widgets.sync(t, self.rows)
        self.root.update()
        self.assertEqual(len(self.calls), 0)
        self.check_width()

    def test_size_column_font_scaling_and_rename_invalidate_width_without_changing_hints(self):
        self.check_width()
        t = self.t
        self.root.geometry("570x240")
        self.root.update()
        self.check_width()
        t.column("#1", width=132)
        t.event_generate("<ButtonRelease-1>")
        self.root.update()
        self.check_width()
        self.root.tk.call("tk", "scaling", 2)
        fonts.nametofont("TkDefaultFont", root=t).configure(size=-19)
        t.event_generate("<ButtonRelease-1>")
        self.root.update()
        self.check_width()
        self.rows[0] = ("0", ("中文改名" * 10, "短", 0), "")
        widgets.sync(t, self.rows)
        self.root.update()
        self.check_width()
        self.assertEqual(t.full_cells[("0", "#1")], "中文改名" * 10)


@unittest.skipUnless(test_modes.CORE, "requires verified core")
class Workers(unittest.TestCase):
    setUp = test_sources19.Drift.setUp
    add_nodes = test_sources19.Drift.add_nodes
    bind = test_sources19.Drift.bind
    add_fixture = test_sources19.Drift.add_fixture
    open_gui = test_sources19.Drift.open_gui

    def picker(self):
        self.add_fixture()
        root, app, idle = self.open_gui()
        app.tabs.select(1)
        idle()
        app.node_picker()
        picker = app.extra_picker
        picker.tree.selection_set("7")
        picker.assign_group("HOME")
        idle()
        return root, app, picker

    def test_add_and_refresh_keep_checking_while_tk_dispatches(self):
        root, app, picker = self.picker()
        main = threading.get_ident()
        ticks = []
        original = sources.check_version

        def slow(loc):
            worker = threading.get_ident()
            time.sleep(0.15)
            ticks.append(worker)
            return original(loc)

        with patch.object(sources, "check_version", slow):
            root.after(40, lambda: ticks.append(threading.get_ident()))
            picker.done()
            self.assertEqual(len(app.p["nodes"]), 7)
            self.assertEqual(ticks[0], main)
            self.assertNotEqual(ticks[1], main)
            (nid,) = [k for k, n in app.p["nodes"].items() if n["source"] == "7"]
            root.after(40, lambda: ticks.append(threading.get_ident()))
            app.refresh_nodes([(nid, "7")])
            self.assertEqual(ticks[2], main)
            self.assertNotEqual(ticks[3], main)
            self.assertIn("未改变", app.status.get())
        self.assertEqual(editor.Draft(app.folder).project, app.draft.project)

    def test_picker_close_and_same_tcl_path_reopened_cannot_receive_old_result(self):
        root, app, picker = self.picker()
        before = snapshot(self.root.parent)
        original = sources.check_version

        def close():
            picker.dialog.destroy()
            app.node_picker()

        root.after(20, close)
        with patch.object(sources, "check_version", lambda loc: (time.sleep(0.13), original(loc))):
            picker.done()
        root.update()
        self.assertEqual(snapshot(self.root.parent), before)
        self.assertFalse(app.error)
        self.assertIsNot(app.extra_picker, picker)
        self.assertTrue(app.extra_picker.dialog.winfo_exists())

    def test_switch_or_reassign_during_check_discards_result(self):
        root, app, picker = self.picker()
        before = snapshot(self.root.parent)
        original = sources.check_version
        with patch.object(sources, "check_version", lambda loc: (time.sleep(0.14), original(loc))):
            root.after(20, lambda: app.tabs.select(2))
            picker.done()
            self.assertEqual(snapshot(self.root.parent), before)
            root.after(20, lambda: picker.assign_group("LC"))
            picker.done()
        self.assertEqual(picker.groups["7"], "LC")
        self.assertEqual(snapshot(self.root.parent), before)
        self.assertTrue(picker.dialog.winfo_exists())

    def test_cancelling_after_a_slow_flush_removes_staging_file(self):
        root, app, picker = self.picker()
        before = snapshot(self.root.parent)
        wrote = threading.Event()
        cancelled = threading.Event()
        original = common.write_new

        def slow(path, data):
            original(path, data)
            wrote.set()
            self.assertTrue(cancelled.wait(4))

        def cancel():
            if not wrote.is_set():
                root.after(10, cancel)
                return
            picker.dialog.destroy()
            cancelled.set()

        with patch.object(common, "write_new", slow):
            root.after(10, cancel)
            picker.done()
        self.assertTrue(cancelled.is_set())
        self.assertFalse(app.busy)
        self.assertEqual(snapshot(self.root.parent), before)

    def test_closing_main_window_rejects_worker_and_drains_before_shutdown(self):
        root, app, picker = self.picker()
        original = sources.check_version
        before = snapshot(self.root.parent)
        root.after(25, app.close)
        with patch.object(sources, "check_version", lambda loc: (time.sleep(.14), original(loc))):
            picker.done()
        root.update()
        with self.assertRaises(RuntimeError):
            app.pool.submit(lambda: None)
        self.assertEqual(snapshot(self.root.parent), before)

    def test_duplicate_confirmation_only_runs_one_worker(self):
        root, app, picker = self.picker()
        original = sources.check_version
        with patch.object(
            sources, "check_version", side_effect=lambda loc: (time.sleep(0.14), original(loc))
        ) as check:
            root.after(30, picker.done)
            picker.done()
            root.update()
        self.assertEqual(check.call_count, 1)
        self.assertFalse(app.error)
        self.assertEqual(len(app.p["nodes"]), 7)

    def test_exception_traceback_does_not_retain_a_tk_variable_for_the_worker_gc(self):
        root, app, picker = self.picker()
        refs = []
        wait = root.wait_variable

        def note(token):
            refs.append(weakref.ref(token))
            wait(token)

        with patch.object(root, "wait_variable", new=note):
            with patch.object(sources, "profiles_unchanged", return_value=False):
                try:
                    picker.done()
                except Refused as exc:
                    # The error can still be in the confirmation callback's traceback.
                    self.assertIn("期间", str(exc))
                    self.assertTrue(refs)
                    self.assertTrue(all(ref() is None for ref in refs))
                else:
                    self.fail("stale source accepted")

    def test_external_draft_during_check_is_not_overwritten(self):
        root, app, picker = self.picker()
        other = editor.Draft(self.folder)
        original = sources.check_version

        def edit(location):
            original(location)
            other.rename_set("另一个窗口已编辑")

        with patch.object(sources, "check_version", edit):
            self.assertRaisesRegex(Refused, "另一窗口", picker.done)
        self.assertEqual(editor.Draft(self.folder).project, other.project)
        self.assertEqual(len(app.p["nodes"]), 6)

    def test_save_and_current_check_do_not_rescan_on_tk_thread(self):
        root, app, idle = self.open_gui()
        main = threading.get_ident()
        ids = []
        original = publish.scan

        def slow(*args, **kwargs):
            ids.append(threading.get_ident())
            time.sleep(0.04)
            return original(*args, **kwargs)

        app.draft.rename_set("隔离检查")
        plan = app.draft.plan()
        with patch.object(publish, "scan", slow):
            app.write_plan(plan, [])
            idle()
            self.assertTrue(ids)
            self.assertNotIn(main, ids)
            ids.clear()
            app.diagnose_here()
            idle()
            self.assertTrue(ids)
            self.assertNotIn(main, ids)
        self.assertFalse(app.busy)

    def test_cross_exit_batch_conflict_keeps_exact_error_and_disk_unchanged(self):
        root, app, picker = self.picker()
        picker.dialog.destroy()
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            row = deepcopy(sources.profiles(self.root, ["3"])["3"])
            row.update(IndexId="8", Remarks="相同身份")
            db.execute(
                "INSERT INTO ProfileItem VALUES (" + ",".join("?" * len(row)) + ")", tuple(row.values())
            )
            db.commit()
        app.node_picker()
        picker = app.extra_picker
        for i in ("7", "8"):
            picker.tree.selection_set(i)
            picker.assign_group("HOME")
        before = snapshot(self.root.parent)
        with self.assertRaises(Refused) as error:
            picker.done()
        self.assertEqual(
            str(error.exception),
            "第 2 个节点未添加。两个出口使用相同身份，请核对分组。请返回节点选择页核对原节点。本次分组未写入。原草稿未改动。",
        )
        self.assertEqual(snapshot(self.root.parent), before)
        self.assertEqual(picker.tree.selection(), ("8",))
        self.assertEqual(len(app.p["nodes"]), 6)
        picker.assign_group("")
        picker.done()
        self.assertEqual(len(app.p["nodes"]), 7)

    def test_home_reopens_unchanged_rules_with_a_valid_row_index(self):
        root, app, idle = self.open_gui()
        app.tabs.select(0)
        app.paint_home(app.book.mid)
        idle()
        for _ in range(2):
            app.open_rules()
            idle()
            book = app.book
            rid = app.p["rule_ids"][0]
            self.assertEqual(book.tree.get_children()[0], rid)
            self.assertEqual(book.position, {k: i for i, k in enumerate(app.p["rule_ids"])})
            book.tree.selection_set(rid)
            idle()
            book.edit_btn.invoke()
            idle()
            self.assertEqual(root.grab_current().winfo_name(), "rule_edit")
            root.grab_current().destroy()
            app.tabs.select(0)
            idle()

    def test_help_and_inbound_dialog_release_variables_before_workers(self):
        import faq_ui
        import inbound_ui
        import verify_windows

        root, app, idle = self.open_gui()
        app.report, _, _ = verify_windows.inspect_desktop(app.folder, app.p["location"])
        panel = inbound_ui.Panel(app, root, app.report["inboundCheck"])
        idle()
        faq = faq_ui.show(app, "嗅探", panel)
        idle()
        variables = [weakref.ref(v) for v in (faq.query, faq.total, panel.caption, panel.note)]
        faq.destroy()
        panel.destroy()
        self.assertEqual([r() is None for r in variables], [True] * 4)

    def test_continuous_entry_and_dropdown_do_not_drop_final_selection(self):
        root, app, idle = self.open_gui()
        app.tabs.select(2)
        idle()
        book = app.book
        book.choose(self.a)
        for word in ("e", "ex", "example", "example.org", "找不到", "example", ""):
            book.query.set(word)
            self.assertEqual(len(book.tree.get_children()), int(word != "找不到"))
        book.group.set("家宽出口")
        self.assertFalse(book.tree.get_children())
        book.group.set("全部出口")
        self.assertEqual(len(book.tree.get_children()), 1)
        before = app.draft.project
        app.watch()
        idle()
        self.assertEqual(app.draft.project, before)
        self.assertFalse(app.error)
