"""Issue #18. Disposable dual-project upgrade, four exits and isolated publication."""

import unittest
from copy import deepcopy
from unittest.mock import patch

import books
import compose
import editor
import egress
import nodes
import policy
import publish
import test_modes
import test_workbench as fx
import verification_ui
import verify_windows
from common import Refused, atomic, packed


class Identities(unittest.TestCase):
    def test_custom_registry_is_optional_and_reversible(self):
        p = policy.project()
        old = books.upgrade(p, "example")
        sid = next(iter(old["rule_sets"]))
        self.assertNotIn("exits", old)
        new = deepcopy(old)
        a = egress.add(new, "日本 · 东京")
        b = egress.add(new, "日本 · 大阪")
        self.assertNotEqual(a, b)
        for value in (
            "   ",
            "DIRECT",
            "阻断",
            "全部出口",
            "家宽",
            "日本 · 东京",
            "ｐｒｏｘｙ",
            "LC",
            "dns-module",
            a,
        ):
            self.assertRaises(Refused, egress.add, new, value)
        egress.rename(new, "HOME", "台湾家宽")
        egress.rename(new, a, "东京 2")
        self.assertEqual(books.reverse(new, books.delta(old, new, sid)), old)
        self.assertRaises(Refused, egress.remove, new, "HOME")
        egress.remove(new, a)
        egress.remove(new, b)
        egress.rename(new, "HOME", "家宽出口")
        self.assertEqual(new, old)

    def test_project_local_import_only_maps_stable_ids_or_explicit_choices(self):
        p = books.prepare(policy.project())
        jp = egress.add(p, "日本")
        p["default"] = jp
        editor.edit_rule(p, fx.site("c.example.org", jp))
        copied = policy.export_rules(p)
        self.assertEqual(copied["exits"], {jp: "日本"})
        self.assertNotIn("nodes", copied)
        egress.rename(p, jp, "东京")
        own, _ = editor.imported(p, copied, "demo", "AsIs", {}, True)
        self.assertEqual(own["rules"], p["rules"])
        self.assertEqual(egress.labels(own)[jp], "东京")
        b = books.prepare(policy.project())
        other = egress.add(b, "日本")
        self.assertRaises(Refused, editor.imported, b, copied, "demo", "AsIs", {}, True)
        mapped, _ = editor.imported(b, copied, "demo", "AsIs", {jp: other}, True)
        self.assertEqual(mapped["rules"][0]["outboundTag"], other)
        self.assertEqual(mapped["default"], other)
        for key in ("direct", "block", "HOME", "LC", "dns", "proxy", "dns-module"):
            self.assertRaises(Refused, policy.import_plan, dict(copied, exits={key: "日本"}))
        alone = dict(copied, rules=[fx.site("b.example.org", "proxy")])
        self.assertRaises(Refused, editor.imported, b, alone, "demo", "AsIs", {}, True)
        mapped, _ = editor.imported(b, alone, "demo", "AsIs", {jp: other}, True)
        self.assertEqual(mapped["rules"][0]["outboundTag"], "LC")
        self.assertEqual(mapped["default"], other)
        self.assertRaises(
            Refused, editor.imported, b, [fx.site("c.example.org", other)], "demo", "AsIs", {}, True
        )
        self.assertRaises(
            Refused, editor.imported, b, copied, "demo", "AsIs", {"proxy": "HOME", jp: other}, True
        )


