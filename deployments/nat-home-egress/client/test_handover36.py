"""Reproduce the common halfway state in both directions with synthetic observations only."""

import unittest
from unittest.mock import patch

import editor
import inbound_check
import native_tun
import single_core
import test_modes
import test_save30
import test_workbench
import verify_windows as verify
from common import Refused, packed


@unittest.skipUnless(test_modes.CORE, "pinned core required")
class Handover(unittest.TestCase):
    def fixture(self, state="bound"):
        x, child = test_save30.setup(state, "baseline")
        self.addCleanup(x.doCleanups)
        x.d = editor.Draft(x.folder)
        return x, child

    def current(self, x, mid, switch, device=False):
        x.app["TunModeItem"]["EnableTun"] = switch
        x.activate(mid)
        x.family.return_value = native_tun.Families(True, True, False, device)

    def test_same_middle_state_going_in_or_out_requires_an_explicit_choice(self):
        x, child = self.fixture()
        for prior in (x.hy, child):
            self.current(x, prior, prior == child, prior == child)
            single_core.audit(x.d, child)
            self.current(x, x.hy, True)
            before = test_workbench.snapshot(x.folder.parent)
            with patch.object(verify, "owner", return_value=x.seen.return_value):
                card = single_core.audit(x.d, x.hy)
                report, runtime = verify.inspect_all(x.folder, None)
                info = verify.inspect_mode(x.folder, x.hy)
            self.assertEqual(card["state"], "blocked")
            self.assertTrue(card["canEnter"], card)
            self.assertIn("已开", card["next"])
            self.assertIn("未接管", card["headline"])
            self.assertIn("准备进入", card["next"])
            self.assertIn("准备退出", card["next"])
            self.assertIn("选对应的 TUN 版", card["next"])
            self.assertEqual(card["ports"], "2 / 2 同一进程")
            self.assertEqual(report["inboundCheck"]["switch"]["kind"], "middle")
            self.assertIn("准备退出", report["inboundCheck"]["action"])
            self.assertEqual(info["code"], "transition")
            with self.assertRaisesRegex(Refused, "未接管"):
                verify.running(x.folder, x.hy)
            with self.assertRaises(Refused):
                x.d.plan()
            self.assertEqual(before, test_workbench.snapshot(x.folder.parent))

    def test_no_target_unbound_stale_and_pending_never_offer_activation(self):
        for state in ("three", "unbound_after", "bound"):
            x, child = self.fixture(state)
            for stale in (False, True):
                if stale and child:
                    self.current(x, x.hy, False)
                    test_save30.edit(x.d)
                    x.d.publish(x.d.plan(), [x.hy], True)
                self.current(x, x.hy, True)
                if child and not stale and state == "bound":
                    test_save30.edit(x.d, "draft.example.org")
                card = single_core.audit(x.d, x.hy)
                self.assertFalse(card["canEnter"])
                self.assertIn("准备进入", card["next"])
                self.assertIn("准备退出", card["next"])
                self.assertNotIn("选对应的 TUN 版", card["next"])
                if not child:
                    self.assertIn("未配对", card["next"])
                if stale and state == "bound":
                    self.assertIn("待写入", card["next"])
                self.assertEqual(len(card["pair"]), 2 if child else 1)
                if not child:
                    break

    def test_home_and_details_flag_active_risk_even_when_another_target_is_highlighted(self):
        for state in ("three", "bound"):
            x, child = self.fixture(state)
            self.current(x, x.hy, True)
            import test_network36

            root, app, idle = test_workbench.Workbench.open_gui(x)
            with patch.object(verify, "owner", return_value=x.seen.return_value), patch(
                "network_state.read", return_value=test_network36.table()
            ):
                app.paint_home(x.hy)
                self.assertEqual(app.modes.cget("style"), "Panel.Treeview")
                app.check.invoke()
                idle()
                self.assertIn("未接管", app.tracked)
                self.assertNotIn("good", app.modes.item(x.hy, "tags"))
                self.assertIn("未接管", app.modes.item(x.hy, "values")[-2])
                for mid in (x.vl, x.hy):
                    app.paint_home(mid)
                    idle()
                    self.assertIn("未接管", app.instructions.get())
                    self.assertEqual(app.modes.cget("style"), "Caution.Panel.Treeview" if mid == x.hy else "Panel.Treeview")
                    app.mode_details()
                    idle()
                    win = root.grab_current()
                    self.assertIn("audit_pair", win.actions.children)
                    win.actions.children["audit_pair"].invoke()
                    idle()
                    follow = root.grab_current()
                    self.assertEqual(follow.winfo_name(), "pair_check")
                    self.assertEqual(follow.result["canEnter"], mid == x.hy and bool(child))
                    follow.accept.invoke()
                    idle()

    def test_proxy_boundary_must_not_erase_a_more_urgent_copy_warning(self):
        x, _ = self.fixture("three")
        self.current(x, x.hy, False)
        with patch.object(verify, "owner", return_value=x.seen.return_value):
            current = verify.diagnose(x.folder)["inboundCheck"]
            self.assertIn("直连", current["action"])
            with patch.object(inbound_check, "match", return_value=inbound_check.MISMATCH):
                data = verify.diagnose(x.folder)["inboundCheck"]
                self.assertIn("不一致", data["summary"])
                self.assertIn("写入版本", data["action"])

    def test_switch_card_only_tells_users_to_turn_off_an_active_native_switch(self):
        import test_network36
        import variant_ui
        from test_result_ui import labels

        x, child = self.fixture()
        root, app, idle = test_workbench.Workbench.open_gui(x)
        table = test_network36.table(devices=1, up=1, prefixes=["0.0.0.0/0"])
        with patch("network_state.read", return_value=table):
            for enabled in (False, True):
                with self.subTest(enabled=enabled):
                    self.current(x, child, enabled, True)
                    data, _ = single_core.inspect(x.d, child)
                    self.assertEqual(data["stage"], "native" if enabled else "reverse")
                    variant_ui._pair(app, child, data)
                    idle()
                    dialog = root.grab_current()
                    self.assertEqual(dialog.winfo_name(), "pair_check")
                    shown = "\n".join(labels(dialog))
                    dialog.accept.invoke()
                    idle()
                    if enabled:
                        self.assertEqual(shown.count(inbound_check.RETURN), 1)
                    else:
                        self.assertIn(inbound_check.REVERSE, shown)
                        self.assertNotIn("再关闭 TUN", shown)
                        self.assertNotIn("再关闭 TUN", data["back"])

    def test_failed_ordinary_verification_does_not_send_users_to_a_missing_variant(self):
        x, _ = self.fixture("three")
        self.current(x, x.hy, False)
        with patch.object(verify, "identical", side_effect=Refused("changed source")):
            card = single_core.audit(x.d, x.hy)
        self.assertEqual(card["state"], "blocked")
        self.assertFalse(card["canEnter"])
        self.assertIn("普通版", card["next"])
        self.assertNotIn("TUN 版", card["next"])

        x.copies[x.hy].write_bytes(b"{}")
        card = single_core.audit(x.d, x.hy)
        self.assertFalse(card["canEnter"])
        self.assertIn("绑定", card["next"])
        self.assertNotIn("两个", card["next"])
        self.current(x, x.hop, False)
        card = single_core.audit(x.d, x.hy)
        self.assertNotIn("选中对应的普通版", card["next"])
        self.assertIn("绑定", card["next"])

    def test_reverse_device_permission_front_and_coverage_are_separate(self):
        x, child = self.fixture()
        for active, enabled, device, front, tip in (
            (child, False, True, inbound_check.CLEAN, "已关"),
            (x.hy, False, True, inbound_check.CLEAN, "网卡"),
            (x.hy, True, None, inbound_check.CLEAN, "网卡"),
            (x.hy, True, False, inbound_check.EXTRA, "进程"),
            (x.hy, True, False, inbound_check.UNKNOWN, "进程"),
            (child, True, False, inbound_check.CLEAN, "网卡"),
            (child, True, True, inbound_check.CLEAN, "接管未验证"),
        ):
            with self.subTest(tip=tip):
                self.current(x, active, enabled, device)
                x.front.return_value = front
                card = single_core.audit(x.d, active)
                self.assertIn(tip, packed(card))
                self.assertFalse(card["canEnter"])
                with patch.object(verify, "owner", return_value=x.seen.return_value):
                    data = verify.diagnose(x.folder)["inboundCheck"]
                    self.assertTrue(data["switch"]["label"])
                    self.assertEqual(data["traffic"], "未核实")
        self.current(x, child, True, True)
        with patch.object(verify, "owner", return_value=x.seen.return_value):
            x.family.return_value = native_tun.Families(True, True, True, True)
            self.assertIn("IPv6", verify.diagnose(x.folder)["inboundCheck"]["action"])
            self.assertFalse(single_core.audit(x.d, child)["canEnter"])
