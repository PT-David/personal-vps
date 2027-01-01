"""#19. No public network. Synthetic modes, local test DB, mocked process and HTTPS results."""

import sqlite3
import unittest
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from ipaddress import IPv4Address
from unittest.mock import patch

import books
import editor
import egress
import matcher
import nodes
import policy
import probes
import publish
import sources
import test_modes
import test_multi18 as multi
import verification_ui as ui
import verify_windows as verify
from common import Refused, packed
from test_workbench import site, snapshot


def prepared(view):
    plan = probes.targets(view)
    return editor.probe_draft(view, editor.probe_checks(view, {}, plan), {"socks"})[0]


class Routing(unittest.TestCase):
    def test_first_match_and_opaque_predicates(self):
        domain = probes.LEGACY["LC"]
        hit = dict(type="field", domain=["full:" + domain], outboundTag="LC")
        cases = [
            (dict(domain=["full:example.org"]), True),
            (dict(domain=["domain:example.org"]), True),
            (dict(domain=["domain:icanhazip.com"]), False),
            (dict(domain=["IP", "unrelated"]), False),
            (dict(domain=["keyword:HAZi"]), False),
            (dict(domain=["geosite:private"]), False),
            (dict(domain=["regexp:.*"]), False),
            (dict(protocol=["tls"]), False),
            (dict(inboundTag=["other"]), True),
            (dict(network="udp"), True),
            (dict(port="1-442,444-65535"), True),
            (dict(port="1-443"), False),
            (dict(ip=["192.0.2.0/24"]), False),
            (dict(process=["something"]), False),
            (dict(domain=["full:" + domain], port="80"), True),
            (dict(domain=["full:" + domain], port="443"), False),
        ]
        for branch, safe in cases:
            with self.subTest(branch=branch):
                first = dict(type="field", outboundTag="direct", **branch)
                ready, conflict = probes.proof([(10, first), (22, hit)], {"LC": domain})
                self.assertEqual(ready, {"LC": 2} if safe else {})
                self.assertEqual(conflict, {} if safe else {"LC": (10, "direct")})

    def test_previous_business_rules_keep_working_but_new_helpers_cannot_count_as_business(self):
        for domain in probes.EXTRA:
            with self.subTest(domain=domain):
                p = policy.project()
                jp = egress.add(p, "日本")
                p["rules"] = [site(domain, jp)]
                self.assertTrue(policy.validate(p, {"socks"}))
        p = editor.prepare(policy.project())
        jp = egress.add(p, "日本")
        editor.edit_rule(p, site("example.org", jp))
        p = prepared(p)
        p["rules"][-1]["enabled"] = False
        with self.assertRaisesRegex(Refused, "业务|测试或取参"):
            policy.validate(p, {"socks"})

    def test_stations_stable_and_optional(self):
        p = policy.project()
        p["rules"] = [site("a.example.org", "LC"), site("b.example.org", "HOME")]
        keys = [egress.add(p, f"组 {i}") for i in range(9)]
        for k in keys:
            p["rules"].append(site(f"{k}.example.org", k))
        p["rules"].extend([site("direct.invalid", "direct"), site("deny.invalid", "block")])
        targets = probes.targets(p)
        self.assertEqual(set(targets), {"HOME", "LC", *keys})
        self.assertEqual(len({s for s in targets.values() if s}), len(probes.HOSTS))
        self.assertEqual(len([k for k, s in targets.items() if not s]), 4)
        self.assertEqual({k: targets[k] for k in probes.LEGACY}, probes.LEGACY)
        self.assertTrue(policy.validate(p, {"socks"}))
        # An exact existing opt-in rule keeps its station after unrelated ID order changes.
        tail = sorted(keys)[-1]
        p["rules"].append(site(probes.EXTRA[1], tail))
        self.assertEqual(probes.targets(p)[tail], probes.EXTRA[1])
        self.assertEqual(probes.targets(p), probes.targets(dict(p, rules=list(reversed(p["rules"])))))
        self.assertFalse(
            probes.targets(
                dict(
                    p,
                    default="direct",
                    rules=[
                        dict(site("d.invalid", "HOME"), enabled=False),
                        dict(site("e.invalid", "LC"), ruleType=2),
                        site("a.invalid", "direct"),
                        site("b.invalid", "block"),
                    ],
                )
            )
        )