@unittest.skipUnless(test_modes.CORE, "verified Xray required")
class Multi(unittest.TestCase):
    setUp = fx.Workbench.setUp
    add_nodes = fx.Workbench.add_nodes
    fresh = fx.Workbench.fresh
    pair = fx.Workbench.pair
    bind = fx.Workbench.bind
    open_gui = fx.Workbench.open_gui
    edit = fx.Workbench.edit
    activate = fx.Workbench.activate
    listener = fx.Workbench.listener

    def four(self, missing=False):
        d = self.pair()
        d.select(self.a)
        p = deepcopy(d.p)
        egress.rename(p, "HOME", "台湾家宽")
        self.jp = egress.add(p, "日本")
        self.us = egress.add(p, "美国")
        daily, backup = (p["modes"][m]["selected"] for m in (self.ah, self.av))

        def add(tag, index, alias):
            ob = nodes.from_profile(test_modes.profile(index), self.app)
            return nodes.put(p, nodes.candidate(ob, tag, alias), confirmed=True)

        daily["HOME"] = add("HOME", 4, "台北 · 住宅")
        daily[self.us] = add(self.us, 3, "西雅图 · 日常")
        daily[self.jp] = add(self.jp, 1, "东京 · 通用")
        backup[self.us] = add(self.us, 2, "西雅图 · 备用")
        if not missing:
            backup[self.jp] = daily[self.jp]
        p["modes"][self.ah]["name"] = "日常"
        p["modes"][self.av]["name"] = "TCP 备用"
        p["nodes"][daily["LC"]]["alias"] = "莱卡云 · 跳跃"
        p["nodes"][backup["LC"]]["alias"] = "莱卡云 · 备用"
        p["nodes"][backup["HOME"]]["alias"] = "台北 · 备用"
        p["rules"], p["rule_ids"], p["origins"] = [], [], {}
        for letter, tag in zip("abcd", ["HOME", "LC", self.jp, self.us], strict=True):
            editor.edit_rule(
                p, dict(fx.site(letter + ".example.org", tag), remarks="网站 " + letter.upper())
            )
        d.change(p)
        return d

    def test_missing_does_not_block_independent_b_and_never_uses_old_copies(self):
        d = self.four(True)
        bad = fx.snapshot(self.root.parent)
        with self.assertRaises(Refused) as cm:
            d.plan({self.a}, True)
        for word in ("日本", "第 3 条", "TCP 备用"):
            self.assertIn(word, str(cm.exception))
        self.assertEqual(bad, fx.snapshot(self.root.parent))
        d = editor.Draft(self.folder)
        self.assertEqual(egress.missing(d.p, d.p["modes"][self.av]), (self.jp,))
        self.edit(d, self.b, "new.example.org", "block")
        b = d.plan({self.b}, False)
        self.assertEqual(b["changed"], [self.bv])
        d.publish(b, [self.bv], True)
        self.assertNotIn("exits", d.saved)
        d.select(self.a)
        self.assertRaises(Refused, d.plan, {self.a}, True)
        self.assertIn(self.jp, d.p["exits"])

    def test_scope_reopen_catch_up_failure_and_stale_preview(self):
        d = self.four()
        self.activate(self.bv)
        before = fx.snapshot(self.root)
        old = publish.managed(self.folder)
        active = publish.state(self.folder)
        self.edit(d, self.b, "pending.example.org", "block")
        stale = d.plan({self.a}, True)
        d.select(self.a)
        p = deepcopy(d.p)
        egress.rename(p, self.us, "美国 · 西部")
        d.change(p)
        self.assertRaises(Refused, d.publish, stale, [self.av], True)
        self.assertEqual(before, fx.snapshot(self.root))
        plan = d.plan({self.a}, True)
        self.assertEqual(set(plan["eligible"]), {self.av, self.ah})
        written = []

        def fail_second(path, data):
            if path in (self.copies[self.av], self.copies[self.ah]):
                written.append(path)
                if len(written) == 2:
                    raise PermissionError()
            atomic(path, data)

        draft = (self.folder / "draft.json").read_bytes()
        with patch("publish.atomic", side_effect=fail_second):
            with self.assertRaisesRegex(Refused, "已恢复"):
                d.publish(plan, [self.ah, self.av], True)
        self.assertEqual(len(written), 2)
        self.assertEqual(before, fx.snapshot(self.root))
        self.assertEqual(active, publish.state(self.folder))
        self.assertEqual(old, publish.managed(self.folder))
        self.assertEqual((self.folder / "draft.json").read_bytes(), draft)
        plan = d.plan({self.a}, True)
        d.publish(plan, [self.ah], True)
        self.assertEqual(publish.scan(self.folder)[self.av]["status"], "outdated")
        d = editor.Draft(self.folder)
        d.select(self.a)
        self.assertEqual(d.pending(), ({self.b}, False))
        self.assertIn("pending.example.org", packed(d.project))
        self.assertNotIn("pending.example.org", packed(d.saved))
        version = publish.state(self.folder)
        plan = d.plan({self.a}, False)
        self.assertFalse(plan["changed"])
        self.assertEqual(plan["outstanding"], [self.av])
        d.publish(plan, [self.av], True)
        d.publish(d.plan({self.a}, False), [], True)
        self.assertEqual(publish.state(self.folder), version)
        self.assertEqual(publish.managed(self.folder)[self.bv], old[self.bv])
        after = fx.snapshot(self.root)
        for path, data in before.items():
            if self.root / path not in (self.copies[self.av], self.copies[self.ah]):
                self.assertEqual(after[path], data)
        self.assertEqual(publish.scan(self.folder)[self.av]["status"], "bound")

    def test_no_lc_has_explicit_dns_and_registry_does_not_generate_extra_modes(self):
        d = self.four()
        configured = compose.generate(d.project)
        self.assertEqual(set(configured), {self.av, self.ah, self.bv})
        self.assertEqual(configured[self.bv], compose.generate(d.saved)[self.bv])
        for mode in (self.ah, self.av):
            cfg = configured[mode]
            tags = {ob["tag"] for ob in cfg["outbounds"]}
            self.assertEqual(tags, {"LC", "HOME", self.jp, self.us, "direct", "block"})
            for ob in cfg["outbounds"]:
                self.assertEqual("udphop" in packed(ob), mode == self.ah and ob["tag"] == "LC")
        p = deepcopy(d.p)
        jp = p["modes"][self.ah]["selected"][self.jp]
        p.update(
            modes={},
            default=self.jp,
            rules=[fx.site("a.example.org", self.jp), fx.site("other.example.org", "block")],
        )
        mid = policy.put_mode(p, "只有日本", {self.jp: jp})
        cfg = compose.generate(p)[mid]
        self.assertEqual(cfg["outbounds"][0]["tag"], self.jp)
        tags = {ob["tag"] for ob in cfg["outbounds"]}
        self.assertNotIn("LC", tags)
        self.assertTrue(all(r["outboundTag"] in tags for r in cfg["routing"]["rules"]))
        self.assertEqual(cfg["routing"]["rules"][-1]["outboundTag"], self.jp)
        p["default"] = "direct"
        self.assertEqual(compose.generate(p)[mid]["routing"]["rules"][-1]["outboundTag"], self.jp)
        with self.assertRaises(Refused):
            egress.remove(p, self.jp)

    def test_four_egress_does_not_reuse_double_verification(self):
        d = self.four()
        d.publish(d.plan({self.a}, True), [self.av, self.ah], True)
        self.activate(self.ah)
        with (
            patch("verify_windows.query", side_effect=AssertionError),
            patch("verify_windows.reference", side_effect=AssertionError),
            patch("verify_windows.listener", return_value=self.listener()),
        ):
            for mid in (self.av, self.ah):
                self.assertTrue(verification_ui.supported(d.saved, mid))
                self.assertRaises(Refused, verify_windows.compare, self.folder, mid, None)
            self.assertTrue(verification_ui.supported(d.saved, self.bv))
            root, app, idle = self.open_gui()
            app.tests[self.ah] = "符合预期"
            app.paint_home(self.ah)
            app.pick.set("日常")
            app.change_target()
            app.check.invoke()
            idle()
            self.assertEqual(app.codes[self.ah], "ready")
            self.assertEqual(app.modes.item(self.ah, "values")[7], "未核验")
            self.assertFalse(app.advanced_test.instate(["disabled"]))
            app.network()
            idle()
            self.assertFalse(app.reference)
            self.assertTrue(root.grab_current().accept.instate(["disabled"]))
            self.assertNotIn("符合预期", packed(verification_ui.redacted(app)))

    def test_missing_dialog_repair_and_preview_cancellation(self):
        self.four(True)
        root, app, idle = self.open_gui()
        app.paint_home(self.av)
        before = fx.snapshot(self.root.parent)
        app.preview_scope({self.a}, True)
        idle()
        win = root.grab_current()
        self.assertEqual(win.winfo_name(), "missing_routes")
        self.assertEqual(win.table.item("0", "values")[2:4], ("日本", "第 3 条"))
        win.accept.invoke()
        idle()
        combo = root.grab_current()
        self.assertEqual(combo.name.get(), "TCP 备用")
        combo.vless.invoke()
        idle()
        self.assertIn(self.jp, combo.chosen())
        combo.destroy()
        idle()
        self.assertEqual(before, fx.snapshot(self.root.parent))
        self.assertFalse(app.error)
