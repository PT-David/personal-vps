"""#23. Configurations only. No adapter, system setting, remote service or real client."""

import os
import unittest
from copy import deepcopy
from ipaddress import IPv4Address
from unittest.mock import patch

import compose
import inbound_check
import probes
import sources
import test_modes
import verification_ui as ui
import verify_windows as verify
from common import Refused, atomic, file_json, packed
from test_verification19 import Fixture
from test_workbench import snapshot


def guards():
    return [
        dict(network="udp", port="135,137-139,5353", outboundTag="block"),
        dict(ip=["224.0.0.0/3", "ff00::/8"], outboundTag="block"),
        dict(process=["self/", "xray/"], port="53", outboundTag="dns"),
        dict(process=["self/", "xray/"], outboundTag="direct"),
        dict(inboundTag=["tun"], port="53", outboundTag="dns"),
    ]


def switch(fx, *, tun=False, second=True, lan=False, route=False, sniff=True, quic=False, fake=False):
    """Independent 7.25.6 fixture. Deliberately never launch this file as a tunnel."""
    item = fx.app["Inbound"][0]
    item.update(
        SecondLocalPortEnabled=second,
        SniffingEnabled=sniff,
        UdpEnabled=True,
        RouteOnly=route,
        DestOverride=["http", "tls"] + (["quic"] if quic else []),
        AllowLANConn=lan,
        NewPort4LAN=lan,
    )
    fx.app["TunModeItem"].update(EnableTun=tun, EnableLegacyProtect=False, Mtu=1400, StrictRoute=True)
    fx.app["SimpleDNSItem"].update(FakeIP=fake, FakeIPRange="192.0.2.0/24")
    common = dict(
        enabled=sniff, routeOnly=route, destOverride=item["DestOverride"] + (["fakedns"] if fake else [])
    )
    ins = []
    for i, tag in enumerate(("socks", "socks2", "socks3")):
        if not (True, second, lan)[i]:
            continue
        ins.append(
            dict(
                tag=tag,
                protocol="mixed",
                listen="0.0.0.0" if i == 2 else "127.0.0.1",
                port=fx.port + i,
                settings=dict(udp=True),
                sniffing=deepcopy(common),
            )
        )
    if tun:
        ins[0]["sniffing"]["routeOnly"] = True
        ins.append(
            dict(
                tag="tun",
                protocol="tun",
                sniffing=deepcopy(ins[0]["sniffing"]),
                settings=dict(
                    MTU=1400,
                    gateway=["192.0.2.1/30"],
                    dns=["192.0.2.53"],
                    name="test_only",
                    autoSystemRoutingTable=["0.0.0.0/0"],
                    autoSystemWfpBlockLeak=["dns", "misconfigtun"],
                ),
            )
        )
    live = dict(inbounds=ins, log=dict(loglevel="none"), routing=dict(rules=guards() if tun else []))
    if fake:
        live.update(
            fakedns=dict(ipPool="192.0.2.0/24", poolSize=255),
            dns=dict(servers=[dict(address="fakedns", domains=["full:synthetic.invalid"])]),
        )
    atomic(fx.root / "guiConfigs/guiNConfig.json", fx.app)
    atomic(sources.live_path(fx.root), live)
    return live


