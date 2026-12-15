"""Run locally with python -B -m unittest -v. No real profiles, sockets or Internet required."""
from copy import deepcopy
import os
from pathlib import Path
import secrets
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import uuid

import modes as m
import sync


def fixture():
    from base64 import urlsafe_b64encode
    addr = "192.0.2.10"
    profiles, donors = {}, {}
    for i, role in enumerate(m.ROLES):
        hy = role.endswith("hy")
        value = secrets.token_urlsafe(32) if hy else str(uuid.uuid4())
        cert = secrets.token_hex(32) if hy else ""
        pk = urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")
        sid = secrets.token_hex(8)
        sni = role + ".invalid"
        port = 30101 + i
        profiles[role] = dict(Remarks=role, IndexId=str(i), ConfigType=7 if hy else 5, Password=value,
                              Address=addr, Port=port, Sni=sni, ShortId=sid, PublicKey=pk, CertSha=cert,
                              AllowInsecure="", Finalmask="", ProtoExtra="{}")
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
    rows = [dict(outboundTag="home-hy", domain=["full:example.org"], remarks="A", enabled=True),
            dict(outboundTag="proxy", domain=["full:example.net"], enabled=True)]
    tagged = dict(donors["home-hy"], tag="1-proxy-home-hy")
    base = dict(inbounds=[dict(tag="local", protocol="socks", listen="127.0.0.1", port=30220)],
                outbounds=[donors["lc-hy"], dict(tag="direct", protocol="freedom"),
                           dict(tag="block", protocol="blackhole"), tagged],
                routing=dict(domainStrategy="AsIs", rules=[
                    dict(type="field", port="1", outboundTag="block"),
                    dict(type="field", domain=["full:example.org"], outboundTag=tagged["tag"]),
                    dict(type="field", domain=["full:example.net"], outboundTag="proxy"),
                    dict(type="field", inboundTag=["dns-module"], outboundTag="proxy")]))
    return base, donors, rows, profiles


