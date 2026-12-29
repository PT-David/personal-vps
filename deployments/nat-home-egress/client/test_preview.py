import unittest
from copy import deepcopy
from unittest.mock import patch

import editor
import nodes
import policy
import impact_ui
import test_modes
import test_publication as fixture
import test_workbench
from test_workbench import site, snapshot
import test_positions
from test_result_ui import labels


class Look(unittest.TestCase):
    setUp = test_positions.Positions.setUp
    open = test_positions.Positions.open

    def test_only_probes_still_match_but_cannot_generate(self):
        p = editor.prepare(policy.project())
        for tag, domain in policy.TARGETS.items():
            editor.edit_rule(p, site(domain, tag), index=len(p["rules"]))
        self.assertIn("未通过生成检查", policy.generation_issue(p))
        self.assertIn("测试", policy.generation_issue(p))
        b = self.open()
        win = impact_ui.show(b, before=p)
        win.target.set(policy.TARGETS["HOME"])
        win.accept.invoke()
        self.assertIn("家宽", win.title_text.get())
        self.assertIn("未通过生成检查", win.check.get())
        win.destroy()
        editor.edit_rule(p, site("app.example.org", "LC"))
        self.assertFalse(policy.generation_issue(p))

    def test_uncertainty_is_local_to_the_adjustment(self):
        b = self.open()
        p = editor.prepare(policy.project())
        for row in [site(v, k) for k, v in policy.TARGETS.items()] + [
            dict(enabled=True, port="443", network="udp", outboundTag="block"),
            dict(enabled=True, ip=["geoip:private"], outboundTag="direct"),
            dict(enabled=True, domain=["geosite:private"], outboundTag="direct"),
            dict(enabled=True, port="1-65535", outboundTag="LC"),
        ]:
            editor.edit_rule(p, row, index=len(p["rules"]))
        q = deepcopy(p)
        rid = editor.edit_rule(q, dict(site("news.example.org", "HOME"), remarks="新闻网站"), index=3)
        for first, second, label in ((p, q, "调整前"), (q, p, "调整后")):
            w = impact_ui.show(b, before=first, after=second, focus_id=rid)
            w.target.set("news.example.org")
            w.accept.invoke()
            table = labels(w.table)
            self.assertEqual(table[3::3], ["调整前", "调整后"])
            missing = table.index(label)
            self.assertEqual(table[missing + 1], "暂时无法确定")
            self.assertIn("IP", table[missing + 2])
            self.assertIn("库", table[missing + 2])
            self.assertNotIn("部分条件未知", "".join(labels(w)))
            certain = table.index("调整后" if first is p else "调整前")
            self.assertEqual(table[certain + 1], "家宽")
            self.assertIn("第 4 条「新闻网站」先命中", table[certain + 2])
            self.assertNotIn("缺少", table[certain + 2])
            if first is p:
                self.assertIn("家宽", w.title_text.get())
                self.assertNotIn("无法", w.title_text.get())
                w.net.set("udp")
                w.accept.invoke()
                self.assertIn("阻断", w.title_text.get())
                msg = "".join(labels(w.content))
                self.assertIn("第 3 条已阻断，第 4 条不会执行", msg)
                self.assertNotIn("未知", msg)
                self.assertNotIn("缺少", msg)
            else:
                self.assertIn("调整后暂时无法确定", w.title_text.get())
                self.assertNotIn("家宽", w.title_text.get())
            w.destroy()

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
            self.assertIn("第 4 条", labels(win.table)[-1])
            self.assertIn("家宽", win.title_text.get())
            self.assertIn("未选组合", "".join(labels(win.context)))
            self.assertFalse(win.expanded)
            win.details.invoke()
            msg = "".join(labels(win.more))
            for x in ["调整前", "调整后", "缺少进程", "未选组合", "第 4 条"]:
                self.assertIn(x, msg)
            win.target.set("a.media.example")
            self.assertFalse(win.expanded)
            self.assertFalse(labels(win.more))
            self.assertNotIn("家宽", win.title_text.get())
            self.assertFalse(win.reports)
            win.accept.invoke()
            self.assertIn("第 3 条", labels(win.table)[-1])
            self.assertIn("第 3 条先命中，第 4 条不会执行", "".join(labels(win.content)))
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
        self.assertTrue(win.reports)
        prior = win.title_text.get()
        win.port.set("bad")
        self.assertFalse(win.reports)
        self.assertNotEqual(prior, win.title_text.get())
        win.accept.invoke()
        self.assertIn("无法预览", win.title_text.get())
        self.assertIn("端口", "".join(labels(win.content)))
        self.assertTrue(win.locate.instate(["disabled"]))
        self.assertTrue(win.details.instate(["disabled"]))
        self.assertNotIn("家宽", "".join(labels(win.content) + labels(win.more)))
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

    def test_detect_parameter_change_even_if_rule_and_node_record_stay_same(self):
        self.d.select(self.b)
        p = deepcopy(self.d.p)
        nid = p["modes"][self.bv]["selected"]["HOME"]
        node = p["nodes"][nid]
        node["outbound"]["settings"]["port"] = 30427
        nodes.put(p, node, nid, True)
        self.d.change(p)
        root, app, idle = self.open_gui()
        app.book.choose(self.b, self.bv)
        idle()
        saved = snapshot(self.folder), snapshot(self.root)
        w = impact_ui.show(app.book)
        w.target.set("example.org")
        w.accept.invoke()
        self.assertIn("参数", "".join(labels(w.content)))
        w.details.invoke()
        self.assertNotIn("30427", "".join(labels(w)))
        self.assertEqual(saved, (snapshot(self.folder), snapshot(self.root)))
        w.destroy()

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
        self.assertIn("阻断", win.title_text.get())
        self.assertIn("社交 VLESS", labels(win.context))
        self.assertIn("草稿", win.badge.cget("text"))
        self.assertFalse(win.expanded)
        win.details.invoke()
        idle()
        self.assertTrue(win.expanded)
        msg = "".join(labels(win.more))
        for x in ["草稿", "最近生成", "家宽", "第 1 条"]:
            self.assertIn(x, msg)
        win.destroy()
        self.assertEqual(saved, (snapshot(self.folder), snapshot(self.root)))
        self.assertEqual(old, app.draft.project)
