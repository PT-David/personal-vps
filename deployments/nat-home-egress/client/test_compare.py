"""Issue 13. Compare synthetic rule books, then exercise a private Workbench fixture."""

import unittest
from copy import deepcopy
from unittest.mock import patch

import books
import compare_ui
import comparison
import editor
import policy
import publish
import test_modes
import test_workbench as fx
from common import Refused


def book(rows, title="日常", default="LC"):
    p = books.prepare(dict(policy.project(), rules=rows, default=default))
    return dict(books.fields(p), name=title, revision=1)


def site(label, tag="HOME", **extra):
    return dict(fx.site(label, tag), **extra)


class Rows(unittest.TestCase):
    def test_independent_copy_names_order_and_disabled_items(self):
        one = site("example.org", remarks="新闻", id="x")
        two = dict(enabled=False, port="80", network="tcp", outboundTag="block")
        left = book([one, two])
        copied = book([dict(one, id="y"), two], "社交")
        diff = comparison.difference(left, copied)
        self.assertIn("仅名称", diff.summary)
        self.assertNotIn("删除", diff.summary)
        self.assertNotIn("新增", diff.summary)
        self.assertEqual(diff.links, {1: 1, 2: 2})
        self.assertIn("仅顺序", comparison.difference(left, book([two, one])).summary)
        changed = book([dict(two, enabled=True), dict(one, remarks="新名称", outboundTag="LC")])
        diff = comparison.difference(left, changed)
        self.assertEqual(diff.links, {1: 2, 2: 1})
        for word in ("启停", "顺序", "动作", "名称"):
            self.assertIn(word, diff.summary)
        changed["domainStrategy"] = "IPOnDemand"
        changed["default"] = "HOME"
        changed["rules"][0]["port"] = "90"
        desc = comparison.difference(left, changed).summary
        for word in ("默认出口", "域名策略", "条件"):
            self.assertIn(word, desc)

    def test_repetitions_and_unknown_pairings(self):
        r = site("example.org")
        diff = comparison.difference(book([r, r]), book([dict(r, enabled=False), r]))
        self.assertFalse(diff.links)
        fewer = comparison.difference(book([r, r]), book([r]))
        self.assertFalse(fewer.links)
        self.assertNotIn("启停", fewer.summary)
        self.assertNotIn("动作", fewer.summary)
        self.assertIn("重复", diff.summary)
        self.assertIn("启停", diff.summary)
        self.assertFalse(comparison.difference(book([r]), book([site("other.invalid")])).links)
        self.assertIn("相同", comparison.difference(book([]), book([])).summary)
        with self.assertRaises(Refused):
            comparison.difference(book([r]), book([dict(r, enabled="no")]))

    def test_labels_disambiguate_same_names_without_credentials(self):
        p = {
            "schema": 4,
            "rule_sets": {"a": book([]), "b": book([])},
            "modes": {"x": {"name": "重名", "rule_set": "a"}, "y": {"name": "重名", "rule_set": "b"}},
        }
        choices = comparison.choices(p)
        self.assertEqual(len(choices), 4)
        self.assertEqual(set(choices.values()), {("a", None), ("b", None), ("a", "x"), ("b", "y")})