class Inheritance(unittest.TestCase):
    setUp = test_modes.Cases.setUp
    add_nodes = test_modes.Cases.add_nodes

    def test_matrix_preserves_each_entry(self):
        from itertools import product

        for tun, route, sniff, quic, fake in product((False, True), repeat=5):
            with self.subTest(tun=tun, route=route, sniff=sniff, quic=quic, fake=fake):
                live = switch(self, tun=tun, lan=True, route=route, sniff=sniff, quic=quic, fake=fake)
                cfg = compose.generate(self.p)[self.vl]
                self.assertEqual(cfg["inbounds"], live["inbounds"])
                if tun:
                    self.assertEqual(cfg["routing"]["rules"][:5], guards())

    def test_strict_tun_dns_guard_requires_its_own_servers(self):
        for servers in (None, [], "192.0.2.53", [None], [""], ["192.0.2.53", "invalid"], "absent"):
            with self.subTest(servers=servers):
                live = switch(self, tun=True)
                settings = live["inbounds"][-1]["settings"]
                if servers == "absent":
                    del settings["dns"]
                else:
                    settings["dns"] = servers
                atomic(sources.live_path(self.root), live)
                self.assertRaisesRegex(Refused, "DNS", compose.baseline, self.root, self.app)
                self.assertEqual(file_json(sources.live_path(self.root)), live)

    def test_ambiguous_fake_dns_or_strict_switch_cannot_select_a_policy(self):
        for section, field, bad, message in (
            ("SimpleDNSItem", "GlobalFakeIp", 0, "FakeDNS"),
            ("SimpleDNSItem", "GlobalFakeIp", "false", "FakeDNS"),
            ("SimpleDNSItem", "FakeIPRange", False, "FakeDNS"),
            ("TunModeItem", "StrictRoute", 0, "严格防漏"),
            ("TunModeItem", "StrictRoute", None, "严格防漏"),
        ):
            with self.subTest(section=section, field=field, bad=bad):
                live = switch(self, tun=True, fake=True)
                if field == "FakeIPRange":
                    live["fakedns"] = dict(ipPool="198.18.0.0/15", poolSize=131071)
                    atomic(sources.live_path(self.root), live)
                app = deepcopy(self.app)
                app[section][field] = bad
                self.assertRaisesRegex(Refused, message, compose.baseline, self.root, app)
                self.assertEqual(file_json(sources.live_path(self.root)), live)

    def test_tun_off_alone_metadata_exclusions_and_destination_drift(self):
        for tag in ("socks", "socks2", "socks3", "tun"):
            for mutation in (
                dict(enabled=False),
                dict(enabled=1),
                dict(metadataOnly=True),
                dict(metadataOnly="false"),
                dict(domainsExcluded=["private.example"]),
                dict(ipsExcluded=["192.0.2.0/24"]),
                dict(routeOnly=1),
                dict(destOverride=["tls"]),
                dict(destOverride=["tls", "http", "https"]),
            ):
                with self.subTest(tag=tag, keys=mutation):
                    live = switch(self, tun=True, lan=True, route=True)
                    next(i for i in live["inbounds"] if i["tag"] == tag)["sniffing"].update(mutation)
                    atomic(sources.live_path(self.root), live)
                    self.assertRaisesRegex(Refused, "嗅探|入口", compose.baseline, self.root, self.app)

    def test_unexpected_secondary_route_only_and_fake_pool(self):
        live = switch(self, tun=True)
        live["inbounds"][1]["sniffing"]["routeOnly"] = True
        atomic(sources.live_path(self.root), live)
        self.assertRaisesRegex(Refused, "第二", compose.baseline, self.root, self.app)
        for fake in (False, True):
            live = switch(self, fake=fake)
            live["fakedns"] = dict(ipPool="198.18.0.0/15", poolSize=131071)
            atomic(sources.live_path(self.root), live)
            self.assertRaisesRegex(Refused, "FakeDNS", compose.baseline, self.root, self.app)
        live = switch(self, fake=True)
        live["inbounds"][1]["sniffing"]["destOverride"].remove("fakedns")
        atomic(sources.live_path(self.root), live)
        self.assertRaisesRegex(Refused, "第二", compose.baseline, self.root, self.app)

    def test_incomplete_evidence_is_not_a_confirmed_absence(self):
        data = verify.diagnose(self.folder, self.p["location"])["inboundCheck"]
        self.assertEqual(data["gui"]["socks"], "未核实")
        self.assertEqual(data["runtime"]["socks"], "未核实")
        self.assertEqual(data["guiRouteOnly"], "未核实")
        live = switch(self)
        live["inbounds"].append(dict(tag="foreign-tunnel", protocol="tun"))
        atomic(sources.live_path(self.root), live)
        data = verify.diagnose(self.folder, self.p["location"])["inboundCheck"]
        self.assertEqual(data["native"]["runtime"], "有")
        self.assertNotIn("foreign", packed(data))
        self.assertIn("仍有", data["action"])
        self.assertRaises(Refused, compose.baseline, self.root, self.app)

    def test_only_route_is_separate_from_the_effective_gui_value(self):
        live = switch(self, tun=True, lan=True, quic=True, fake=True)
        before = snapshot(self.root)
        with patch.object(verify, "observe", side_effect=PermissionError):
            data = verify.diagnose(self.folder, self.p["location"])["inboundCheck"]
        self.assertEqual(data["guiRouteOnly"], "关")
        for tag in ("socks", "socks2", "socks3", "tun"):
            self.assertIs(data["gui"][tag]["routeOnly"], tag in ("socks", "tun"))
            self.assertIn("QUIC", data["runtime"][tag]["protocols"])
            self.assertIn("FakeDNS", data["runtime"][tag]["protocols"])
        self.assertEqual(before, snapshot(self.root))
        for key in ("dns", "fakedns"):
            without = deepcopy(live)
            del without[key]
            atomic(sources.live_path(self.root), without)
            self.assertRaisesRegex(Refused, "FakeDNS", compose.baseline, self.root, self.app)
        for item in live["inbounds"]:
            item["sniffing"].update(metadataOnly=False, ipsExcluded=[], domainsExcluded=[])
        del live["dns"], live["fakedns"]
        atomic(sources.live_path(self.root), live)
        self.assertEqual(compose.baseline(self.root, self.app)[0]["inbounds"], live["inbounds"])
        self.assertIn("未见地址池", packed(inbound_check.file_rows(self.app, live, "未核实")))

    def test_file_drift_during_process_query_is_not_a_stable_diagnostic(self):
        live = switch(self)
        with (
            patch.object(verify, "listener", return_value=("127.0.0.1", 77, 999999999999999999)),
            patch.object(verify, "owner", return_value=("127.0.0.1", 77, 999999999999999999)),
        ):

            def changed(*_):
                live["inbounds"][1]["sniffing"]["enabled"] = False
                atomic(sources.live_path(self.root), live)
                return "未见同源前置进程"

            with patch.object(inbound_check, "frontend", side_effect=changed):
                data = verify.diagnose(self.folder, self.p["location"])["inboundCheck"]
        self.assertIn("变化", data["summary"])
        self.assertEqual(data["runtime"]["socks2"], "未核实")
        self.assertEqual(set(data["owners"].values()), {"未核实"})

    def test_primary_listener_change_invalidates_snapshot_after_process_query(self):
        switch(self)
        stamp = 999999999999999999
        initial = ("127.0.0.1", 77, stamp)
        for latest in (
            ("127.0.0.1", 87, stamp + 1),
            ("::1", 77, stamp),
            Refused("missing"),
            PermissionError(),
        ):
            with (
                self.subTest(latest=latest),
                patch.object(verify, "owner", side_effect=[initial, initial, latest, latest, initial]),
                patch.object(inbound_check, "frontend", return_value="未见同源前置进程"),
            ):
                report, runtime, local = verify.inspect_desktop(self.folder, self.p["location"])
                self.assertTrue(report["inboundCheck"]["changed"])
                self.assertEqual(set(report["inboundCheck"]["owners"].values()), {"未核实"})
                self.assertFalse(local)
                self.assertIsNone(runtime)

    def test_different_secondary_listener_is_reported_separately(self):
        switch(self)
        first = ("127.0.0.1", 77, 999999999999999999)
        other = ("127.0.0.1", 88, first[2] + 1)
        with (
            patch.object(verify, "owner", side_effect=lambda port, _: first if port == self.port else other),
            patch.object(inbound_check, "frontend", return_value="未见同源前置进程"),
        ):
            info = verify.diagnose(self.folder, self.p["location"])["inboundCheck"]
        self.assertFalse(info["changed"])
        self.assertEqual(info["owners"]["socks"], "匹配")
        self.assertEqual(info["owners"]["socks2"], "不一致")

    def test_untagged_tun_does_not_hide_a_stable_primary(self):
        live = switch(self)
        live["inbounds"].append(dict(protocol="tun"))
        atomic(sources.live_path(self.root), live)
        with (
            patch.object(verify, "listener", return_value=("127.0.0.1", 77, 999999999999999999)),
            patch.object(verify, "owner", side_effect=PermissionError),
            patch.object(inbound_check, "frontend", return_value="未见同源前置进程"),
        ):
            info = verify.diagnose(self.folder, self.p["location"])["inboundCheck"]
        self.assertFalse(info["changed"])
        self.assertEqual(info["owners"]["socks"], "匹配")
        self.assertEqual(info["owners"]["socks2"], "未核实")
        self.assertEqual(info["runtime"]["tun"], "未核实")
        self.assertIn("开关与文件不一致", info["summary"])
        self.assertRaisesRegex(Refused, "未知入站", compose.baseline, self.root, self.app)

    def test_reject_multicast_at_https_boundary(self):
        with patch.dict(os.environ, {"SystemRoot": "C:/synthetic"}):
            for ip in ("224.0.0.1", "239.255.255.250", "127.0.0.1", "ff02::1", "10.0.0.1"):
                with self.subTest(ip=ip), patch.object(verify, "run_local", return_value=ip.encode()):
                    self.assertRaisesRegex(Refused, "公网", verify.query, "127.0.0.1", 8423, probes.HOSTS[0])


