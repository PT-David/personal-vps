"""#32. Isolated project files and simulated observations. No real adapter or traffic core."""

import unittest
from unittest.mock import patch

import editor
import inbound_check
import native_tun
import publish
import sources
import test_modes
import test_save30
import variants
import verify_windows as verify
from common import Refused, atomic, file_json, packed
from test_workbench import snapshot


@unittest.skipUnless(test_modes.CORE, "pinned core required")
class Switch(unittest.TestCase):
    def setUp(self):
        self.x, self.child = test_save30.setup("bound", "baseline")
        self.addCleanup(self.x.doCleanups)
        self.x.d = editor.Draft(self.x.folder)

    def check(self, expected, reason="", *, same=True):
        import single_core

        x = self.x
        before = snapshot(x.folder.parent)
        with patch(
            "subprocess.Popen",
            side_effect=AssertionError("no core, proxy or other process"),
        ):
            result = single_core.audit(x.d, self.child)
        self.assertEqual(result["state"], expected, result)
        self.assertIn(reason, result["next"])
        if same:
            self.assertEqual(snapshot(x.folder.parent), before)
        self.assertNotIn(str(x.folder.parent), packed(result))
        self.assertNotIn(x.copies[x.hy].name, packed(result))
        self.assertIn("普通版", result["back"])
        self.assertIn("路由", result["back"])
        return result

    def native(self):
        x = self.x
        x.app["TunModeItem"]["EnableTun"] = True
        x.activate(self.child)
        x.family.return_value = native_tun.Families(True, True, False, True)

    def test_ordinary_native_ordinary_and_return_from_unrelated(self):
        x = self.x
        result = self.check("ordinary")
        self.assertEqual(result["ports"], "2 / 2 同一进程")
        self.assertIn("普通版", result["active"])
        self.assertEqual(result["adapter"], "未见在用")
        self.native()
        result = self.check("native")
        self.assertIn("接管未验证", result["headline"])
        self.assertEqual(result["adapter"], "见在用")
        x.d = editor.Draft(x.folder)
        self.check("native")
        x.app["TunModeItem"]["EnableTun"] = False
        x.family.return_value = native_tun.Families(True, True, False, False)
        x.activate(x.hy)
        self.check("ordinary")
        x.activate(x.hop)
        self.check("blocked", "对应的普通版")
        x.activate(x.hy)
        self.check("ordinary")

    def test_switch_does_not_prove_static_entries_or_adapter_state(self):
        x = self.x
        x.app["TunModeItem"]["EnableTun"] = True
        x.activate(x.hy)
        self.check("blocked", "已开")
        self.native()
        x.app["TunModeItem"]["EnableTun"] = False
        x.activate(self.child)
        self.check("blocked", "已关")
        self.native()
        x.family.return_value = native_tun.Families(True, True, False, False)
        self.check("blocked", "网卡")
        x.family.return_value = native_tun.Families(True, True, False, None)
        self.check("blocked", "网卡")
        x.app["TunModeItem"]["EnableTun"] = False
        x.activate(x.hy)
        x.family.return_value = native_tun.Families(True, True, False, True)
        self.check("blocked", "网卡")
        x.family.return_value = native_tun.Families(True, True, False, False, True)
        self.check("blocked", "其他隧道")

    def test_refuse_on_extra_front_unknown_unreadable_or_competing_listener(self):
        x = self.x
        for label in (inbound_check.EXTRA, inbound_check.FRONT, "未核实"):
            x.front.return_value = label
            self.check("blocked", "进程")
            self.assertRaises(Refused, variants.check_source, x.folder, x.hy)
            self.assertNotEqual(verify.inspect_mode(x.folder, x.hy)["code"], "ready")
        x.front.return_value = inbound_check.CLEAN
        real = x.listener()
        for reply in (
            ("127.0.0.1", 88, real[2]),
            ("127.0.0.1", 77, real[2] + 1),
            PermissionError(),
        ):

            def observed(port, *_):
                if port == x.port:
                    return real
                if isinstance(reply, Exception):
                    raise reply
                return reply

            with self.subTest(reply=reply):
                x.seen.side_effect = observed
                self.check("blocked", "监听")
                self.assertRaises(Refused, variants.check_source, x.folder, x.hy)
        x.seen.side_effect = PermissionError()
        self.check("blocked", "监听")

    def test_recheck_detects_generation_change_between_reads_and_stopped_startup(self):
        x = self.x

        def changed(*_):
            x.activate(x.hop)
            return inbound_check.CLEAN

        x.front.side_effect = changed
        self.check("blocked", "变化", same=False)
        x.front.side_effect = None
        x.activate(x.hy)
        sources.live_path(x.root).unlink()
        self.check("blocked", "运行文件")
        x.activate(x.hy)
        self.check("ordinary")

    def test_reused_pid_same_artifacts_never_counted_as_stable(self):
        x = self.x
        initial = x.listener()

        def move(*_):
            x.seen.return_value = (*initial[:2], initial[2] + 50)
            return inbound_check.CLEAN

        x.seen.return_value = initial
        x.front.side_effect = move
        self.check("blocked", "监听")

    def test_rule_change_stale_copy_and_deferred_sibling_stop_only_the_switch(self):
        x = self.x
        test_save30.edit(x.d)
        self.check("blocked", "草稿")
        x.d.publish(x.d.plan(), [x.hy], True)
        x.activate(x.hy)
        self.check("blocked", "待写入")
        x.d.publish(x.d.plan(), [self.child], True)
        self.check("ordinary")
        test_save30.environment(x, "mtu")
        self.check("blocked", "重新核对")
        test_save30.edit(x.d, "edited.example")
        x.d.publish(x.d.plan(), [x.hy], True)
        x.activate(x.hy)
        self.check("blocked", "重新核对")
        self.assertEqual(verify.inspect_mode(x.folder, x.hy)["code"], "ready")

    def test_one_rule_edit_preserves_control_order_and_business_across_all_three_pairs(
        self,
    ):
        from copy import deepcopy
        import books
        import matcher
        import policy
        from test_workbench import site

        x = self.x
        for mid in (x.vl, x.hop):
            x.activate(mid)
            x.add(mid)
        view = deepcopy(x.d.p)
        rows = [
            dict(enabled=True, network="udp", port="443", outboundTag="block"),
            site("home.example", "HOME"),
            dict(
                enabled=True,
                domain=["domain:office.example"],
                ruleType=1,
                outboundTag="LC",
            ),
            dict(enabled=True, ip=["2001:db8::/32"], outboundTag="HOME"),
            dict(
                enabled=True,
                port="9101",
                process=["synthetic.exe"],
                outboundTag="block",
            ),
            dict(enabled=True, port="9007", inboundTag=["socks"], outboundTag="HOME"),
        ]
        for i, rule in enumerate(rows):
            editor.edit_rule(view, rule, index=i)
        x.d.change(view)
        plan = x.d.plan()
        self.assertEqual(len(plan["changed"]), 6)
        x.d.publish(plan, [], True)
        directory, p, info = publish.current(x.folder)
        files = publish.anchors(directory, info)
        for mid in (x.vl, x.hy, x.hop):
            child = variants.related(p, mid)
            a, b = files[mid], files[child]
            self.assertEqual(
                a["outbounds"],
                [item for item in b["outbounds"] if item["tag"] != "dns"],
            )
            self.assertEqual(a["dns"], b["dns"])
            self.assertEqual(b["routing"]["rules"][:5], native_tun.guard_rules())
            saved = books.for_mode(p, mid)
            expected = policy.compile_rules(
                saved["rules"],
                {k: k for k in ("HOME", "LC", "direct", "block")},
                {"socks", "socks2"},
            )
            self.assertEqual(a["routing"]["rules"][: len(expected)], expected)
            self.assertEqual(b["routing"]["rules"][-len(expected) :], expected)
            self.assertEqual(
                b["routing"]["rules"][5 : -len(expected)],
                a["routing"]["rules"][len(expected) :],
            )
            self.assertEqual(a["outbounds"][0]["tag"], saved["default"])
            self.assertEqual(
                b["inbounds"][-1]["settings"]["autoSystemWfpBlockLeak"],
                ["dns", "misconfigtun"],
            )
            for dest, port, net, tag in (
                ("home.example", 443, "tcp", "HOME"),
                ("a.office.example", 80, "tcp", "LC"),
                ("192.0.2.1", 80, "tcp", "direct"),
                ("2001:db8::1", 8443, "tcp", "HOME"),
                ("192.0.2.1", 443, "udp", "block"),
                ("home.example", 443, "udp", "block"),
                ("198.51.100.9", 443, "tcp", "LC"),
                ("unknown.invalid", 443, "tcp", None),
                ("198.51.100.9", 9101, "tcp", None),
                ("198.51.100.9", 9007, "tcp", None),
            ):
                for key in (mid, child):
                    result = matcher.analyze(books.for_mode(p, key), dest, port, net)
                    self.assertEqual(result.tag, tag, (dest, port, result))
                    if dest == "unknown.invalid":  # unresolved IPv4/6 conditions come before fallback
                        self.assertEqual([item.tag for item in result.path], ["HOME", "direct", "LC"])
        self.assertTrue(
            all(publish.scan(x.folder)[k]["status"] == "outdated" for k in files)
        )

    def test_static_other_copy_drift_and_unavailable_binding(self):
        x = self.x
        old = x.copies[self.child].read_bytes()
        cfg = file_json(x.copies[self.child])
        cfg["routing"]["rules"].pop(0)
        atomic(x.copies[self.child], cfg)
        self.check("blocked", "绑定")
        x.copies[self.child].write_bytes(old)
        publish.unbind(x.folder, [self.child], True)
        self.check("blocked", "绑定")

    def test_bad_active_shape_and_partial_coverage_cannot_pass(self):
        self.native()
        x = self.x
        path = sources.live_path(x.root)
        old = file_json(path)
        for change in ("partial", "guard", "extra"):
            live = file_json(x.copies[self.child])
            if change == "partial":
                live["inbounds"][-1]["settings"]["autoSystemRoutingTable"].append(
                    "2001:db8::/64"
                )
            elif change == "guard":
                del live["routing"]["rules"][0]
            else:
                live["inbounds"].append(live["inbounds"][-1])
            atomic(path, live)
            self.check("blocked")
        atomic(path, old)
        self.check("native")

    def test_passive_validation_and_home_diagnostics_do_not_promote_extra_cores(self):
        x = self.x
        from unittest.mock import patch

        info = verify.inspect_mode(x.folder, x.hy)
        self.assertEqual(info["code"], "ready")
        with patch(
            "subprocess.Popen", side_effect=AssertionError("passive observation")
        ):
            self.assertTrue(
                verify.unchanged(x.folder, x.hy, info["version"], info["runtime"])
            )
        x.front.return_value = inbound_check.EXTRA
        with patch.object(verify, "owner", return_value=x.seen.return_value):
            info, runtime = verify.inspect_all(x.folder, x.d.saved["location"])
        self.assertIsNone(runtime)
        self.assertFalse(any(m["loaded"] for m in info["modes"]))
        self.assertIn("其他核心", info["inboundCheck"]["summary"])

    def test_pair_panel_both_entries_rechecks_without_restarting(self):
        import test_workbench

        x = self.x
        root, app, idle = test_workbench.Workbench.open_gui(x)
        before = snapshot(x.folder.parent)
        for mid in (self.child, x.hy):
            app.paint_home(mid)
            app.mode_details()
            idle()
            dialog = root.grab_current()
            self.assertEqual(
                "recheck_tun" in dialog.actions.children, mid == self.child
            )
            dialog.actions.children["audit_pair"].invoke()
            idle()
            card = root.grab_current()
            self.assertEqual(card.winfo_name(), "pair_check")
            self.assertEqual(card.result["state"], "ordinary")
            x.front.return_value = inbound_check.EXTRA
            card.actions.children["repeat_audit"].invoke()
            idle()
            card = root.grab_current()
            self.assertEqual(card.result["state"], "blocked")
            card.accept.invoke()
            idle()
            x.front.return_value = inbound_check.CLEAN
        self.assertEqual(snapshot(x.folder.parent), before)

    def test_running_legacy_native_files_prevent_actual_sampling_even_with_switch_off(self):
        self.native()
        x = self.x
        x.app["TunModeItem"]["EnableTun"] = False
        x.activate(self.child)
        with patch("subprocess.Popen", side_effect=AssertionError("no sampling core")):
            with self.assertRaisesRegex(Refused, "单核心"):
                verify.reference(x.d.saved["location"], file_json(x.copies[self.child]), "LC")

    def test_sampling_will_not_race_a_paired_client(self):
        x = self.x
        with patch.object(
            verify, "reference", side_effect=AssertionError("no sampling core")
        ), patch.object(verify, "rows", return_value=[("127.0.0.1", x.port, 77)]):
            with self.assertRaisesRegex(Refused, "单核心"):
                verify.establish(x.folder, x.hy)
            self.native()
            with self.assertRaisesRegex(Refused, "单核心"):
                verify.establish(x.folder, self.child)


class Input(unittest.TestCase):
    def test_strict_unused_preport_and_known_competing_adapters(self):
        import single_core

        for port in (None, 0):
            self.assertTrue(publish.no_front(port))
        for port in ("0", -1, 1, 0.0, False, True, [], {}):
            self.assertFalse(publish.no_front(port))
        self.assertEqual(
            native_tun.devices([("Xray_Tun", "Wintun Userspace Tunnel")]), (True, False)
        )
        self.assertEqual(
            native_tun.devices([("Xray_Tun", ""), ("xray_tun", "")]), (True, True)
        )
        self.assertEqual(
            native_tun.devices([("vpn", "Wintun Userspace Tunnel")]), (False, True)
        )
        self.assertEqual(
            native_tun.devices([("Ethernet", "Hyper-V Virtual Ethernet Adapter")]),
            (False, False),
        )
        self.assertEqual(single_core.entries({"inbounds": []}), "未核实")
        self.assertEqual(single_core.entries(None), "未核实")