@unittest.skipUnless(test_modes.CORE, "verified core required")
class Fixture(unittest.TestCase):
    setUp = fx.Workbench.setUp
    add_nodes = fx.Workbench.add_nodes
    fresh = fx.Workbench.fresh
    pair = fx.Workbench.pair
    bind = fx.Workbench.bind
    open_gui = fx.Workbench.open_gui
    activate = fx.Workbench.activate
    edit = fx.Workbench.edit

    def test_side_by_side_real_copies_remain_byte_identical(self):
        d = self.pair()
        self.activate(self.av)
        self.edit(d, self.b, "pending.example.org", "block")
        root, app, idle = self.open_gui()
        root.geometry("940x630")
        app.tabs.select(2)
        app.book.choose(self.a)
        app.book.query.set("hidden")
        app.codes[self.av] = "reload"
        idle()
        saved = deepcopy((app.draft.project, app.draft.saved, app.scanned, app.codes))
        before = fx.snapshot(self.root), fx.snapshot(self.folder)
        prior = (app.book.query.get(), app.book.mid, app.draft.sid, app.mode_id())
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError),
            patch("socket.socket", side_effect=AssertionError),
            patch("publish.scan", side_effect=AssertionError),
            patch("publish.managed", side_effect=AssertionError),
            patch("pathlib.Path.open", side_effect=AssertionError),
        ):
            dlg = compare_ui.show(app.book)
            idle()
            opts = {v: k for k, v in dlg.choices.items()}
            dlg.left.set(opts[self.a, self.av])
            dlg.right.set(opts[self.b, self.bv])
            dlg.target.set("example.org")
            dlg.run.invoke()
            idle()
            a, b = dlg.columns
            self.assertEqual([v.tag for v in dlg.results], ["HOME", "LC"])
            self.assertIn("待重载", a.get("1.0", "end"))
            self.assertIn("尚未发布", b.get("1.0", "end"))
            self.assertIn("动作", dlg.summary.get())
            self.assertIn("线路相同", dlg.summary.get())
            self.assertIn("第 1 条", a.get("1.0", "end"))
            for widget in (*dlg.columns, dlg.run, dlg.details, dlg.accept):
                self.assertTrue(widget.winfo_ismapped())
                self.assertLessEqual(
                    widget.winfo_rootx() + widget.winfo_width(), dlg.winfo_rootx() + dlg.winfo_width()
                )
            dlg.right.set(opts[self.a, self.ah])
            idle()
            self.assertEqual([v.tag for v in dlg.results], ["HOME", "HOME"])
            self.assertIn("线路不同", dlg.summary.get())
            self.assertIn("跳跃", b.get("1.0", "end"))
            self.assertIn("同一套规则", dlg.summary.get())
            dlg.details.invoke()
            idle()
            report = a.get("1.0", "end")
            self.assertIn("full:example.org", report)
            self.assertIn("共享", report)
            self.assertIn("智能｜社交｜VLESS", report)
            self.assertNotIn(str(self.root), report)
            dlg.details.invoke()
            for query in ("example.net", "www.example.org"):
                dlg.target.set(query)
                self.assertFalse(dlg.results)
                dlg.run.invoke()
                self.assertEqual([v.tag for v in dlg.results], ["LC", "LC"])
                self.assertIn("默认", dlg.reason.get())
                dlg.right.set(opts[self.b, None])
                self.assertEqual([v.tag for v in dlg.results], ["LC", "HOME"])
                self.assertIn("未选择组合", b.get("1.0", "end"))
                self.assertNotIn("跳跃 HY2", b.get("1.0", "end"))
                dlg.right.set(opts[self.a, self.ah])
            dlg.target.set("192.0.2.2/32")
            dlg.run.invoke()
            self.assertFalse(dlg.results)
            self.assertIn("无法", dlg.reason.get())
            dlg.destroy()
            idle()
        self.assertEqual(prior, (app.book.query.get(), app.book.mid, app.draft.sid, app.mode_id()))
        self.assertEqual(saved, (app.draft.project, app.draft.saved, app.scanned, app.codes))
        self.assertEqual(before, (fx.snapshot(self.root), fx.snapshot(self.folder)))

    def test_previous_unbound_copy_and_waiting_bound_copy_use_only_cached_state(self):
        d = self.pair()
        self.activate(self.av)
        publish.unbind(self.folder, [self.bv], True)
        self.edit(d, self.a, "new.example.org", "HOME")
        self.edit(d, self.b, "new.example.org", "LC")
        d.publish(d.plan({self.a, self.b}), [], True)
        root, app, idle = self.open_gui()
        self.assertTrue(app.scanned[self.bv]["old_match"])
        self.assertEqual(app.scanned[self.av]["status"], "outdated")
        original = fx.snapshot(self.folder), fx.snapshot(self.root)
        with patch("publish.scan", side_effect=AssertionError):
            panel = compare_ui.show(app.book)
            labels = {value: key for key, value in panel.choices.items()}
            panel.left.set(labels[(self.a, self.av)])
            panel.right.set(labels[(self.b, self.bv)])
            panel.target.set("new.example.org")
            panel.run.invoke()
            idle()
            self.assertIn("已绑定，待写入", panel.columns[0].get("1.0", "end"))
            self.assertIn("未绑定，有旧版副本", panel.columns[1].get("1.0", "end"))
            self.assertEqual([item.tag for item in panel.results], ["HOME", "LC"])
            panel.destroy()
        self.assertEqual(original, (fx.snapshot(self.folder), fx.snapshot(self.root)))

    def test_earlier_process_blocks_certainty_and_empty_set_clears_stale_output(self):
        d = self.pair()
        d.select(self.a)
        p = deepcopy(d.p)
        editor.edit_rule(p, dict(enabled=True, process=["demo.exe"], outboundTag="direct"), index=0)
        editor.edit_rule(
            p,
            dict(enabled=True, ip=["2001:db8::/32"], network="udp", port="443", outboundTag="block"),
            index=0,
        )
        d.change(p)
        empty = d.add_set("空白")
        root, app, idle = self.open_gui()
        panel = compare_ui.show(app.book)
        labels = {value: key for key, value in panel.choices.items()}
        panel.left.set(labels[(self.a, None)])
        panel.right.set(labels[(self.b, None)])
        panel.target.set("example.org")
        panel.run.invoke()
        self.assertEqual([item.tag for item in panel.results], [None, "LC"])
        self.assertIn("不确定", panel.reason.get())
        panel.details.invoke()
        info = panel.columns[0].get("1.0", "end")
        self.assertIn("进程", info)
        self.assertIn("家宽出口", info)
        panel.network.set("udp")
        self.assertFalse(panel.results)
        panel.target.set("2001:db8::1")
        panel.run.invoke()
        self.assertEqual([item.tag for item in panel.results], ["block", "HOME"])
        self.assertIn("阻断", panel.reason.get())
        panel.left.set(labels[(empty, None)])
        self.assertFalse(panel.results)
        self.assertIn("无法", panel.reason.get())
        self.assertNotIn("2001:db8", panel.columns[0].get("1.0", "end"))
        panel.port.set("65536")
        panel.run.invoke()
        self.assertIn("端口", panel.columns[1].get("1.0", "end"))
        panel.destroy()
