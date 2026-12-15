"""Synthetic fixtures only. No actual profiles, external HTTPS or production services."""
from copy import deepcopy
import ipaddress
import json
import os
from pathlib import Path
import secrets
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import uuid

import modes as m
import sources
import sync
import verify_windows as vw


def fixture():
    from base64 import urlsafe_b64encode
    addr = "192.0.2.10"
    profiles, donors = {}, {}
    for i, role in enumerate(m.ROLES[:4]):
        hy = role.endswith("hy")
        value = secrets.token_urlsafe(32) if hy else str(uuid.uuid4())
        cert = secrets.token_hex(32) if hy else ""
        pk = urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")
        sid = secrets.token_hex(8)
        sni = role + ".invalid"
        port = 30101 + i
        profiles[role] = dict(Remarks=role, IndexId=str(i), ConfigType=7 if hy else 5, Password=value,
                              Address=addr, Port=port, Sni=sni, ShortId=sid, PublicKey=pk, CertSha=cert,
                              AllowInsecure="", Finalmask="", ProtoExtra="{}" if hy else
                              m.packed(dict(Flow="xtls-rprx-vision", VlessEncryption="none")),
                              StreamSecurity="tls" if hy else "reality", Fingerprint="" if hy else "chrome",
                              Network="raw", Alpn="", Cert="", SpiderX="", CoreType=None, MuxEnabled=0,
                              EchConfigList="", VerifyPeerCertByName="")
        params = dict(address=addr, port=port)
        if hy:
            params["version"] = 2
            st = dict(network="hysteria", security="tls", tlsSettings=dict(serverName=sni, pinnedPeerCertSha256=cert),
                      hysteriaSettings=dict(version=2, auth=value), finalmask={"quicParams": {"congestion": "bbr"}})
        else:
            params.update(id=value, encryption="none", flow="xtls-rprx-vision")
            st = dict(network="raw", security="reality",
                      realitySettings=dict(serverName=sni, fingerprint="chrome", publicKey=pk, shortId=sid))
        donors[role] = dict(settings=params, tag="proxy", streamSettings=st, protocol="hysteria" if hy else "vless")
    for i, group in enumerate(("lc", "home")):
        key = group + "-hop"
        port = 31001 + 100 * i
        fm = dict(quicParams=dict(congestion="bbr"), udp=[dict(type="udphop", settings=dict(
            mode="intervalLocal,intervalRemote", interval=5 + i, remotePorts=",".join(map(str, range(port, port+4)))))])
        profiles[key] = dict(profiles[group+"-hy"], Remarks=key, IndexId=str(4+i), Port=port, Finalmask=m.packed(fm))
        donors[key] = deepcopy(donors[group+"-hy"])
        donors[key]["settings"]["port"] = port
        donors[key]["streamSettings"]["finalmask"] = fm
    rows = [dict(outboundTag="home-hy", domain=["full:" + m.TARGETS["HOME"]], remarks="家宽", enabled=True),
            dict(outboundTag="proxy", domain=["full:" + m.TARGETS["LC"]], enabled=True)]
    rows += [dict(outboundTag=k, domain=[m.anchor(k)], ruleType=1, enabled=True) for k in m.ROLES[2:]]
    for k in m.ROLES[1:]:
        donors[k]["tag"] = m.dynamic(profiles[k])
    base = dict(inbounds=[dict(tag="socks", protocol="mixed", listen="127.0.0.1", port=30220)],
                outbounds=[donors["lc-hy"], dict(tag="direct", protocol="freedom"),
                           dict(tag="block", protocol="blackhole"), *list(donors.values())[1:]],
                routing=dict(domainStrategy="AsIs", rules=[
                    dict(type="field", port="1", outboundTag="block"),
                    *[dict(type="field", domain=r["domain"], outboundTag=donors[r["outboundTag"]]["tag"]
                           if r["outboundTag"] != "proxy" else "proxy") for r in rows],
                    dict(type="field", inboundTag=["dns-module"], outboundTag="proxy")]))
    return base, rows, profiles, m.binding(donors)