class Fixture:
    setUp = multi.Multi.setUp
    add_nodes = multi.Multi.add_nodes
    fresh = multi.Multi.fresh
    pair = multi.Multi.pair
    bind = multi.Multi.bind
    open_gui = multi.Multi.open_gui
    edit = multi.Multi.edit
    activate = multi.Multi.activate
    listener = multi.Multi.listener
    four = multi.Multi.four

    def build(self, *, shadow=False, dual=False, prepare=True, extra=0):
        d = self.four()
        test_modes.idle_sampling(self)
        if dual:
            d.select(self.b)
            d.change(prepared(d.p))
            d.select(self.a)
        if extra:
            p = deepcopy(d.p)
            for i in range(extra):
                tag = egress.add(p, "自定义备用出口 " + str(i + 1))
                source = nodes.from_profile(dict(test_modes.profile(1), Port=32000 + i), self.app)
                nid = nodes.put(p, nodes.candidate(source, tag, "线路 " + str(i + 1)), confirmed=True)
                for mid in (self.ah, self.av):
                    p["modes"][mid]["selected"][tag] = nid
                editor.edit_rule(p, site("more" + str(i) + ".example.org", tag))
            d.change(p)
        if prepare:
            d.change(prepared(d.p))
        self.targets = probes.targets(d.p)
        if shadow:
            p = deepcopy(d.p)
            editor.edit_rule(p, site(self.targets[self.jp], "direct"), index=0)
            d.change(p)
        plan = d.plan({self.a, self.b} if dual else {self.a}, True)
        d.publish(plan, plan["eligible"], True)
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            for mid, record in publish.managed(self.folder).items():
                db.execute(
                    "UPDATE ProfileItem SET Remarks=? WHERE IndexId=?",
                    (d.saved["modes"][mid]["name"], record["id"]),
                )
            db.commit()
        self.activate(self.ah)
        self.d = d
        self.addresses = {k: IPv4Address("192.0.2." + str(i)) for i, k in enumerate(self.targets, 21)}
        self.measured = self.addresses.copy()
        self.asked = []
        self.sampled = []
        self.live = self.listener()
        return d

    def hook(self, name, fn):
        p = patch.object(verify, name, side_effect=fn)
        self.addCleanup(p.stop)
        return p.start()

    def simulate(self):
        self.hook("listener", lambda *_: self.live)
        self.hook("reference", self.sample)
        self.hook("query", self.request)

    def sample(self, loc, cfg, tag, domain=None, **kw):
        self.assertEqual(domain or policy.TARGETS[tag], self.targets[tag])
        self.sampled.append(tag)
        return self.value(self.addresses[tag])

    def request(self, host, port, domain):
        self.assertEqual((host, port), ("127.0.0.1", self.port))
        tag = next(k for k, v in self.targets.items() if v == domain)
        self.asked.append(tag)
        return self.value(self.measured[tag])

    def value(self, v):
        if isinstance(v, Exception):
            raise v
        return v

    def open(self, mid=None):
        mid = mid or self.ah
        root, app, idle = self.open_gui()
        app.paint_home(mid)
        app.pick.set(next(k for k, v in app.mode_choices.items() if v == mid))
        app.change_target()
        app.network()
        idle()
        win = root.grab_current()
        self.assertEqual(win.winfo_name(), "network")
        return root, app, idle, win


