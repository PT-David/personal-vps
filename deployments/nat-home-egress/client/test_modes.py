"""Synthetic data only. Set P3_CORE to the official 26.10.10 binary for integration tests."""

import base64
import gc
import hashlib
import json
import os
import secrets
import socket
import sqlite3
import ssl
import subprocess
import tempfile
import time
import unittest
import uuid
from contextlib import closing, contextmanager
from copy import deepcopy
from ipaddress import IPv4Address
from pathlib import Path
from unittest.mock import patch

import compose
import gui
import nodes
import policy
import publish
import sources
import verify_windows as verify
from common import Refused, atomic, digest, file_json, packed, run_local

CORE = os.environ.get("P3_CORE")
LOCAL = "127.0.0.1"


def free(kind=socket.SOCK_STREAM):
    with socket.socket(type=kind) as sock:
        sock.bind((LOCAL, 0))
        return sock.getsockname()[1]


def ordinary_process(case):
    """Positive process/adapter evidence for green ordinary desktop fixtures."""
    import inbound_check
    import native_tun
    for f in (
        patch.object(inbound_check, "frontend", return_value=inbound_check.CLEAN),
        patch.object(native_tun, "families", return_value=native_tun.Families(True, True, False, False)),
    ):
        case.addCleanup(f.stop)
        f.start()


def idle_sampling(case):
    """For fixtures that substitute reference(): no old client/device while taking a sample."""
    import native_tun

    for f in (
        patch("single_core.stopped", return_value=True),
        patch.object(native_tun, "families", return_value=native_tun.Families(True, True, False, False)),
        patch.object(verify, "rows", return_value=[]),
    ):
        case.addCleanup(f.stop)
        f.start()


def profile(i):
    hy = i > 2
    mask = dict(quicParams=dict(congestion="bbr"))
    if i > 4:
        mask["udp"] = [
            dict(
                type="udphop",
                settings=dict(
                    mode="intervalLocal,intervalRemote",
                    interval=10,
                    remotePorts=",".join(str(i * 2000 + x) for x in range(4)),
                ),
            )
        ]
    return dict(
        IndexId=str(i),
        ConfigType=7 if hy else 5,
        CoreType=2,
        ConfigVersion=4,
        Address=LOCAL,
        Port=i * 2000,
        Remarks="样例 " + str(i),
        Password=secrets.token_hex(16) if hy else str(uuid.uuid4()),
        Network="" if hy else "raw",
        StreamSecurity="tls" if hy else "reality",
        AllowInsecure="false",
        Sni="fixture.example",
        Fingerprint="" if hy else "chrome",
        CertSha=secrets.token_hex(32) if hy else "",
        PublicKey="" if hy else base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("="),
        ShortId="" if hy else secrets.token_hex(8),
        Finalmask=packed(mask) if hy else "",
        ProtoExtra="{}" if hy else packed(dict(Flow="xtls-rprx-vision", VlessEncryption="none")),
        TransportExtra="{}",
        PreSocksPort=0,
    )