class ModeTest(unittest.TestCase):
    def test_preserved(self):
        base, rows, profiles, code = fixture()
        base["dns"] = {"tag": "dns-module", "queryStrategy": "UseIPv4"}
        base["inbounds"].append({"tag": "tun", "protocol": "tun", "settings": {"autoSystemWfpBlockLeak": ["dns"]}})
        snap = deepcopy(base)
        out = m.generate(base, rows, profiles, code)
        self.assertEqual(snap, base)
        for k, obj in out.items():
            self.assertEqual(obj["dns"], base["dns"])
            self.assertEqual(obj["inbounds"], base["inbounds"])
            self.assertEqual(obj["routing"], out["VLESS"]["routing"])
            self.assertEqual([x["outboundTag"] for x in obj["routing"]["rules"]][:3], ["block", "HOME", "proxy"])
            for item in obj["outbounds"][:2]:
                self.assertEqual(item["protocol"], "vless" if k == "VLESS" else "hysteria")
                self.assertEqual("udphop" in m.packed(item), k == "HY2-hop")

    def test_local_overrides_are_per_role(self):
        base, rows, profiles, code = fixture()
        first = m.generate(base, rows, profiles, code)
        fm = base["outbounds"][-1]["streamSettings"]["finalmask"]
        fm["quicParams"] = dict(congestion="brutal", brutalDown="7mbps")
        fm["udp"][0]["settings"]["interval"] = 13
        with self.assertRaises(m.Refused):
            m.generate(base, rows, profiles, code)
        profiles["home-hop"]["Finalmask"] = m.packed(fm)
        next_set = m.generate(base, rows, profiles, code)
        for mode in ("HY2", "VLESS"):
            self.assertEqual(first[mode], next_set[mode])
        a, b = [conf["HY2-hop"]["outbounds"] for conf in (first, next_set)]
        self.assertEqual(a[0], b[0])
        self.assertEqual(b[1]["streamSettings"]["finalmask"], fm)
        fixed = base["outbounds"][0]["streamSettings"]["finalmask"]
        fixed.update(quicParams=dict(congestion="brutal", brutalDown="8mbps"))
        profiles["lc-hy"]["Finalmask"] = m.packed(fixed)
        out = m.generate(base, rows, profiles, code)
        self.assertEqual(out["HY2-hop"], next_set["HY2-hop"])
        self.assertEqual(out["HY2"]["outbounds"][0]["streamSettings"]["finalmask"], fixed)

    def test_home_vless_means_home(self):
        b, r, p, code = fixture()
        r[0]["outboundTag"] = "home-vl"
        b["routing"]["rules"][1]["outboundTag"] = m.dynamic(p["home-vl"])
        for cfg in m.generate(b, r, p, code).values():
            self.assertEqual(cfg["routing"]["rules"][1]["outboundTag"], "HOME")

    def test_rules(self):
        _, rows, _, _ = fixture()
        rows = rows[:2]
        aliases = {"home-hy": "HOME", "proxy": "proxy"}
        def rules():
            return m.compile_rules(rows, aliases, {"local"})
        rows[0].update(ip=["192.0.2.0/24"], process=["demo.exe"], port="80-81", network="tcp",
                       protocol=["http"], inboundTag=["local"], domain=["#comment", "regexp:x{1<COMMA>3}"])
        a = rules()
        self.assertEqual(a[0]["domain"], ["regexp:x{1,3}"])
        self.assertEqual(len(a), 4)
        for rule in a[:3]:
            self.assertEqual(len(set(rule) & {"ip", "domain", "process"}), 1)
            self.assertEqual(rule["port"], "80-81")
            self.assertEqual(rule["inboundTag"], ["local"])
        rows.reverse()
        self.assertEqual(rules()[0]["outboundTag"], "proxy")
        rows[0]["enabled"] = False
        self.assertEqual(len(rules()), 3)
        del rows[0]
        rows.append(dict(outboundTag="proxy", domain=["full:new.invalid"], enabled=True))
        self.assertEqual(rules()[-1]["domain"], ["full:new.invalid"])
        rows[-1]["ruleType"] = 2
        self.assertEqual(len(rules()), 3)

    def test_refusals(self):
        for change in [
            lambda b,r,p: r.clear(), lambda b,r,p: r.reverse(),
            lambda b,r,p: r[0].update(outboundTag="absent"),
            lambda b,r,p: r[0].update(domain=[]), lambda b,r,p: r[0].update(unknown=False),
            lambda b,r,p: r[0].update(domain=["#only"]), lambda b,r,p: r[0].update(enabled=False),
            lambda b,r,p: p.pop("home-vl"), lambda b,r,p: p["home-hy"].update(Remarks="renamed"),
            lambda b,r,p: b["outbounds"][3]["streamSettings"]["tlsSettings"].update(allowInsecure=True),
            lambda b,r,p: b["routing"].update(balancers=[{}]),
            lambda b,r,p: b["outbounds"].pop(), lambda b,r,p: p["lc-vl"].update(Password="bad"),
            lambda b,r,p: b["routing"]["rules"][1].update(outboundTag="proxy"),
            lambda b,r,p: p["lc-hop"].update(CertSha=secrets.token_hex(32)),
            lambda b,r,p: p["lc-hop"].update(Password="bad"),
            lambda b,r,p: r[-1].update(domain=["full:example.org"]),
            lambda b,r,p: p["home-hy"].update(AllowInsecure="true"),
            lambda b,r,p: p["home-hop"].update(Port=31102),
        ]:
            base, rows, profiles, code = fixture()
            change(base, rows, profiles)
            with self.assertRaises(m.Refused):
                m.generate(base, rows, profiles, code)
        b, r, p, _ = fixture()
        with self.assertRaises(m.Refused):
            m.generate(b, r, p, "A"*43)

    def test_swapped_vless_even_when_db_agrees(self):
        b, r, p, code = fixture()
        for i, role in enumerate(("lc-vl", "home-vl")):
            new_id = str(uuid.uuid4())
            p[role]["Password"] = new_id
            b["outbounds"][4 + i]["settings"]["id"] = new_id
        with self.assertRaisesRegex(m.Refused, "校验码"):
            m.generate(b, r, p, code)

    def test_bound_port_groups(self):
        for change in [dict(remoteIPs=["192.0.2.10"]), dict(remotePorts="31001,31002,31003,31004"),
                       dict(remotePorts="31101,31102,31103,31109"), dict(mode="intervalLocal"),
                       dict(interval=4), dict(remotePorts="31101,31102,31103,31101")]:
            b, r, p, code = fixture()
            fm = b["outbounds"][-1]["streamSettings"]["finalmask"]
            fm["udp"][0]["settings"].update(change)
            p["home-hop"]["Finalmask"] = m.packed(fm)
            with self.assertRaises(m.Refused):
                m.generate(b, r, p, code)
        b, r, p, code = fixture()
        bad = b["outbounds"][-1]["streamSettings"]["finalmask"]
        p["lc-hy"]["Finalmask"] = m.packed(bad)
        b["outbounds"][0]["streamSettings"]["finalmask"] = bad
        with self.assertRaises(m.Refused):
            m.generate(b, r, p, code)

    def test_launcher(self):
        raw = Path(__file__).with_name("start.cmd").read_bytes()
        self.assertTrue(raw.isascii())
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        self.assertNotIn(b"chcp", raw.lower())
        self.assertNotIn(b"choice ", raw.lower())

    @unittest.skipUnless(os.environ.get("P3_CORE"), "Set P3_CORE to run matching Xray")
    def test_real_core(self):
        with tempfile.TemporaryDirectory() as td:
            core = Path(os.environ["P3_CORE"]).resolve()
            self.assertEqual(sync.get_version(core), "26.10.10/701af60")
            for mode, conf in m.generate(*fixture()).items():
                path = Path(td) / ("中文 路径 " + mode + ".json")
                sync.atomic(path, conf)
                sync.verify(core, path)


    @unittest.skipUnless(os.name == "nt" and os.getenv("P3_BUNDLE"), "Windows release integration only")
    def test_windows_release(self):
        import socket
        import subprocess
        import time
        core = Path(os.environ["P3_CORE"])
        root = core.parents[2]
        sources.check_app(root)
        self.assertEqual(sync.environment({"root": str(root)})[1], "26.10.10/701af60")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        only_local = dict(inbounds=[dict(tag="socks", listen="127.0.0.1", port=port, protocol="mixed")],
                          outbounds=[dict(tag="block", protocol="blackhole")])
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "只读 核验.json"
            sync.atomic(f, only_local)
            with subprocess.Popen([str(core), "run", "-c", str(f)], cwd=core.parent,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
                try:
                    for _ in range(50):
                        with socket.socket() as s:
                            s.settimeout(0.1)
                            if not s.connect_ex(("127.0.0.1", port)):
                                break
                        time.sleep(0.1)
                    self.assertEqual(vw.listener(root, port), str(proc.pid))
                finally:
                    proc.terminate()
                    proc.wait(timeout=8)


class AppTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "数据 文件"
        self.folder.mkdir()
        self.root = self.folder / "程序 路径 v2rayN"
        self.live = sources.live_path(self.root)
        self.db = sources.database(self.root)
        self.bundles = self.folder / "releases"
        self.core = self.root / "bin" / "xray" / "xray.exe"
        for path in (self.live, self.db, self.core):
            path.parent.mkdir(parents=True)
        self.core.touch()
        (self.root / "v2rayN.exe").touch()
        self.base, self.rows, self.prof, self.code = fixture()
        self.names = {k:k for k in m.ROLES}
        sync.atomic(self.live, self.base)
        self.app = self.db.with_name("guiNConfig.json")
        sync.atomic(self.app, dict(IndexId="0", RoutingBasicItem=dict(DomainStrategy="AsIs"),
                                   TunModeItem=dict(EnableTun=False)))
        self.con = con = sqlite3.connect(self.db)
        self.addCleanup(con.close)
        con.execute("create table RoutingItem(Remarks,RuleSet,RuleNum,Enabled,Sort,IsActive,Id,DomainStrategy)")
        con.execute("insert into RoutingItem values ('主本',?, ?,1,1,1,'r1','')", (m.packed(self.rows),len(self.rows)))
        cols = list(self.prof["lc-hy"])
        con.execute("create table ProfileItem(" + ",".join(cols) + ")")
        for v in self.prof.values():
            con.execute("insert into ProfileItem values (" + ",".join(["?"] * len(cols)) + ")", list(v.values()))
        con.commit()
        self.verify = self.enter(patch.object(sync, "verify"))
        self.enter(patch.object(sync, "get_version", return_value="26.10.10/701af60"))
        self.enter(patch.object(sources, "windows_query", return_value="7.25.6"))
        self.prefs = sources.setup(self.root, "主本", self.names, self.code, True)
        sync.atomic(self.folder / "settings.json", self.prefs)

    def enter(self, mock):
        value = mock.start()
        self.addCleanup(mock.stop)
        return value

    def change_rules(self):
        rows = [{k[0].upper()+k[1:]:v for k,v in row.items()} for row in self.rows]
        self.con.execute("update RoutingItem set RuleSet=?,RuleNum=?", (m.packed(rows),len(rows)))
        self.con.commit()
        sync.atomic(self.live, self.base)

    def test_read_only_and_clipboard(self):
        self.change_rules()
        files = [self.db, self.live, self.app]
        before = [p.read_bytes() for p in files]
        self.assertEqual(sources.catalog(self.root)["active"], "主本")
        with self.assertRaises(m.Refused):
            sync.run("sync", self.folder, self.rows[::-1])
        sync.run("preview", self.folder, self.rows)
        self.assertFalse(sync.current(self.bundles)["active"])
        sync.run("sync", self.folder, self.rows)
        self.assertEqual(before, [p.read_bytes() for p in files])
        self.assertEqual(self.verify.call_count, 6)
        self.con.execute("insert into ProfileItem select * from ProfileItem where Remarks='home-hy'")
        self.con.commit()
        with self.assertRaises(m.Refused):
            sync.run("sync", self.folder)

    def test_helper(self):
        self.rows = [dict(outboundTag="block", port="1", enabled=True)]
        self.change_rules()
        self.assertEqual(len(sources.additions(self.prefs)), 5)
        self.rows += sources.additions(self.prefs, True)
        self.change_rules()
        self.assertEqual(sources.additions(self.prefs, True), [])

    def test_refuse_drift(self):
        sync.run("sync", self.folder)
        first = sync.current(self.bundles)
        self.con.execute("update RoutingItem set IsActive=0")
        self.con.commit()
        with self.assertRaises(m.Refused):
            sync.run("sync", self.folder)
        self.con.execute("update RoutingItem set IsActive=1")
        self.con.commit()
        app = sync.file_json(self.app)
        for bad in (dict(app, IndexId="1"), dict(app, TunModeItem=dict(EnableTun=True))):
            sync.atomic(self.app, bad)
            with self.assertRaises(m.Refused):
                sync.run("sync", self.folder)
        sync.atomic(self.app, app)
        self.verify.side_effect = lambda *args: sync.atomic(self.app, dict(app, IndexId="1"))
        with self.assertRaises(m.Refused):
            sync.run("sync", self.folder)
        self.verify.side_effect = None
        sync.atomic(self.app, app)
        self.con.execute("delete from ProfileItem where Remarks='home-hop'")
        self.con.commit()
        with self.assertRaises(m.Refused):
            sync.run("sync", self.folder)
        self.assertEqual(sync.current(self.bundles), first)

    def test_edit_publish_rollback(self):
        sync.run("sync", self.folder)
        original = sync.current(self.bundles)["active"]
        self.rows.append(dict(enabled=True, domain=["full:added.invalid"], outboundTag="home-vl"))
        self.base["routing"]["rules"].insert(-1, dict(type="field", domain=["full:added.invalid"],
                                                    outboundTag=m.dynamic(self.prof["home-vl"])))
        self.change_rules()
        self.verify.side_effect = m.Refused("simulated core refusal")
        with self.assertRaises(m.Refused):
            sync.run("sync", self.folder)
        self.assertEqual(sync.current(self.bundles)["active"], original)
        self.verify.side_effect = None
        self.assertEqual(len(sync.run("sync", self.folder)["changed"]), 3)
        self.assertFalse(sync.run("sync", self.folder)["published"])
        self.rows[-1]["domain"] = ["full:modified.invalid"]
        self.base["routing"]["rules"][-2]["domain"] = self.rows[-1]["domain"]
        self.change_rules()
        second = sync.current(self.bundles)["active"]
        self.assertEqual(len(sync.run("sync", self.folder)["changed"]), 3)
        sync.run("rollback", self.folder)
        self.assertEqual(sync.current(self.bundles)["active"], second)
        old = sync.current(self.bundles)["previous"]
        sync.atomic(self.bundles / old / "HY2.json", {})
        with self.assertRaises(m.Refused):
            sync.run("rollback", self.folder)
        self.assertEqual(sync.current(self.bundles)["active"], second)

    def test_network_mock(self):
        sync.run("sync", self.folder)
        verify = vw.Verifier(self.folder)
        self.enter(patch.object(vw, "listener", return_value="owner"))
        answers = {domain: ipaddress.IPv4Address(i+1) for i,domain in enumerate(m.TARGETS.values())}
        req = self.enter(patch.object(vw, "request", side_effect=lambda port, domain: answers[domain]))
        self.assertEqual(verify.check()["status"], "reference")
        dest, _ = sync.release(self.folder)
        self.con.execute("update RoutingItem set IsActive=0")
        self.con.commit()
        for mode in m.MODES:
            self.live.write_bytes((dest / (mode + ".json")).read_bytes())
            self.assertEqual(sync.compare(self.folder)["mode"], mode)
            report = verify.check()
            self.assertEqual(report["status"], "pass")
            self.assertEqual(report["mode"], mode)
            for forbidden in [*map(str, answers.values()), self.code, "192.0.2.10", self.prof["lc-hy"]["Password"]]:
                self.assertNotIn(forbidden, json.dumps(report))
        req.side_effect = lambda port, domain: answers[m.TARGETS["LC"]]
        self.assertEqual(verify.check()["results"][1]["status"], "mismatch")
        req.side_effect = ValueError("private diagnostic")
        report = verify.check()
        self.assertEqual(report["status"], "error")
        self.assertNotIn("private", m.packed(report))
        count = req.call_count
        self.assertEqual(vw.Verifier(self.folder).check()["status"], "error")
        sync.atomic(self.live, {})
        self.assertEqual(verify.check()["status"], "error")
        self.assertEqual(count, req.call_count)

    @unittest.skipUnless(os.name == "nt" or os.getenv("DISPLAY"), "Requires display")
    def test_gui(self):
        import gui
        root = gui.tk.Tk()
        app = gui.App(root, self.folder, smoke=True)
        self.addCleanup(app.close)
        root.update()
        self.assertIn("主本", app.info["text"])
        app.toggle()
        root.update()
        app.wizard()
        root.update()
        self.assertEqual(app.selectors["rules"].get(), "主本")
        self.assertEqual(len(app.selectors), 7)
        self.assertIn("程序 路径", app.path.get())
        app.prepare()
        root.update()
        app.home()
        root.update()
        labels = [w["text"] for frame in app.panel.winfo_children() if isinstance(frame, gui.tk.Frame)
                  for w in frame.winfo_children() if isinstance(w, gui.tk.Button)]
        self.assertTrue(set(gui.ACTIONS) <= set(labels))


if __name__ == "__main__":
    unittest.main()