@unittest.skipUnless(test_modes.CORE, "verified core required")
class Observations(Fixture, unittest.TestCase):
    def test_partial_failure_ambiguity_changed_address_and_history(self):
        self.build()
        self.simulate()
        before = snapshot(self.root.parent)
        root, app, idle, win = self.open()
        self.assertEqual(set(win.tags), set(self.targets))
        self.assertEqual(win.state_info["code"], "ready")
        self.assertEqual(self.asked + self.sampled, [])
        win.start_btn.invoke()
        idle()
        baseline = app.reference
        self.assertEqual(baseline.values, self.addresses)
        win.accept.invoke()
        idle()
        self.assertEqual(app.validation["outcome"], "通过")
        self.assertEqual(ui.verdict(app, self.ah), "符合预期")
        for exc in (ConnectionRefusedError("private"), TimeoutError("private")):
            self.measured[self.jp] = exc
            win.accept.invoke()
            idle()
            self.assertEqual(app.validation["outcome"], "部分完成")
            self.assertEqual(
                app.validation["comparison"],
                {k: verify.FAILED if k == self.jp else verify.MATCH for k in self.targets},
            )
            self.assertEqual(win.ips["comparison"][self.jp].get(), "")
            self.assertIn("日本", win.detail.get())
            self.assertNotIn("private", win.detail.get())
            self.assertNotEqual(ui.verdict(app, self.ah), "符合预期")
            self.assertEqual(set(app.validation["measured"]), self.targets.keys() - {self.jp})
        win.rows.impact(self.jp)
        idle()
        self.assertEqual(root.grab_current().winfo_name(), "exit_detail")
        root.grab_current().destroy()
        idle()
        self.measured[self.jp] = self.addresses[self.us]
        win.accept.invoke()
        idle()
        self.assertEqual(app.validation["outcome"], "无法区分")
        for k in (self.jp, self.us):
            self.assertEqual(win.values["comparison"][k].get(), verify.SAME)
        self.measured[self.jp] = self.addresses[self.jp]
        self.measured["HOME"] = IPv4Address("203.0.113.12")
        win.accept.invoke()
        idle()
        self.assertEqual(app.validation["outcome"], "不一致")
        self.assertIn("地址变化", win.summary.get())
        self.assertIn("保留", win.detail.get())
        self.assertEqual(baseline.values, self.addresses)
        self.assertIs(app.reference, baseline)
        self.assertEqual(self.asked, list(self.targets) * 5)
        self.assertEqual(self.sampled, list(self.targets))
        self.assertEqual(len(app.validation_history), 6)
        win.history_btn.invoke()
        idle()
        self.assertEqual(root.grab_current().winfo_name(), "network_history")
        root.grab_current().destroy()
        idle()
        exported = packed(ui.redacted(app))
        for secret in (
            *map(str, self.addresses.values()),
            *self.targets.values(),
            *self.targets.keys(),
            "203.0.113.12",
            "日常",
            "日本",
            "东京",
            "private",
            baseline.version,
            baseline.config,
        ):
            self.assertNotIn(secret, exported)
        self.assertNotIn("192.0.", packed(app.validation_history))
        self.assertEqual(before, snapshot(self.root.parent))

    def test_missing_shadow_cancel_and_undo(self):
        d = self.build(shadow=True)
        self.simulate()
        self.addresses["HOME"] = TimeoutError()
        before = snapshot(self.root.parent)
        root, app, idle, win = self.open()
        self.assertEqual(win.state_info["conflicts"][self.jp], (1, "direct"))
        self.assertIn("第 1 条", win.rules.get())
        self.assertIn("本机直连", win.rules.get())
        self.assertEqual(win.values["comparison"][self.jp].get(), verify.BLOCKED)
        self.assertEqual(win.values["comparison"]["HOME"].get(), "未请求")
        win.start_btn.invoke()
        idle()
        self.assertEqual(win.values["comparison"]["HOME"].get(), verify.NO_SAMPLE)
        self.assertEqual(win.values["comparison"][self.jp].get(), verify.BLOCKED)
        self.assertFalse(self.asked)
        win.accept.invoke()
        idle()
        self.assertEqual(set(self.asked), {"LC", self.us})
        self.assertEqual(
            app.validation["comparison"],
            {"HOME": verify.NO_SAMPLE, self.jp: verify.BLOCKED, "LC": verify.MATCH, self.us: verify.MATCH},
        )
        self.assertEqual(app.validation["outcome"], "部分完成")
        win.rule_btn.invoke()
        idle()
        preview = root.grab_current()
        self.assertEqual(preview.winfo_name(), "repair_rules")
        preview.destroy()
        idle()
        self.assertEqual(before, snapshot(self.root.parent))
        saved = deepcopy(d.saved)
        win.rule_btn.invoke()
        idle()
        root.grab_current().accept.invoke()
        idle()
        self.assertTrue(app.draft.dirty)
        self.assertEqual(app.p["rules"][0]["outboundTag"], self.jp)
        self.assertEqual(app.p["rules"][1]["outboundTag"], "direct")
        self.assertEqual(app.draft.saved, saved)
        self.assertIsNone(app.reference)
        self.assertFalse(app.tests)
        self.assertEqual(app.draft.project["rule_sets"][self.b], saved["rule_sets"][self.b])
        app.book.undo()
        idle()
        self.assertEqual(app.draft.project, saved)
        self.assertEqual(
            snapshot(self.root),
            {k.relative_to(self.root.name): v for k, v in before.items() if k.parts[0] == self.root.name},
        )

    def test_switch_legacy_pair_and_pending_b(self):
        d = self.build(dual=True)
        self.simulate()
        self.edit(d, self.b, "pending-b.invalid", "direct")
        before = snapshot(self.root.parent)
        root, app, idle, win = self.open()
        win.start_btn.invoke()
        idle()
        win.accept.invoke()
        idle()
        first = app.reference
        self.assertTrue(app.tests)
        win.selection.set("TCP 备用")
        win.changed()
        idle()
        self.assertIsNone(app.reference)
        self.assertFalse(app.tests)
        self.assertTrue(win.accept.instate(["disabled"]))
        self.assertIn("日常", win.activity.get())
        self.assertIn("TCP 备用", win.activity.get())
        self.assertEqual(win.state_info["code"], "other")
        self.assertIn("重启服务", win.loading.get())
        self.assertEqual(self.asked, list(self.targets))
        self.activate(self.av)
        win.local_btn.invoke()
        idle()
        self.assertEqual(win.state_info["code"], "ready")
        self.assertRaises(Refused, verify.compare, self.folder, self.av, first)
        win.start_btn.invoke()
        idle()
        win.accept.invoke()
        idle()
        self.assertEqual(app.validation["outcome"], "通过")
        self.assertEqual(app.reference.mid, self.av)
        for mid in (self.ah, self.av):
            v = books.for_mode(d.saved, mid)
            for host, tag in zip("abcde", ["HOME", "LC", self.jp, self.us, "LC"], strict=True):
                result = matcher.analyze(v, host + ".example.org", 443, "tcp")
                self.assertEqual(result.tag, tag)
                self.assertEqual(result.number, None if host == "e" else "abcd".index(host) + 5)
        self.assertEqual(self.asked, list(self.targets) * 2)
        self.assertEqual(len(app.validation_history), 4)
        self.assertTrue(editor.Draft(self.folder).dirty)
        self.assertEqual(probes.targets(books.for_mode(d.saved, self.bv)), policy.TARGETS)
        self.activate(self.ah)
        self.assertEqual(snapshot(self.root.parent), before)

    def test_shared_custom_alias_cannot_hide_actual_workbench_selection(self):
        d = self.build(dual=True)
        self.simulate()
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            db.execute("UPDATE ProfileItem SET Remarks=? WHERE ConfigType=2", ("同名配置",))
            db.commit()
        before = snapshot(self.root.parent)
        root, app, idle, win = self.open(self.av)
        self.assertEqual(win.state_info["code"], "other")
        self.assertEqual(win.state_info["active"], "同名配置")
        self.assertIn(d.saved["modes"][self.ah]["name"], win.activity.get())
        self.assertIn(d.saved["modes"][self.av]["name"], win.activity.get())
        self.assertIn(d.saved["modes"][self.ah]["name"], app.active_summary)
        self.assertTrue(win.accept.instate(["disabled"]))
        self.assertFalse(self.asked or self.sampled)
        self.assertEqual(before, snapshot(self.root.parent))

    def test_listener_change_while_sampling_cannot_supply_a_new_baseline(self):
        self.build()
        self.simulate()

        def swap(*args):
            ip = self.sample(*args)
            address, pid, stamp = self.live
            self.live = address, pid + 1, stamp
            verify.rows.return_value = [(address, self.port, pid + 1)]
            return ip

        with patch.object(verify, "reference", side_effect=swap):
            with self.assertRaisesRegex(verify.Gate, "取样|监听进程"):
                verify.establish(self.folder, self.ah)
        self.assertEqual(len(self.sampled), 1)
        self.assertFalse(self.asked)

    def test_shared_expected_ip_is_not_a_pass_even_with_distinct_results(self):
        self.build()
        self.simulate()
        self.addresses[self.us] = self.addresses[self.jp]
        ref = verify.establish(self.folder, self.ah)
        self.assertEqual(
            verify.compare(self.folder, self.ah, ref),
            {k: verify.SAME if k in (self.jp, self.us) else verify.MATCH for k in self.targets},
        )
        attacks = [
            replace(ref, targets=policy.TARGETS),
            replace(ref, targets=None),
            replace(ref, targets=dict(self.targets, LC="other.invalid")),
            replace(ref, created=ref.created - 1801),
            replace(ref, config="new"),
        ]
        self.asked.clear()
        for stale in attacks:
            self.assertRaises(Refused, verify.compare, self.folder, self.ah, stale)
        self.assertFalse(self.asked)

    def test_reload_version_or_copy_change_aborts_without_publishing_ips(self):
        self.build()
        self.simulate()
        ref = verify.establish(self.folder, self.ah)
        old = self.live
        original = self.copies[self.ah].read_bytes()

        def reload():
            self.live = (old[0], old[1] + 1, old[2])

        def rewrite():
            self.copies[self.ah].write_bytes(self.copies[self.bv].read_bytes())

        for change in (reload, lambda: self.activate(self.av), rewrite):
            seen = {}
            self.live = old
            self.activate(self.ah)
            self.asked.clear()

            def switch(*args):
                result = self.request(*args)
                if len(self.asked) == 1:
                    change()
                return result

            with patch.object(verify, "query", side_effect=switch):
                with self.assertRaises(Refused):
                    verify.compare(self.folder, self.ah, ref, on_ip=lambda k, v: seen.update({k: v}))
            self.copies[self.ah].write_bytes(original)
            self.assertEqual(seen, {})
            self.assertEqual(len(self.asked), 1)
        self.activate(self.ah)
        with patch.object(
            verify, "reference", side_effect=lambda *args: (self.activate(self.av), self.sample(*args))[1]
        ):
            self.assertRaises(Refused, verify.establish, self.folder, self.ah)

    def test_more_than_four_rows_scroll_and_absent_station_does_not_probe(self):
        self.build(extra=5)
        self.simulate()
        root, app, idle, win = self.open()
        win.geometry("860x560")
        idle()
        self.assertEqual(len(win.tags), 9)
        self.assertLess(win.rows.canvas.yview()[1], 1.0)
        last = win.rows.labels[list(win.tags)[-1]].master
        first = last.winfo_children()[0]
        first.focus_force()
        idle()
        self.assertGreater(win.rows.canvas.yview()[0], 0.0)
        win.start_btn.invoke()
        idle()
        win.accept.invoke()
        idle()
        supported = {k for k, v in self.targets.items() if v}
        self.assertEqual(len(supported), len(probes.HOSTS))
        self.assertEqual(set(self.asked), supported)
        self.assertEqual(set(self.sampled), supported)
        self.assertEqual(app.validation["outcome"], "部分完成")
        self.assertEqual(list(app.validation["comparison"].values()).count(verify.NO_STATION), 2)

    def test_predisplay_change_passive_guard_and_invalidated_source(self):
        import time

        self.build()
        self.simulate()
        root, app, idle, win = self.open()
        win.start_btn.invoke()
        idle()
        address, pid, stamp = self.live
        self.live = (address, pid + 1, stamp)
        win.accept.invoke()
        idle()
        self.assertFalse(self.asked)
        self.assertEqual(app.validation["code"], "reload")
        win.local_btn.invoke()
        idle()
        win.accept.invoke()
        idle()
        self.assertEqual(app.validation["outcome"], "通过")
        measurements = self.asked.copy()

        def check():
            ui.guard(app, win)
            end = time.monotonic() + 6
            while app.checking_result and time.monotonic() < end:
                idle()
                time.sleep(0.03)
            self.assertFalse(app.checking_result)
            self.assertEqual(measurements, self.asked)

        check()
        self.assertIn(self.ah, app.tests)
        self.activate(self.av)
        check()
        self.assertFalse(app.tests)
        self.assertIsNone(app.reference)
        self.assertTrue(win.accept.instate(["disabled"]))
        self.assertFalse(any(var.get() for var in win.ips["comparison"].values()))
        self.assertEqual(ui.verdict(app, self.ah), "需重验")
        self.assertIn("失效", win.summary.get())
        self.assertTrue(app.validation_history)
        self.activate(self.ah)
        win.local_btn.invoke()
        idle()
        win.start_btn.invoke()
        idle()
        win.accept.invoke()
        idle()
        self.assertIn(self.ah, app.tests)
        measurements = self.asked.copy()
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            db.execute("UPDATE ProfileItem SET Password='changed' WHERE IndexId='5'")
            db.commit()
        check()
        self.assertFalse(app.reference)
        self.assertFalse(app.tests)
        self.assertNotIn("符合预期", packed(ui.redacted(app)))

    def japan_preview(self):
        d = self.build()
        self.edit(d, self.b, "pending.example.org", "block")
        d.select(self.a)
        view = deepcopy(d.p)
        key = view["modes"][self.ah]["selected"][self.jp]
        node = view["nodes"][key]
        outbound = deepcopy(node["outbound"])
        outbound["settings"]["port"] = 13210
        nodes.put(view, nodes.candidate(outbound, self.jp, "东京 · 新线路"), key, confirmed=True)
        d.change(view)
        before = snapshot(self.root.parent)
        root, app, idle = self.open_gui()
        app.paint_home(self.ah)
        app.preview_scope(set(), True)
        idle()
        win = root.grab_current()
        self.assertEqual(win.winfo_name(), "publish")
        return win, idle, view, before

    def test_japan_only_changes_list_both_modes_with_rule_numbers_not_b(self):
        win, idle, view, before = self.japan_preview()
        self.assertEqual(set(win.plan["changed"]), {self.ah, self.av})
        self.assertIn("日本", win.effect)
        self.assertIn("第 7 条", win.effect)
        self.assertIn("c.example.org", win.effect)
        self.assertNotIn("a.example.org", win.effect)
        details = win.details()
        self.assertIn("东京 · 新线路", details)
        self.assertIn("日常", details)
        self.assertIn("TCP 备用", details)
        self.assertIn("社交", win.deferred)
        self.assertEqual(details.count("c.example.org"), 2)
        self.assertEqual(details.count("第 7 条"), 2)
        self.assertNotIn("a.example.org", details)
        self.assertNotIn("13210", details)
        win.destroy()
        idle()
        self.assertEqual(snapshot(self.root.parent), before)
        self.assertIn("默认出口", egress.impact(view, "LC"))
        self.assertIn("未命中", egress.impact(view, "LC"))
        view["rules"].append(dict(enabled=True, outboundTag=self.jp, ip=["192.0.2.0/24"]))
        self.assertIn("运行条件", egress.impact(view, self.jp))