class ModeTest(unittest.TestCase):
    hops = dict(lc=[31001, 31002, 31003], home=[32001, 32002, 32003])

    def test_preserved(self):
        base, d, r, p = fixture()
        base["dns"] = {"tag": "dns-module", "queryStrategy": "UseIPv4"}
        base["inbounds"].append({"tag": "tun", "protocol": "tun", "settings": {"autoSystemWfpBlockLeak": ["dns"]}})
        snap = deepcopy(base)
        out = m.generate(base, d, r, p, self.hops)
        self.assertEqual(snap, base)
        for k, obj in out.items():
            self.assertEqual(obj["dns"], base["dns"])
            self.assertEqual(obj["inbounds"], base["inbounds"])
            self.assertEqual(obj["routing"], out["VLESS"]["routing"])
            self.assertEqual([x["outboundTag"] for x in obj["routing"]["rules"]], ["block", "HOME", "proxy", "proxy"])
            for item in obj["outbounds"][:2]:
                self.assertEqual(item["protocol"], "vless" if k == "VLESS" else "hysteria")
                self.assertEqual("udphop" in m.packed(item), k == "HY2-hop")

    @unittest.skipUnless(os.environ.get("P3_CORE"), "Set P3_CORE to run matching Xray")
    def test_full_local_sync(self):
        import sys
        from urllib.parse import urlencode
        base, donors, rows, profiles = fixture()
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            root = folder / "app with space"
            live = root / "binConfigs" / "config.json"
            db = root / "guiConfigs" / "guiNDB.db"
            for path in (live, db):
                path.parent.mkdir(parents=True)
            live.write_text(m.packed(base))
            con = sqlite3.connect(db)
            con.execute("create table RoutingItem(Remarks, RuleSet, RuleNum, Enabled, Sort)")
            con.execute("insert into RoutingItem values ('demo',?,2,1,1)", (m.packed(rows),))
            cols = list(profiles["lc-hy"])
            con.execute("create table ProfileItem(" + ",".join(cols) + ")")
            for role, v in profiles.items():
                con.execute("insert into ProfileItem values (" + ",".join(["?"] * len(cols)) + ")", list(v.values()))
                sync.atomic(folder / (role + ".json"), {"outbounds": [donors[role]]})
            con.commit()
            con.close()
            core = str(Path(os.environ["P3_CORE"]).resolve())
            sync.atomic(folder / "settings.json", dict(names={k:k for k in m.ROLES}, root=str(root), rules="demo", core=core))
            old_hashes = (db.read_bytes(), live.read_bytes())
            links = []
            for g, ports in self.hops.items():
                h = m.hopping(donors[g + "-hy"], ports)
                st = h["streamSettings"]
                tls = st["tlsSettings"]
                params = urlencode(dict(security="tls", sni=tls["serverName"], pcs=m.pin(tls),
                                        pinSHA256=m.pin(tls), allowInsecure=0, fm=m.packed(st["finalmask"])))
                links.append("hysteria2" + "://" + st["hysteriaSettings"]["auth"] + "@" +
                             h["settings"]["address"] + ":" + str(ports[0]) + "/?" + params)
            def cli(*args):
                with patch.object(sys, "argv", ["sync.py", *args, "--folder", td]):
                    sync.main()
            with patch.object(sync, "clipboard", return_value="\n".join(links)):
                cli("sync", "--links")
            first = sync.current(folder / "releases")["active"]
            cli("sync", "--fixed")
            cli("rollback")
            self.assertEqual(sync.current(folder / "releases")["active"], first)
            self.assertEqual(old_hashes, (db.read_bytes(), live.read_bytes()))
            with self.assertRaises(m.Refused):
                sync.parse_links("\n".join(links).replace("allowInsecure=0", "allowInsecure=1"), donors)


    def test_rules(self):
        _, _, rows, _ = fixture()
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
            lambda b,d,r,p: r.clear(), lambda b,d,r,p: r.reverse(),
            lambda b,d,r,p: r[0].update(outboundTag="absent"),
            lambda b,d,r,p: r[0].update(domain=[]),
            lambda b,d,r,p: r[0].update(unknown=False),
            lambda b,d,r,p: r[0].update(domain=["#only"]), lambda b,d,r,p: r[0].update(enabled=False),
            lambda b,d,r,p: p.pop("home-vl"), lambda b,d,r,p: p["home-vl"].update(Remarks="home-hy"),
            lambda b,d,r,p: p["home-hy"].update(Remarks="renamed"),
            lambda b,d,r,p: d["home-hy"]["streamSettings"]["tlsSettings"].update(allowInsecure=True),
            lambda b,d,r,p: b["routing"].update(balancers=[{}]),
            lambda b,d,r,p: b["outbounds"].pop(), lambda b,d,r,p: p["lc-vl"].update(Password="bad"),
            lambda b,d,r,p: b["routing"]["rules"][1].update(outboundTag="proxy"),
        ]:
            f = fixture()
            change(*f)
            with self.assertRaises(m.Refused):
                m.generate(*f)
        with self.assertRaises(m.Refused):
            m.generate(*fixture(), hops=dict(self.hops, lc=self.hops["home"]))

    def test_sqlite(self):
        b, d, rows, prof = fixture()
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "mock.db"
            con = sqlite3.connect(db)
            con.execute("create table RoutingItem(Remarks, RuleSet, RuleNum, Enabled)")
            data = [{k[0].upper()+k[1:]: v for k,v in row.items()} for row in rows]
            con.execute("insert into RoutingItem values ('demo',?,2,1)", (m.packed(data),))
            cols = list(prof["lc-hy"])
            con.execute("create table ProfileItem(" + ",".join(cols) + ")")
            for v in prof.values():
                con.execute("insert into ProfileItem values (" + ",".join(["?"] * len(cols)) + ")", list(v.values()))
            con.commit()
            original = db.read_bytes()
            names = {k:k for k in m.ROLES}
            self.assertEqual(m.read_gui(db, "demo", names, rows)[1], prof)
            with self.assertRaises(m.Refused):
                m.read_gui(db, "demo", names, rows[::-1])
            self.assertEqual(db.read_bytes(), original)
            con.execute("insert into ProfileItem select * from ProfileItem where Remarks='home-hy'")
            con.commit()
            con.close()
            with self.assertRaises(m.Refused):
                m.read_gui(db, "demo", names)

    def test_publish(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)
            opts = dict(core="fixture", rules="fixture", count=2, enabled=2)
            out = m.generate(*fixture(), hops=self.hops)
            with patch.object(sync, "verify") as verify:
                first = sync.publish(path, out, opts, None, True)
                verify.side_effect = m.Refused("simulated validation failure")
                with self.assertRaises(m.Refused):
                    sync.publish(path, out, opts, None, True)
                self.assertEqual(sync.current(path)["active"], first.name)
                verify.side_effect = None
                sync.publish(path, m.generate(*fixture()), opts, None, True)
                self.assertEqual(sync.rollback(path, None), first)

    @unittest.skipUnless(os.environ.get("P3_CORE"), "Set P3_CORE to run matching Xray")
    def test_real_core(self):
        with tempfile.TemporaryDirectory() as td:
            core = Path(os.environ["P3_CORE"]).resolve()
            info = dict(core=sync.get_version(core), rules="fixture", count=2, enabled=2)
            sync.publish(Path(td), m.generate(*fixture(), hops=self.hops), info, core, False)


if __name__ == "__main__":
    unittest.main()
