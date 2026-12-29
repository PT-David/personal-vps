"""Issue 13. Compare synthetic rule books, then exercise a private Workbench fixture."""

import unittest
from copy import deepcopy
from unittest.mock import patch

import books
import compare_ui
import comparison
import compose
import nodes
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


def equivalent_conditions():
    home = site("example.org", "HOME")
    lc = site("example.org", "LC")
    return (
        (dict(home, ruleType=0), lc),
        (dict(home, network="tcp,udp"), dict(lc, network="udp,tcp")),
    )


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

    def test_repeated_condition_does_not_obscure_simultaneous_order_and_action_changes(self):
        home = site("example.org", "HOME")
        lc = dict(home, outboundTag="LC")
        block = dict(enabled=True, port="443", outboundTag="block")
        diff = comparison.difference(book([home, lc, block]), book([block, home, home]))
        self.assertIn("顺序", diff.fields)
        self.assertIn("动作", diff.fields)
        self.assertEqual(diff.links, {3: 1})
        self.assertNotIn("仅", diff.summary)

    def test_repeated_conditions_need_target_check_even_if_counts_differ(self):
        first, second = site("example.org"), site("example.org", "LC")
        for left, right in (
            ([first, second], [second]),
            ([first, second], [second, first]),
            ([dict(second, enabled=False), first], [second]),
        ):
            diff = comparison.difference(book(left), book(right))
            self.assertFalse(diff.links)
            self.assertIn("首条", diff.summary)
            self.assertIn("动作", diff.summary)
            self.assertIn("同一目标", diff.summary)
            self.assertNotIn("仅条件或条数", diff.summary)
        fewer = comparison.difference(book([first, first]), book([first]))
        self.assertNotIn("首条", fewer.summary)
        self.assertNotIn("动作", fewer.summary)

    def test_compiled_conditions_detect_first_action_and_keep_scope(self):
        for a, b in equivalent_conditions():
            for left, right in (([a, b], [b]), ([b], [a, b]), ([b, a], [a, b])):
                with self.subTest(left=left, right=right):
                    diff = comparison.difference(book(left), book(right))
                    self.assertTrue(diff.first_change)
                    self.assertIn("首条", diff.summary)
                    self.assertIn("动作", diff.summary)
                    self.assertIn("同一目标", diff.summary)
                    self.assertNotIn("仅条件或条数", diff.summary)
            guard = dict(enabled=True, port="443", outboundTag="block")
            reorder = comparison.difference(book([a, guard]), book([guard, b]))
            self.assertTrue(reorder.first_change)
            self.assertIn("顺序", reorder.fields)
            self.assertFalse(comparison.difference(book([b, a]), book([b])).first_change)
            self.assertFalse(
                comparison.difference(book([dict(a, enabled=False), b]), book([b])).first_change
            )
        a, b = equivalent_conditions()[0]
        dns = comparison.difference(book([a]), book([dict(a, ruleType=1)]))
        self.assertFalse(dns.first_change)
        self.assertIn("DNS", dns.summary)
        self.assertFalse(comparison.difference(book([dict(b, ruleType=2), a]), book([a])).first_change)

    def test_same_label_does_not_hide_different_guards(self):
        for first, second in equivalent_conditions():
            with self.subTest(first=first):
                self.assertTrue(comparison._same_route_condition(first, second))
                for changed in (dict(network="udp"), dict(port="443"), dict(domain=["full:other.example"])):
                    self.assertFalse(comparison._same_route_condition(first, dict(second, **changed)))

    def test_compiled_branches_keep_guards_and_conservative_unknowns(self):
        home, lc = equivalent_conditions()[0]
        mixed = dict(home, domain=["#comment", "full:example.org"], ip=["192.0.2.0/24"])
        self.assertTrue(comparison.difference(book([mixed, lc]), book([lc])).first_change)
        for guard in (
            dict(inboundTag=["socks"]),
            dict(protocol=["tls"]),
            dict(port="443"),
            dict(network="udp"),
        ):
            with self.subTest(guard=guard):
                diff = comparison.difference(book([dict(home, **guard), lc]), book([lc]))
                self.assertFalse(diff.first_change)
                self.assertNotIn("仅条件或条数", diff.summary)
                self.assertIn("同一目标", diff.summary)
        invalid = comparison.difference(book([dict(home, network="invalid"), lc]), book([lc]))
        self.assertFalse(invalid.first_change)
        self.assertNotIn("仅条件或条数", invalid.summary)

    def test_same_outbound_two_records_and_in_place_replacement(self):
        p = policy.project()
        ob = nodes.from_profile(test_modes.profile(2), {})
        key = nodes.put(p, nodes.candidate(ob, "HOME", "日常"), confirmed=True)
        other = nodes.put(p, nodes.candidate(dict(ob, tag="old"), "HOME", "另一别名"), confirmed=True)
        a = dict(selected={"HOME": key})
        b = dict(selected={"HOME": other})
        changed = deepcopy(p)
        new_ob = deepcopy(ob)
        new_ob["settings"]["port"] += 1
        nodes.put(changed, nodes.candidate(new_ob, "HOME", "日常"), key, True)
        with (
            patch("nodes.resolve", side_effect=AssertionError),
            patch("pathlib.Path.open", side_effect=AssertionError),
        ):
            same = comparison.line_delta(p, a, p, b, "HOME")
            diff = comparison.line_delta(p, a, changed, a, "HOME")
            self.assertEqual((same.same_record, same.same_params), (False, True))
            self.assertEqual((diff.same_record, diff.same_params), (True, False))
            self.assertTrue(same.changed and diff.changed)
            self.assertIn("记录不同", same.note)
            self.assertIn("参数相同", same.note)
            self.assertIn("记录相同", diff.note)
            self.assertIn("参数不同", diff.note)
            self.assertFalse(comparison.line_delta(p, a, p, a, "HOME").changed)
            for field in ("trust", "nodes"):
                damaged = deepcopy(p)
                damaged[field].pop(other)
                result = comparison.line_delta(p, a, damaged, b, "HOME")
                self.assertFalse(result.same_record)
                self.assertIsNone(result.same_params)
                self.assertIn("待核对", result.note)
            tampered = deepcopy(changed)
            tampered["nodes"][key]["outbound"]["settings"]["port"] += 1
            self.assertIsNone(comparison.line_delta(p, a, tampered, a, "HOME").same_params)
            for missing in (None, {"selected": None}, {"selected": {"LC": key}}):
                self.assertIsNone(comparison.line_delta(p, missing, p, b, "HOME").same_record)
            for secret in (
                ob["settings"]["id"],
                ob["settings"]["address"],
                p["trust"][key],
                key,
                other,
                "另一别名",
            ):
                self.assertNotIn(secret, repr((same, diff, result)) + same.note + diff.note + result.note)

    def six(self):
        rows = [
            site(policy.TARGETS["LC"], "LC", remarks="莱卡云出口查询"),
            site(policy.TARGETS["HOME"], remarks="家宽出口查询"),
            dict(enabled=True, network="udp", port="443", outboundTag="block"),
            dict(enabled=True, ip=["geoip:private"], outboundTag="direct"),
            dict(enabled=True, domain=["geosite:private"], outboundTag="direct"),
            dict(enabled=True, port="0-65535", outboundTag="LC"),
        ]
        project = dict(
            schema=4,
            rule_sets={"a": book(rows), "b": book([site("example.org", "LC")], "社交", "HOME")},
            nodes={},
            trust={},
            modes={},
        )
        for mid, pair in (("v", (1, 2)), ("h", (5, 6))):
            selected = {}
            for tag, i in zip(policy.EXITS, pair):
                ob = nodes.from_profile(test_modes.profile(i), {"CoreBasicItem": {}})
                node = nodes.candidate(ob, tag, f"示例 {i}")
                selected[tag] = nodes.put(project, node, confirmed=True)
            project["modes"][mid] = dict(
                selected=selected, name="智能 VLESS" if mid == "v" else "智能 HY2 跳跃", rule_set="a"
            )
        project["modes"]["b"] = dict(project["modes"]["v"], name="社交", rule_set="b")
        d = editor.Draft.__new__(editor.Draft)
        d.project = project
        d.saved = deepcopy(project)
        d.base = "original"
        d.warning = ""
        return d

    def side(self, d, mid, status="bound", code=None):
        return comparison.Side(
            d, (d.project["modes"][mid]["rule_set"], mid), {mid: dict(status=status)}, {mid: code}
        )

    def report(self, a, b, target=None, net="tcp"):
        results = [side.assess(target, 443, net) for side in (a, b)] if target else []
        return comparison.presentation(a, b, comparison.difference(a.book, b.book), *results)

    def test_presentation_hop_diff_and_identical(self):
        d = self.six()
        original = deepcopy(d.project)
        a, h = self.side(d, "v"), self.side(d, "h")
        with (
            patch("socket.socket", side_effect=AssertionError),
            patch("pathlib.Path.open", side_effect=AssertionError),
            patch("nodes.resolve", side_effect=AssertionError),
        ):
            report = self.report(a, h, policy.TARGETS["HOME"])
            self.assertIn("家宽", report.title)
            self.assertIn("协议", report.title)
            self.assertIn("跳跃", report.title)
            self.assertIn("日常", report.shared)
            self.assertEqual([row[0] for row in report.rows], ["预计出口", "命中规则", "协议", "端口跳跃"])
            self.assertEqual(report.rows[0][1:], ("家宽", "家宽", False))
            self.assertEqual(report.rows[1][1:], ("第 2 条「家宽出口查询」",) * 2 + (False,))
            self.assertEqual(report.rows[2][1:], ("VLESS", "HY2", True))
            self.assertEqual(report.rows[3][1:], ("关闭", "开启", True))
            self.assertIn("未核对", "".join(report.notes))
            same = self.report(a, a, policy.TARGETS["HOME"])
            self.assertFalse(any(row[-1] for row in same.rows))
            self.assertIn("相同", same.title)
            config = self.report(a, h)
            self.assertNotIn("预计", config.title)
            self.assertNotIn("命中规则", [r[0] for r in config.rows])
            self.assertNotIn(" · ", repr(config))
            self.assertTrue(d.project == original)

    def test_presentation_unknown_scope_and_no_mode(self):
        d = self.six()
        a, b = self.side(d, "v", "outdated", "reload"), self.side(d, "b", "drift", "drift")
        for left, right, where in ((a, b, "左侧"), (b, a, "右侧"), (a, a, "两侧")):
            report = self.report(left, right, "news.example.org")
            self.assertIn(where, report.title)
            self.assertIn("IP", report.title + "".join(report.notes))
            self.assertNotIn("出口相同", report.title)
            self.assertNotIn("出口不同", report.title)
            self.assertFalse(any(r[-1] for r in report.rows))
            self.assertIn("待重载", "".join(report.notes))
            self.assertIn("待写入", "".join(report.notes))
            if left is b or right is b:
                self.assertIn("异常", "".join(report.notes))
        only = comparison.Side(d, ("a", None), {}, {})
        report = self.report(only, b, policy.TARGETS["HOME"])
        self.assertIn("未选", "".join(report.notes))
        self.assertNotIn("VLESS", report.rows[2][1])
        self.assertNotIn("关闭", report.rows[3][1])
        blocked = self.report(a, b, "news.example.org", "udp")
        self.assertIn("阻断", blocked.title)
        self.assertNotIn("VLESS", blocked.rows[2][1])
        d.project["rule_sets"]["a"] = book(a.rows[:2])
        d.base = None
        report = self.report(self.side(d, "v"), self.side(d, "h"), policy.TARGETS["HOME"])
        self.assertIn("未通过生成检查", "".join(report.notes))
        self.assertIn("未生成", "".join(report.notes))

    def test_presentation_uses_the_matching_exit_and_stable_record_evidence(self):
        d = self.six()
        d.project["rule_sets"]["a"] = book([site("example.org", remarks="用户·新闻｜完整//名称")])
        a, b = self.side(d, "v"), self.side(d, "b")
        report = self.report(a, b, "example.org")
        self.assertEqual(report.rows[0][1:], ("家宽", "莱卡云", True))
        self.assertIn("用户·新闻｜完整//名称", report.rows[1][1])
        self.assertIn("未发布", "".join(report.notes))
        self.assertEqual(self.report(a, b, "www.example.org").rows[0][1:], ("莱卡云", "家宽", True))
        p = deepcopy(d.project)
        key = p["modes"]["v"]["selected"]["HOME"]
        node = p["nodes"][key]
        node["outbound"]["settings"]["port"] += 1
        nodes.put(p, node, key, True)
        d.project = p
        replacement = self.side(d, "v")
        report = self.report(a, replacement, "example.org")
        self.assertIn("参数不同", report.title + "".join(report.notes))
        self.assertIn("记录相同", report.title + "".join(report.notes))
        self.assertNotIn(node["outbound"]["settings"]["id"], repr(report))
        p = deepcopy(a.p)
        newer = nodes.put(p, dict(p["nodes"][key], alias="独立别名"), confirmed=True)
        copy = deepcopy(a)
        copy.p = p
        copy.mode["selected"]["HOME"] = newer
        text = repr(self.report(a, copy, "example.org"))
        self.assertIn("记录不同", text)
        self.assertIn("参数相同", text)
        self.assertNotIn("线路不同", text)
        d.project["rule_sets"]["a"] = book([site("example.org"), site("example.org", "LC")])
        self.assertIn("同一目标", repr(self.report(self.side(d, "v"), b)))

    def test_presentation_mixed_modes_report_only_the_target_transport(self):
        d = self.six()
        d.project["rule_sets"]["a"] = book(
            [
                site("example.org", "HOME", remarks="例外"),
                site("example.net", "LC", remarks="另一条"),
                site("direct.example", "direct"),
            ]
        )
        p = d.project
        p["modes"]["h"]["selected"]["LC"] = p["modes"]["v"]["selected"]["LC"]
        left, right = self.side(d, "v"), self.side(d, "h")
        tcp = self.report(left, right, "example.org")
        self.assertEqual([name for name, *_, diff in tcp.rows if diff], ["协议", "端口跳跃"])
        same = self.report(left, right, "example.net")
        self.assertFalse(any(r[-1] for r in same.rows))
        self.assertEqual(same.rows[2][1:3], ("VLESS", "VLESS"))
        direct = self.report(left, right, "direct.example")
        self.assertIn("直连", direct.title)
        self.assertEqual(direct.rows[2][1:3], ("不适用", "不适用"))
        config = self.report(left, right)
        self.assertIn("莱卡云　VLESS", config.rows[2][2])
        self.assertIn("家宽　HY2", config.rows[2][2])
        self.assertNotIn("预计", config.title)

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

    def rendered(self, widget):
        from test_result_ui import labels

        return "\n".join(labels(widget))

    def column(self, table, column):
        """Read rendered cells, including common values that span both sides."""
        cells = []
        for child in table.grid_slaves():
            info = child.grid_info()
            start = int(info["column"])
            if start <= column < start + int(info["columnspan"]):
                cells.append(str(child.cget("text")))
        return "\n".join(cells)

    def expanded_side(self, panel, column):
        self.assertTrue(panel.expanded)
        return "\n".join(
            self.column(frame, column) for frame in panel.more.winfo_children() if frame.grid_slaves()
        )

    def test_alias_copy_and_changed_port_compare_like_generated_base_outbounds(self):
        d = self.pair()
        d.select(self.a)
        p = deepcopy(d.p)
        selected = p["modes"][self.av]["selected"]
        original = selected["HOME"]
        outbound = deepcopy(p["nodes"][original]["outbound"])
        new = nodes.put(p, nodes.candidate(outbound, "HOME", "另存家宽"), confirmed=True)
        duplicate = policy.put_mode(p, "别名测试", dict(selected, HOME=new))
        d.change(p)
        original_cfg = compose.generate(d.project)

        def base(outputs, mid):
            return next(o for o in outputs[mid]["outbounds"] if o["tag"] == "HOME")

        self.assertTrue(base(original_cfg, self.av) == base(original_cfg, duplicate))
        old = deepcopy(d.project)
        a, b = (comparison.Side(d, (self.a, key), {}, {}) for key in (self.av, duplicate))
        diff = comparison.difference(a.book, b.book)

        def message(a, b):
            hits = [side.assess("example.org", 443, "tcp") for side in (a, b)]
            return comparison.summary(a, b, diff), comparison.explain(a, b, *hits)

        for value in message(a, b):
            self.assertIn("记录不同", value)
            self.assertIn("参数相同", value)
            self.assertNotIn("线路不同", value)
        p = deepcopy(d.p)
        outbound["settings"]["port"] += 1
        nodes.put(p, nodes.candidate(outbound, "HOME", "日常家宽"), original, True)
        d.change(p)
        changed_cfg = compose.generate(d.project)
        self.assertTrue(base(original_cfg, self.av) != base(changed_cfg, self.av))
        after = comparison.Side(d, (self.a, self.av), {}, {})
        for value in message(a, after):
            self.assertIn("记录相同", value)
            self.assertIn("参数不同", value)
            self.assertNotIn("线路相同", value)
        self.assertEqual(old["nodes"][original], a.p["nodes"][original])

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
            self.assertEqual([v.tag for v in dlg.results], ["HOME", "LC"])
            self.assertFalse(dlg.expanded)
            self.assertIn("左侧预计走家宽", dlg.title_text.get())
            self.assertIn("右侧预计走莱卡云", dlg.title_text.get())
            notices = self.rendered(dlg.notices)
            self.assertRegex(notices, "左侧.*待重载")
            self.assertRegex(notices, "右侧.*未发布")
            self.assertIn("第 1 条", self.column(dlg.table, 1))
            self.assertIn("家宽", self.column(dlg.table, 1))
            self.assertIn("莱卡云", self.column(dlg.table, 2))
            for widget in (*dlg.selectors, *dlg.table.grid_slaves(), dlg.run, dlg.details, dlg.accept):
                self.assertTrue(widget.winfo_ismapped())
                self.assertLessEqual(
                    widget.winfo_rootx() + widget.winfo_width(), dlg.winfo_rootx() + dlg.winfo_width()
                )
            dlg.details.invoke()
            idle()
            info = self.rendered(dlg.more)
            self.assertIn("动作", info)
            self.assertIn("所用规则集", info)
            for index, side in enumerate(dlg.sides, 1):
                self.assertIn(side.title, self.expanded_side(dlg, index))
            self.assertIn("线路相同", info)
            self.assertIn("待重载", self.expanded_side(dlg, 1))
            self.assertIn("尚未发布", self.expanded_side(dlg, 2))
            dlg.right.set(opts[self.a, self.ah])
            idle()
            self.assertFalse(dlg.expanded)
            self.assertFalse(dlg.more.winfo_children())
            self.assertEqual([v.tag for v in dlg.results], ["HOME", "HOME"])
            self.assertIn("跳跃", dlg.title_text.get())
            self.assertIn("共用", dlg.badge.cget("text"))
            self.assertIn("日常", dlg.badge.cget("text"))
            self.assertEqual([r[0] for r in dlg.view.rows if r[-1]], ["协议", "端口跳跃"])
            self.assertIn("VLESS", self.column(dlg.table, 1))
            self.assertIn("HY2", self.column(dlg.table, 2))
            self.assertIn("开启", self.column(dlg.table, 2))
            dlg.details.invoke()
            idle()
            report = self.rendered(dlg.more)
            self.assertIn("线路不同", report)
            self.assertIn("同一套规则", report)
            self.assertIn("跳跃", self.expanded_side(dlg, 2))
            self.assertIn("full:example.org", self.expanded_side(dlg, 1))
            self.assertIn("共享", report)
            self.assertIn("智能｜社交｜VLESS", self.expanded_side(dlg, 1))
            self.assertNotIn(str(self.root), report)
            dlg.details.invoke()
            for query in ("example.net", "www.example.org"):
                dlg.target.set(query)
                self.assertFalse(dlg.results)
                self.assertNotIn("命中规则", self.rendered(dlg.table))
                dlg.run.invoke()
                self.assertEqual([v.tag for v in dlg.results], ["LC", "LC"])
                for col in (1, 2):
                    self.assertIn("默认", self.column(dlg.table, col))
                dlg.right.set(opts[self.b, None])
                self.assertEqual([v.tag for v in dlg.results], ["LC", "HOME"])
                self.assertRegex(self.rendered(dlg.notices), "右侧.*未选择组合")
                self.assertNotIn("HY2", self.column(dlg.table, 2))
                self.assertNotIn("开启", self.column(dlg.table, 2))
                dlg.details.invoke()
                self.assertIn("未选择组合", self.expanded_side(dlg, 2))
                self.assertNotIn("跳跃 HY2", self.expanded_side(dlg, 2))
                dlg.right.set(opts[self.a, self.ah])
            dlg.target.set("192.0.2.2/32")
            dlg.run.invoke()
            self.assertFalse(dlg.results)
            self.assertIn("无法", dlg.title_text.get())
            self.assertIn("网段", self.rendered(dlg.notices))
            self.assertFalse(dlg.table.grid_slaves())
            self.assertTrue(dlg.details.instate(["disabled"]))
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
            notices = self.rendered(panel.notices)
            self.assertRegex(notices, "左侧.*待写入")
            self.assertRegex(notices, "右侧.*旧版副本未绑定")
            panel.details.invoke()
            idle()
            self.assertIn("已绑定，待写入", self.expanded_side(panel, 1))
            self.assertIn("未绑定，有旧版副本", self.expanded_side(panel, 2))
            self.assertEqual([item.tag for item in panel.results], ["HOME", "LC"])
            panel.destroy()
        self.assertEqual(original, (fx.snapshot(self.folder), fx.snapshot(self.root)))

    def test_config_summary_and_preview_switch_for_equivalent_business_conditions(self):
        draft = self.pair()
        draft.select(self.b)
        p = deepcopy(draft.p)
        p["default"] = "LC"
        draft.change(p)
        draft.select(self.a)
        p = deepcopy(draft.p)
        editor.edit_rule(p, site("example.org", "LC"), index=1)
        draft.change(p)
        root, app, idle = self.open_gui()
        for home, lc in equivalent_conditions():
            for sid, rows in ((self.a, [home, lc]), (self.b, [lc])):
                app.draft.select(sid)
                p = deepcopy(app.draft.p)
                for rid, row in zip(p["rule_ids"], rows, strict=True):
                    editor.edit_rule(p, row, rid)
                app.draft.change(p)
            app.book.choose(self.a, self.av)
            idle()
            original = fx.snapshot(self.folder), fx.snapshot(self.root)
            panel = compare_ui.show(app.book)
            options = {value: name for name, value in panel.choices.items()}
            panel.left.set(options[self.a, self.av])
            panel.right.set(options[self.b, self.bv])
            for _ in range(2):
                idle()
                self.assertFalse(panel.results)
                self.assertNotIn("仅条件或条数", panel.title_text.get())
                report = panel.title_text.get() + self.rendered(panel.notices)
                for word in ("首条", "动作", "同一目标"):
                    self.assertIn(word, report)
                self.assertNotIn("预计", report)
                self.assertEqual(report.count("同一目标"), 1)
                self.assertEqual("DNS 适用范围" in report, home["ruleType"] == 0)
                panel.target.set("example.org")
                panel.run.invoke()
                idle()
                self.assertEqual([r.tag for r in panel.results], ["HOME", "LC"])
                self.assertIn("左侧预计走家宽", panel.title_text.get())
                self.assertIn("右侧预计走莱卡云", panel.title_text.get())
                self.assertNotIn("同一目标", self.rendered(panel.notices))
                self.assertNotIn("匹配条件不同", self.rendered(panel.notices))
                self.assertIn("最先命中的条件相同", comparison.explain(*panel.sides, *panel.results))
                panel.target.set("")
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
        self.assertRegex(panel.title_text.get(), "左侧.*进程.*不确定")
        self.assertIn("暂时无法确定", self.column(panel.table, 1))
        self.assertIn("莱卡云", self.column(panel.table, 2))
        panel.details.invoke()
        info = self.expanded_side(panel, 1)
        self.assertIn("进程", info)
        self.assertIn("家宽出口", info)
        panel.network.set("udp")
        self.assertFalse(panel.results)
        panel.target.set("2001:db8::1")
        panel.run.invoke()
        self.assertEqual([item.tag for item in panel.results], ["block", "HOME"])
        self.assertIn("阻断", panel.title_text.get())
        self.assertIn("阻断", self.column(panel.table, 1))
        panel.details.invoke()
        self.assertIn("2001:db8", self.expanded_side(panel, 1))
        panel.left.set(labels[(empty, None)])
        self.assertFalse(panel.results)
        self.assertIn("无法", panel.title_text.get())
        self.assertRegex(panel.title_text.get(), "左侧.*无法")
        self.assertRegex(self.rendered(panel.notices), "左侧.*为空")
        self.assertIn("无法预览", self.column(panel.table, 1))
        self.assertIn("家宽", self.column(panel.table, 2))
        self.assertFalse(any(row[-1] for row in panel.view.rows))
        self.assertNotIn("2001:db8", self.rendered(panel.inner))
        self.assertFalse(panel.expanded)
        self.assertFalse(panel.more.winfo_children())
        panel.right.set(labels[(empty, None)])
        self.assertFalse(panel.table.grid_slaves())
        self.assertIn("为空", self.rendered(panel.notices))
        panel.left.set(labels[(self.b, None)])
        self.assertFalse(panel.results)
        self.assertRegex(panel.title_text.get(), "右侧.*无法")
        self.assertRegex(self.rendered(panel.notices), "右侧.*为空")
        self.assertIn("家宽", self.column(panel.table, 1))
        self.assertIn("无法预览", self.column(panel.table, 2))
        panel.details.invoke()
        self.assertIn("为空", self.expanded_side(panel, 2))
        panel.port.set("65536")
        panel.run.invoke()
        self.assertIn("端口", self.rendered(panel.notices))
        self.assertIsNone(panel.view)
        panel.destroy()