@contextmanager
def process(cfg):
    with subprocess.Popen(
        [CORE, "run", "-c", "stdin:"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as child:
        try:
            child.stdin.write(packed(cfg).encode())
            child.stdin.close()
            time.sleep(0.42)
            assert child.poll() is None
            yield child
        finally:
            if child.poll() is None:
                child.kill()


class Cases(unittest.TestCase):
    def setUp(self):
        # A previous fixture may have left cycles around a destroyed Tk
        # interpreter. Collect here before Windows subprocess pipe-reader
        # threads can trigger collection during the first Xray check.
        gc.collect()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name).resolve() / "合成 样例"
        self.folder = root.parent / "tool"
        self.p = p = policy.project()
        p["location"] = dict(root=str(root), data=str(root), core=CORE or str(root / "bin/xray/xray.exe"))
        (root / "guiConfigs").mkdir(parents=True)
        (root / "binConfigs").mkdir()
        self.port = free()
        self.app = dict(
            IndexId="custom",
            Inbound=[dict(LocalPort=self.port)],
            CoreBasicItem={},
            SimpleDNSItem=dict(DirectDNS="localhost", RemoteDNS="localhost", BootstrapDNS="localhost"),
            TunModeItem=dict(EnableTun=False),
            HysteriaItem=dict(UpMbps=0, DownMbps=0),
        )
        atomic(root / "guiConfigs/guiNConfig.json", self.app)
        self.live = dict(
            inbounds=[dict(tag="socks", listen=LOCAL, port=self.port, protocol="mixed")],
            log=dict(loglevel="none"),
            outbounds=[dict(protocol="blackhole")],
        )
        atomic(sources.live_path(root), self.live)
        self.rows = [
            dict(enabled=True, network="udp", port="22340", outboundTag="block"),
            dict(enabled=True, ip=["192.0.2.0/24"], outboundTag="direct"),
            dict(enabled=True, domain=["full:example.org"], outboundTag="proxy"),
        ]
        self.path = root / "guiConfigs" / (str(uuid.uuid4()) + ".json")
        with closing(sqlite3.connect(sources.database(root))) as db:
            db.execute(
                "CREATE TABLE RoutingItem(Id TEXT,Remarks TEXT,RuleSet TEXT,RuleNum INT,"
                "IsActive INT,Sort INT,DomainStrategy TEXT)"
            )
            db.execute(
                "INSERT INTO RoutingItem VALUES ('base','white',?,3,0,0,'AsIs')", (packed(self.rows),)
            )
            db.execute("CREATE TABLE ProfileItem(" + ",".join(profile(1).keys()) + ")")
            for i in range(1, 7):
                item = profile(i)
                db.execute(
                    "INSERT INTO ProfileItem VALUES (" + ",".join("?" * len(item)) + ")",
                    tuple(item.values()),
                )
            db.execute(
                "INSERT INTO ProfileItem(IndexId,Address,CoreType,ConfigType,Remarks)"
                " VALUES('custom',?,2,2,'private')",
                (self.path.name,),
            )
            db.commit()
        rows, strategy = sources.routes(root, "base")
        p.update(rules=policy.import_rules(rows, {}), domainStrategy=strategy)
        self.add_nodes("12")
        (self.vl,) = policy.presets(p)
        mock = patch("sources.windows_query", return_value="7.25.6")
        mock.start()
        self.addCleanup(mock.stop)

    def add_nodes(self, ids):
        for i, row in sources.profiles(self.root, list(ids)).items():
            node = nodes.candidate(
                nodes.from_profile(row, self.app), "LC" if int(i) % 2 else "HOME", row["Remarks"], i
            )
            nodes.put(self.p, node, confirmed=True)

    def test_inactive_without_helpers_or_six(self):
        self.assertFalse(sources.routes(self.root)[0]["IsActive"])
        old = sources.database(self.root).read_bytes()
        out = compose.generate(self.p)[self.vl]
        self.assertEqual(len(self.p["nodes"]), 2)
        self.assertEqual([x["tag"] for x in out["outbounds"]], ["LC", "HOME", "direct", "block"])
        self.assertEqual(old, sources.database(self.root).read_bytes())
        self.assertNotIn(".invalid", packed(out))
        with sources.reader(self.root) as db, self.assertRaises(sqlite3.OperationalError):
            db.execute("DELETE FROM ProfileItem")

    def test_multi_entry_mix_presets_no_fallback(self):
        self.add_nodes("3456")
        hy, hop = policy.presets(self.p)
        self.assertEqual(policy.presets(self.p), [])
        old = policy.export_rules(self.p)
        mid = policy.put_mode(
            self.p,
            "混合",
            dict(
                LC=self.p["modes"][hy]["selected"]["LC"], HOME=self.p["modes"][self.vl]["selected"]["HOME"]
            ),
        )
        cfg = compose.generate(self.p)
        self.assertEqual(len(cfg), 4)
        self.assertEqual([x["protocol"] for x in cfg[mid]["outbounds"][:2]], ["hysteria", "vless"])
        for i, c in cfg.items():
            self.assertEqual("udphop" in packed(c), i == hop)
            self.assertFalse("balancer" in packed(c))
        self.assertEqual(old, policy.export_rules(self.p))
        self.assertRaises(Refused, policy.drop_node, self.p, self.p["modes"][mid]["selected"]["HOME"])

    def test_rule_order_default_unknown(self):
        r = dict(
            outboundTag="HOME",
            enabled=True,
            domain=["full:example.org"],
            ip=["192.0.2.10"],
            process=["browser/"],
            network="tcp",
            port="10000",
        )
        self.p["rules"].insert(0, r)
        self.p["default"] = "block"
        cfg = compose.generate(self.p)[self.vl]
        self.assertEqual(cfg["outbounds"][0]["tag"], "block")
        self.assertTrue(
            all(i["outboundTag"] == "HOME" and i["port"] == "10000" for i in cfg["routing"]["rules"][:3])
        )
        self.assertRaises(Refused, policy.import_rules, [dict(r, outboundTag="named")], {})
        self.assertRaises(Refused, policy.import_rules, [dict(r, protocolLock=True)], {})
        self.assertEqual(policy.import_rules([dict(r, outboundTag="named")], {"named": "HOME"}), [r])
        self.assertRaises(Refused, policy.validate, dict(self.p, rules=[]), set())

    def test_migration_exact_only_and_no_code(self):
        old = self.folder.parent / "VPS-P3D"
        old.mkdir()
        names = {"home-hy": "old"}
        atomic(old / "settings.json", dict(names=names, code="ignored"))
        self.assertNotIn("code", sources.legacy(self.folder))
        extra = dict(
            enabled=True,
            remarks="P3 取参 · 家宽固定 HY2",
            ruleType=1,
            domain=["full:p3-home-hy.invalid"],
            outboundTag="old",
        )
        self.assertRaises(Refused, policy.import_plan, [extra], names)
        changed = dict(extra, port="22000")
        keep, gone = policy.import_plan([extra, changed, *self.rows], names)
        self.assertEqual((keep[0], gone), (changed, [extra["remarks"]]))
        self.assertRaises(
            Refused, policy.validate, dict(self.p, rules=[dict(extra, outboundTag="HOME")]), set()
        )

    def test_trust_refresh_pin_and_alias(self):
        self.add_nodes("34")
        (hy,) = policy.presets(self.p)
        nid = self.p["modes"][hy]["selected"]["HOME"]
        old = self.p["nodes"][nid]
        renamed = dict(old, alias="new")
        nodes.put(self.p, renamed, nid)
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            db.execute("UPDATE ProfileItem SET Remarks='alias' WHERE IndexId='4'")
            db.commit()
            compose.generate(self.p)
            db.execute("UPDATE ProfileItem SET CertSha=? WHERE IndexId='4'", (secrets.token_hex(32),))
            db.commit()
        self.assertRaisesRegex(Refused, "认证或证书", compose.generate, self.p)
        row = sources.profiles(self.root, ["4"])["4"]
        fresh = nodes.candidate(nodes.from_profile(row, self.app), "HOME", "new", "4")
        self.assertRaises(Refused, nodes.put, self.p, fresh, nid)
        nodes.put(self.p, fresh, nid, True)
        compose.generate(self.p)
        for bad in (dict(CertSha=""), dict(AllowInsecure="true"), dict(TransportExtra='{"Other":1}')):
            self.assertRaises(Refused, nodes.from_profile, dict(row, **bad), self.app)
        self.assertEqual(nodes.from_text(packed(fresh["outbound"]), self.app), fresh["outbound"])
        self.assertRaises(
            Refused, nodes.put, self.p, nodes.candidate(fresh["outbound"], "LC", "other"), None, True
        )

    def test_listener_alias_dual_stack_race(self):
        rows = [(a, 10, 5) for a in ("::1", "::", LOCAL, "0.0.0.0")]
        with (
            patch.object(verify, "image_of", return_value=(str(self.path), 1)),
            patch("os.path.samefile", return_value=True),
        ):
            with patch.object(verify, "rows", side_effect=[[], rows, rows]):
                self.assertEqual(verify.listener(10, "alias", 2), (LOCAL, 5, 1))
            with patch.object(verify, "rows", return_value=rows[:2]):
                self.assertEqual(verify.owner(10, "alias"), ("::1", 5, 1))
            with patch.object(verify, "rows", return_value=rows + [(LOCAL, 10, 6)]):
                self.assertRaisesRegex(Refused, "多个进程", verify.owner, 10, "alias")
            with patch.object(verify, "rows", return_value=rows):
                with patch("os.path.samefile", side_effect=PermissionError):
                    self.assertRaisesRegex(Refused, "不可读", verify.owner, 10, "alias")
                with patch("os.path.samefile", return_value=False):
                    self.assertRaisesRegex(Refused, "文件不同", verify.owner, 10, "alias")
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("secret", 4)):
            self.assertRaisesRegex(Refused, "读取 Xray 版本超时", run_local, "读取 Xray 版本", [], 4)
        self.assertRaisesRegex(
            Refused,
            "主 mixed",
            compose.mixed,
            dict(self.app, Inbound=[dict(LocalPort=self.port - 1)]),
            self.live,
        )

    def test_tun_reject_and_dns(self):
        app = deepcopy(self.app)
        app["TunModeItem"].update(EnableTun=True, EnableLegacyProtect=True)
        self.assertRaisesRegex(Refused, "前置 TUN", compose.baseline, self.root, app)
        app["TunModeItem"]["EnableLegacyProtect"] = False
        self.assertRaises(Refused, compose.baseline, self.root, app)
        app["SimpleDNSItem"]["BlockAAAAQuery"] = True
        dns, _, _ = compose.dns_for(self.p, app, {}, [], {})
        self.assertEqual(dns["queryStrategy"], "UseIPv4")

    @unittest.skipUnless(CORE, "requires verified core")
    def test_real_core_backup_and_drift(self):
        folder, p = self.folder, self.p
        self.add_nodes("3456")
        hy, hop = policy.presets(p)
        self.assertFalse(publish.save(p, folder, True)["published"])
        self.assertFalse((folder / "current.json").exists())
        publish.save(p, folder)
        self.assertFalse(publish.save(p, folder)["published"])
        initial = compose.generate(p)[self.vl]
        atomic(self.path, initial)
        publish.enroll(folder, self.vl, "custom", confirm=True)
        p["rules"].insert(0, dict(enabled=True, outboundTag="HOME", domain=["full:example.org"]))
        publish.save(p, folder)
        self.assertRaises(Refused, publish.apply, folder, self.vl)
        self.assertTrue(publish.apply(folder, self.vl, True))
        self.assertEqual(file_json(self.path), compose.generate(p)[self.vl])
        publish.apply(folder, self.vl, True, True)
        self.assertEqual(file_json(self.path), initial)
        atomic(self.path, dict(initial, other=True))
        self.assertRaises(Refused, publish.apply, folder, self.vl, True)
        self.assertEqual(file_json(sources.live_path(self.root)), self.live)
        s = publish.state(folder)
        p["rules"][0]["port"] = "not-valid"
        self.assertRaisesRegex(Refused, "语法", publish.save, p, folder)
        self.assertEqual(s, publish.state(folder))
        self.assertEqual(compose.generate(publish.rollback(folder))[self.vl], initial)
        with patch.object(verify, "observe", side_effect=PermissionError):
            report = packed(verify.diagnose(folder))
        for word in (str(self.root), LOCAL, "fixture.example", "private", self.vl):
            self.assertNotIn(word, report)

    def test_system_guards_and_dns(self):
        app = deepcopy(self.app)
        app["TunModeItem"].update(
            EnableTun=True, EnableLegacyProtect=False, Mtu=1400, StrictRoute=True, EnableIPv6Address=True
        )
        app["SimpleDNSItem"].update(
            FakeIP=True,
            GlobalFakeIp=True,
            FakeIPRange="192.0.2.0/24",
            BlockAAAAQuery=True,
            DirectDNS="::1",
            RemoteDNS="localhost",
        )
        atomic(self.root / "guiConfigs/guiNConfig.json", app)
        live = deepcopy(self.live)
        settings = dict(
            MTU=1400,
            dns=["192.0.2.53"],
            autoSystemRoutingTable=["0.0.0.0/0", "::/0"],
            autoSystemWfpBlockLeak=["dns", "misconfigtun"],
        )
        live["inbounds"].append(
            dict(tag="tun", protocol="tun", settings=settings, sniffing=dict(routeOnly=True))
        )
        guards = [
            dict(network="udp", port="135,137-139,5353", outboundTag="block"),
            dict(ip=["224.0.0.0/3", "ff00::/8"], outboundTag="block"),
            dict(process=["self/", "xray/"], port="53", outboundTag="dns"),
            dict(process=["self/", "xray/"], outboundTag="direct"),
            dict(inboundTag=["tun"], port="53", outboundTag="dns"),
        ]
        live["routing"] = dict(rules=guards)
        atomic(sources.live_path(self.root), live)
        cfg = compose.generate(self.p)[self.vl]
        self.assertEqual(cfg["routing"]["rules"][:5], guards)
        self.assertEqual(cfg["inbounds"], live["inbounds"])
        self.assertEqual(cfg["fakedns"]["poolSize"], 255)
        self.assertEqual(cfg["dns"]["queryStrategy"], "UseIPv4")
        settings["autoSystemWfpBlockLeak"] = ["dns"]
        atomic(sources.live_path(self.root), live)
        self.assertRaisesRegex(Refused, "严格防漏", compose.generate, self.p)
        settings["autoSystemWfpBlockLeak"].append("misconfigtun")
        settings["autoSystemRoutingTable"].pop()
        atomic(sources.live_path(self.root), live)
        self.assertRaisesRegex(Refused, "IPv6", compose.generate, self.p)

    def test_links_json_replace_and_deletion(self):
        from urllib.parse import urlencode

        row = profile(5)
        q = urlencode(dict(sni=row["Sni"], pcs=row["CertSha"], fm=row["Finalmask"]))
        url = "hy2" + "://" + row["Password"] + "@" + LOCAL + ":" + str(row["Port"]) + "/?" + q
        ob = nodes.from_text(url, self.app)
        self.assertEqual(ob, nodes.from_profile(row, self.app))
        self.assertRaises(Refused, nodes.from_text, url + "&insecure=1", self.app)
        nid = self.p["modes"][self.vl]["selected"]["HOME"]
        repl = nodes.candidate(ob, "HOME", "alternate")
        self.assertRaises(Refused, nodes.put, self.p, repl, nid)
        nodes.put(self.p, repl, nid, True)
        cfg = compose.generate(self.p)[self.vl]
        self.assertEqual(cfg["outbounds"][1]["protocol"], "hysteria")
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            db.execute("DELETE FROM ProfileItem WHERE IndexId='1'")
            db.commit()
        self.assertRaisesRegex(Refused, "源节点已删除", compose.generate, self.p)

    def test_expiry_reload_and_no_direct_retry(self):
        self.p["rules"][:0] = [
            dict(enabled=True, outboundTag=tag, domain=["full:" + name])
            for tag, name in policy.TARGETS.items()
        ]
        cfg = compose.generate(self.p)[self.vl]
        generated = digest(cfg)
        # The mocked current revision also needs a real, verified entry source.
        (self.root / "import").mkdir()
        atomic(self.root / "import" / (self.vl + ".json"), cfg)
        ref = verify.Baseline(
            time.monotonic(), dict(LC=IPv4Address("192.0.2.12"), HOME=IPv4Address("198.51.100.1")), self.vl, self.root.name, "rev", generated
        )
        obs = dict(address=LOCAL, port=self.port)
        with (
            patch(
                "publish.current",
                return_value=(self.root, self.p, dict(project="rev", files={self.vl: generated})),
            ),
            patch.object(verify, "_selection", return_value=("mock", "selected", "")),
            patch.object(verify, "running", return_value=obs),
            patch.object(verify, "observe", return_value=obs) as observe,
            patch.object(verify, "query", side_effect=list(ref.values.values())) as query,
        ):
            self.assertRaisesRegex(
                Refused,
                "30 分钟",
                verify.compare,
                self.folder,
                self.vl,
                verify.Baseline(-1801, ref.values, self.vl, self.root.name, "rev", generated),
            )
            query.assert_not_called()
            self.assertEqual(set(verify.compare(self.folder, self.vl, ref).values()), {"与对照一致"})
            observe.return_value = dict(obs, pid=1)
            self.assertRaises(Refused, verify.compare, self.folder, self.vl, ref)
            self.assertEqual(query.call_count, 2)
        with (
            patch.dict(os.environ, {"SystemRoot": "test", "NO_PROXY": "*"}),
            patch.object(verify, "run_local", side_effect=Refused("模拟失败")) as call,
        ):
            for host, port, domain in (
                (LOCAL, self.port, "local.example"),
                ("192.0.2.1", self.port, policy.TARGETS["LC"]),
                (LOCAL, 0, policy.TARGETS["LC"]),
            ):
                self.assertRaises(Refused, verify.query, host, port, domain)
            call.assert_not_called()
            self.assertRaises(Refused, verify.query, LOCAL, self.port, policy.TARGETS["LC"])
            call.assert_called_once()
            self.assertIn("--socks5-hostname", call.call_args.args[1])
            self.assertNotIn("NO_PROXY", call.call_args.kwargs["env"])

    @unittest.skipUnless(os.name == "nt", "Win32")
    def test_windows_query_permission_error(self):
        self.assertRaisesRegex(Refused, "无法读取监听程序", verify.image_of, 0)

    def test_ui_edit_copy_delete(self):
        root = gui.tk.Tk()
        window = gui.App(root, self.folder, auto=False)
        self.addCleanup(window.close)
        window.commit(deepcopy(self.p), "demo")
        window.guide()
        root.update()
        self.assertEqual(window.stage, 5)
        window.book.tree.selection_set(window.p["rule_ids"][1])
        window.book.batch("top")
        root.grab_current().accept.invoke()
        root.update()
        self.assertEqual(window.p["rules"][0]["outboundTag"], "direct")
        window.book.undo()
        self.assertEqual(window.p["rules"], self.p["rules"])
        window.book.query.set("example")
        self.assertEqual(len(window.book.tree.get_children()), 1)
        window.mode("copy")
        root.grab_current().accept.invoke()
        root.update()
        self.assertEqual(len(window.p["modes"]), 2)

        def settle():
            deadline = time.monotonic() + 15
            while window.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(0.02)
            root.update()
            self.assertFalse(window.busy)
            self.assertEqual(window.error, "")

        window.remove_mode()
        settle()
        self.assertEqual(root.grab_current().winfo_name(), "remove_mode")
        self.assertEqual(root.grab_current().plan["activity"], "draft")
        root.grab_current().accept.invoke()
        settle()
        self.assertEqual(list(window.p["modes"]), [self.vl])
        self.assertEqual(window.error, "")

    @unittest.skipUnless(CORE, "requires verified core")
    def test_real_hy2_pin_no_fallback(self):
        # A reachable TCP sink is the negative control. No external connections.
        cert = json.loads(run_local("test cert", [CORE, "tls", "cert", "-domain=fixture.example"], 10))
        der = ssl.PEM_cert_to_DER_cert("\n".join(cert["certificate"]))
        pin = hashlib.sha256(der).hexdigest()
        row = dict(profile(4), Port=free(socket.SOCK_DGRAM), CertSha=pin)
        hy = nodes.from_profile(row, self.app)
        server = dict(
            log=dict(loglevel="none"),
            inbounds=[
                dict(
                    protocol="hysteria",
                    listen=LOCAL,
                    port=row["Port"],
                    settings=dict(version=2, users=[dict(auth=row["Password"])]),
                    streamSettings=dict(
                        network="hysteria",
                        security="tls",
                        tlsSettings=dict(certificates=[cert]),
                        hysteriaSettings=dict(version=2),
                    ),
                )
            ],
            outbounds=[
                dict(
                    protocol="freedom",
                    settings=dict(finalRules=[dict(action="allow", ip=[LOCAL]), dict(action="block")]),
                )
            ],
        )

        def request(config, target):
            with process(config) as child:
                if os.name == "nt":
                    self.assertEqual(verify.listener(self.port, CORE)[1], child.pid)
                with socket.create_connection((LOCAL, self.port), timeout=3) as client:
                    client.sendall(b"\x05\x01\x00")
                    self.assertEqual(client.recv(2), b"\x05\x00")
                    client.sendall(
                        b"\x05\x01\x00\x01" + socket.inet_aton(LOCAL) + target.to_bytes(2, "big") + b"test"
                    )
                    try:
                        conn, _ = sink.accept()
                    except socket.timeout:
                        return False
                    with conn:
                        conn.settimeout(2)
                        return conn.recv(4) == b"test"

        with socket.socket() as sink, process(server):
            sink.bind((LOCAL, 0))
            sink.listen()
            sink.settimeout(3)
            port = sink.getsockname()[1]
            cfg = compose.generate(self.p)[self.vl]
            cfg["outbounds"] = [dict(tag="LC", protocol="freedom"), dict(hy, tag="HOME")]
            cfg["routing"]["rules"] = [dict(type="field", network="tcp", outboundTag="HOME")]
            self.assertTrue(request(cfg, port))
            hy["streamSettings"]["tlsSettings"]["pinnedPeerCertSha256"] = secrets.token_hex(32)
            self.assertFalse(request(cfg, port))


if __name__ == "__main__":
    unittest.main()
