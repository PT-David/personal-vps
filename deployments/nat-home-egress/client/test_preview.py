import unittest
from copy import deepcopy
from unittest.mock import patch

import editor
import impact_ui
import test_modes
import test_publication as fixture
import test_workbench
from test_workbench import site, snapshot
import test_positions


class Look(unittest.TestCase):
    setUp = test_positions.Positions.setUp
    open = test_positions.Positions.open

    def test_hidden_hit_and_what_if_are_read_only(self):
        b = self.open()
        before = deepcopy(self.app.p)
        after = deepcopy(before)
        key = editor.edit_rule(after, dict(site("news.example.org", "HOME"), remarks="新闻"), index=3)
        saved = snapshot(self.folder)
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError),
            patch("socket.socket", side_effect=AssertionError),
        ):
            win = impact_ui.show(b, before=before, after=after, focus_id=key)
            win.target.set("news.example.org")
            win.accept.invoke()
            self.assertIn("第 4 条", win.headline.get())
            self.assertIn("家宽", win.headline.get())
            msg = win.body_text.get("1.0", "end")
            for x in ["调整前", "调整后", "缺少进程", "未选组合", "第 4 条"]:
                self.assertIn(x, msg)
            win.target.set("a.media.example")
            self.assertFalse(win.headline.get())
            win.accept.invoke()
            self.assertIn("第 3 条", win.headline.get())
            self.assertIn("先", win.summary.get())
            self.assertIn("筛选", win.locate["text"])
            win.locate.invoke()
            self.root.update()
            self.assertEqual(b.tree.selection(), (self.ids[2],))
            self.assertEqual(b.query.get(), "")
            self.assertEqual(self.app.p, before)
            self.assertEqual(saved, snapshot(self.folder))

    def test_invalid_port_clears_old_prediction_without_disk_or_selection_change(self):
        b = self.open()
        saved = snapshot(self.folder)
        win = impact_ui.show(b)
        win.target.set("192.0.2.1")
        win.accept.invoke()
        self.assertTrue(win.headline.get())
        win.port.set("bad")
        self.assertFalse(win.headline.get())
        win.accept.invoke()
        self.assertIn("端口", win.headline.get())
        self.assertTrue(win.locate.instate(["disabled"]))
        self.assertNotIn("家宽", win.body_text.get("1.0", "end"))
        win.destroy()
        self.assertEqual(b.query.get(), "显示")
        self.assertEqual(saved, snapshot(self.folder))


@unittest.skipUnless(test_modes.CORE, "requires isolated core")
class Generated(unittest.TestCase):
    setUp = fixture.Publication.setUp
    add_nodes = fixture.Publication.add_nodes
    bind = fixture.Publication.bind
    open_gui = fixture.Publication.open_gui
    activate = test_workbench.Workbench.activate

    def test_draft_and_generation_are_separate_from_bound_and_active(self):
        self.activate(self.av)
        self.d.select(self.b)
        p = deepcopy(self.d.p)
        editor.edit_rule(p, site("example.org", "block"), p["rule_ids"][0])
        self.d.change(p)
        root, app, idle = self.open_gui()
        b = app.book
        b.choose(self.b, self.bv)
        idle()
        saved = snapshot(self.folder), snapshot(self.root)
        old = deepcopy(app.draft.project)
        win = impact_ui.show(b)
        win.target.set("example.org")
        win.accept.invoke()
        idle()
        self.assertIn("阻断", win.headline.get())
        msg = win.body_text.get("1.0", "end")
        for x in ["草稿", "最近生成", "家宽", "社交 VLESS", "第 1 条"]:
            self.assertIn(x, msg)
        win.destroy()
        self.assertEqual(saved, (snapshot(self.folder), snapshot(self.root)))
        self.assertEqual(old, app.draft.project)