class Scenarios(Fixture):
    entry_options = None

    def pair(self):
        if self.entry_options and self.entry_options.get("tun"):
            # Start an already-native legacy project. Simply flipping the GUI
            # on an ordinary project can no longer create native copies.
            from test_workbench import Workbench

            Workbench.setUp(self, initial_entries=lambda: switch(self, **self.entry_options))
        d = super().pair()
        if self.entry_options is not None:
            switch(self, **self.entry_options)
        return d


@unittest.skipUnless(test_modes.CORE, "pinned core required for isolated publication")
class Protection(Scenarios, unittest.TestCase):
    def test_multicast_never_becomes_sample_or_measured(self):
        self.build()
        self.simulate()
        self.addresses[self.jp] = IPv4Address("224.0.0.1")
        self.measured["HOME"] = IPv4Address("239.255.255.250")
        ref = verify.establish(self.folder, self.ah)
        self.assertNotIn(self.jp, ref.values)
        ips = {}
        result = verify.compare(self.folder, self.ah, ref, on_ip=ips.__setitem__)
        self.assertEqual(result[self.jp], verify.NO_SAMPLE)
        self.assertEqual(result["HOME"], verify.FAILED)
        self.assertNotIn("HOME", ips)
        self.assertNotIn(self.jp, self.asked)
        self.assertEqual(result["LC"], verify.MATCH)

    def test_normal_dual_four_with_independent_no_tun_project(self):
        self.entry_options = dict(tun=False, route=False)
        self.build(dual=True)
        self.simulate()
        for mid, total in ((self.ah, 4), (self.bv, 2)):
            self.activate(mid)
            cfg = file_json(sources.live_path(self.root))
            self.assertEqual([i["tag"] for i in cfg["inbounds"]], ["socks", "socks2"])
            info = verify.inspect_mode(self.folder, mid)
            self.assertEqual(info["code"], "ready", info["detail"])
            self.assertEqual(len(info["rule_positions"]), total)
            self.assertFalse(info["protected"])
            ref = verify.establish(self.folder, mid)
            compared = verify.compare(self.folder, mid, ref)
            self.assertEqual(len(compared), total)
            self.assertEqual(set(compared.values()), {verify.MATCH})
            self.assertEqual(file_json(sources.live_path(self.root)), cfg)
        self.assertEqual(len(self.asked), 6)
        self.assertEqual(len(self.sampled), 6)

    def test_dual_four_prefix_and_no_protected_request(self):
        self.entry_options = dict(tun=True, route=True)
        self.build(dual=True)
        self.simulate()
        for mid, total in ((self.ah, 4), (self.bv, 2)):
            self.activate(mid)
            cfg = file_json(sources.live_path(self.root))
            self.assertEqual(cfg["routing"]["rules"][:5], guards())
            info = verify.inspect_mode(self.folder, mid)
            self.assertEqual(info["code"], "ready", info["detail"])
            self.assertEqual(info["rule_positions"], {})
            self.assertEqual(len(info["protected"]), total)
            with self.assertRaisesRegex(verify.Gate, "单核心"):
                verify.establish(self.folder, mid)
            # A previously obtained reference still cannot override a native guard.
            import time
            root, _, manifest = verify.publish.current(self.folder)
            targets = probes.targets(verify.books.for_mode(self.d.saved, mid))
            ref = verify.Baseline(time.monotonic(), {k: self.addresses[k] for k in targets},
                                  mid, root.name, manifest["project"], manifest["files"][mid], targets)
            self.assertEqual(len(ref.values), total)
            with self.assertRaisesRegex(Refused, "此模式无法确认去向，未发送本行比较请求"):
                verify.compare(self.folder, mid, ref)
            self.assertFalse(self.asked)
            self.assertEqual(file_json(sources.live_path(self.root)), cfg)
            for tag in ref.values:
                self.assertEqual(info["guardRows"][tag], (2, 4))
                self.assertEqual(verify.unavailable(tag, info, ref), verify.UNPROVEN)
        self.assertFalse(self.sampled)

    def test_protected_preflight_and_export_are_not_failure_or_pass(self):
        self.entry_options = dict(tun=True, route=False)
        self.build(dual=True)
        self.simulate()
        _, app, idle, win = self.open()
        self.assertIn("0/4", win.rules.get())
        self.assertIn("进程", win.rules.get())
        self.assertFalse(win.repairable())
        self.assertIn("此模式无法确认去向，未发送本行比较请求", win.detail.get())
        win.start_btn.invoke()
        idle()
        self.assertFalse(self.sampled)
        self.assertIn("单核心", win.detail.get())
        self.assertIsNone(app.reference)
        self.assertTrue(win.accept.instate(["disabled"]))
        self.assertTrue(all(x.get() == verify.UNPROVEN for x in win.values["comparison"].values()))
        self.assertNotEqual(ui.verdict(app, self.ah), "符合预期")
        self.assertFalse(self.asked)
        export = ui.redacted(app)["network"]
        self.assertEqual(set(export["comparison"].values()), {verify.UNPROVEN})
        self.assertEqual(export["tunTraffic"], "未核实")
        self.assertEqual(export["result"], "未完成")

    def test_home_summary_entry_selection_focus_and_runtime_only_scope(self):
        self.entry_options = {}
        self.build(dual=True)
        self.simulate()
        root, app, idle = self.open_gui()
        root.geometry("940x630")
        before = snapshot(self.root.parent)
        with patch.object(verify, "owner", return_value=self.live):
            app.check.invoke()
            idle()
        status = app.report["inboundCheck"]
        self.assertIn("TLS", status["summary"])
        self.assertNotIn("QUIC", status["summary"])
        self.assertEqual(status["owners"]["socks2"], "匹配")
        self.assertEqual(status["generatedMatch"], "一致")
        self.assertEqual(status["runtimeMatch"], "一致")
        self.assertTrue(app.entry_link.winfo_viewable())
        app.entry_link.focus_force()
        app.entry_link.invoke()
        idle()
        modal = root.grab_current()
        self.assertEqual(modal.winfo_name(), "inbound_details")
        self.assertEqual(modal.entries.get_children(), ("socks", "socks2"))
        self.assertIn("可能", modal.note.get())
        self.assertIn("域名", modal.note.get())
        modal.entries.selection_set("socks2")
        idle()
        self.assertIn("第二入口", modal.caption.get())
        modal.accept.invoke()
        idle()
        self.assertEqual(root.focus_get(), app.entry_link)
        self.assertFalse(self.asked or self.sampled)
        self.assertEqual(before, snapshot(self.root.parent))
        app.clear_loading()
        app.paint_home()
        idle()
        self.assertFalse(app.entry_link.winfo_viewable())

    def test_reverse_tun_drift_and_absent_owner_never_claim_traffic(self):
        self.entry_options = dict(tun=True)
        self.build(dual=True)
        self.app["TunModeItem"]["EnableTun"] = False
        atomic(self.root / "guiConfigs/guiNConfig.json", self.app)
        with patch.object(verify, "observe", side_effect=PermissionError):
            report = verify.diagnose(self.folder)
        data = report["inboundCheck"]
        self.assertEqual(data["guiTun"], "未启用")
        self.assertIsInstance(data["runtime"]["tun"], dict)
        self.assertIn("不一致", data["summary"])
        self.assertIn("仍有", data["action"])
        self.assertEqual(data["front"], "未核实")
        self.assertEqual(set(data["owners"].values()), {"未核实"})
        self.assertEqual(data["traffic"], "未核实")
        self.assertFalse(any(m["loaded"] for m in report["modes"]))

    def test_legacy_front_is_a_setting_not_process_evidence(self):
        self.entry_options = dict(sniff=False)
        self.build(dual=True)
        self.simulate()
        self.app["TunModeItem"].update(EnableTun=True, EnableLegacyProtect=True)
        atomic(self.root / "guiConfigs/guiNConfig.json", self.app)
        # A stale pre-config on disk proves nothing about a running process.
        atomic(self.root / "binConfigs/configPre.json", dict(inbounds=[dict(type="tun")]))
        with patch.object(sources, "windows_query", return_value="7.25.6"):
            data = verify.diagnose(self.folder)["inboundCheck"]
        self.assertEqual(data["guiTun"], "前置核心")
        self.assertEqual(data["front"], "未核实")
        self.assertIn("暂不支持", data["action"])
        self.assertIs(data["runtime"]["socks"]["enabled"], False)
        self.assertRaisesRegex(Refused, "前置 TUN", compose.baseline, self.root, self.app)
        self.assertFalse(self.asked or self.sampled)

    def test_readonly_diagnostic_separates_files_and_does_not_leak(self):
        self.entry_options = {}
        self.build(dual=True)
        self.simulate()
        root, app, idle = self.open_gui()
        self.app["TunModeItem"].update(EnableTun=True, EnableLegacyProtect=False)
        atomic(self.root / "guiConfigs/guiNConfig.json", self.app)
        live = file_json(sources.live_path(self.root))
        live["inbounds"][1]["sniffing"].update(domainsExcluded=["private.example"], ipsExcluded=["192.0.2.1"])
        atomic(sources.live_path(self.root), live)
        before = snapshot(self.root.parent)
        with patch.object(verify, "owner", return_value=self.live):
            app.diagnose(False)
            idle()
        status = app.report["inboundCheck"]
        self.assertEqual(status["guiTun"], "原生")
        self.assertEqual(status["runtime"]["tun"], "无")
        self.assertEqual(status["custom"]["tun"], "无")
        self.assertEqual(status["generated"]["tun"], "无")
        self.assertIn("不一致", status["summary"])
        self.assertEqual(status["traffic"], "未核实")
        self.assertIn("排除", packed(status["runtime"]["socks2"]))
        self.assertIn("inboundCheck", ui.redacted(app))
        for sensitive in ("private.example", "192.0.2.", self.jp, str(self.root), self.ah, "东京"):
            self.assertNotIn(sensitive, packed(ui.redacted(app)))
        self.assertFalse(self.asked or self.sampled)
        self.assertEqual(before, snapshot(self.root.parent))
