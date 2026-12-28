"""CI only. Each run uses a NEW portable copy of the pinned application and fictional profiles."""

import base64
import hashlib
import json
import os
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from contextlib import closing
from pathlib import Path


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")


def free():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def whitelist():
    url = (
        "https://raw.githubusercontent.com/2dust/v2rayN/7.25.6/v2rayN/ServiceLib/Sample/custom_routing_white"
    )
    # Retry only transport errors, never invalid content. Both GitHub URLs
    # point to the same pinned tag and must satisfy the same byte digest.
    api = urllib.request.Request(
        "https://api.github.com/repos/2dust/v2rayN/contents/v2rayN/ServiceLib/Sample/custom_routing_white?ref=7.25.6",
        headers={"Accept": "application/vnd.github.raw+json"},
    )
    for attempt, request in enumerate((url, url, api, url)):
        if attempt:
            time.sleep(2 ** attempt)
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                raw = response.read()
            break
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == 3 or (isinstance(exc, urllib.error.HTTPError)
                                and exc.code not in (408, 429, 500, 502, 503, 504)):
                raise
    expected = "ca2b9d02b2c1fdff704b54f3d557efd3" + "fc3a289cfb77c53104877941006b0cd0"
    assert hashlib.sha256(raw).hexdigest() == expected
    return [dict(r, enabled=True) for r in json.loads(raw)]


def insert(db, table, row):
    db.execute(
        "INSERT INTO " + table + "(" + ",".join(row) + ") VALUES (" + ",".join("?" for _ in row) + ")",
        list(row.values()),
    )


def fixtures(root, active, index, white):
    # Synthetic tables in a new directory, before first launch. No connection to a real user's database.
    folder = root / "guiConfigs"
    folder.mkdir()
    port = free()
    app = dict(
        IndexId=index,
        SubIndexId="",
        SystemProxyItem=dict(SysProxyType=2),
        UiItem=dict(CurrentLanguage="en"),
        GuiItem=dict(AutoUpdateInterval=0),
        RoutingBasicItem=dict(DomainStrategy="AsIs"),
        TunModeItem=dict(EnableTun=False),
        CoreBasicItem=dict(Loglevel="warning", DefFingerprint="chrome"),
        HysteriaItem=dict(UpMbps=0, DownMbps=0),
        Inbound=[
            dict(
                Protocol="socks",
                LocalPort=port,
                UdpEnabled=True,
                SniffingEnabled=True,
                RouteOnly=False,
                DestOverride=["http", "tls"],
            )
        ],
        SimpleDNSItem=dict(
            AddCommonHosts=False,
            UseSystemHosts=False,
            FakeIP=False,
            DirectDNS="localhost",
            RemoteDNS="localhost",
            BootstrapDNS="localhost",
        ),
        SpeedTestItem=dict(SpeedPingTestUrl="https://127.0.0.1/", SpeedTestTimeout=3),
    )
    write(folder / "guiNConfig.json", app)
    other = [
        dict(enabled=True, domain=["full:other.example"], outboundTag="block"),
        dict(enabled=True, ip=["geoip:private"], outboundTag="direct"),
    ]
    with closing(sqlite3.connect(folder / "guiNDB.db")) as db:
        db.execute(
            "CREATE TABLE RoutingItem (Id TEXT PRIMARY KEY, Remarks TEXT, RuleSet TEXT,"
            "RuleNum INTEGER, IsActive INTEGER, Enabled INTEGER, Sort INTEGER, DomainStrategy TEXT, Locked INTEGER)"
        )
        for i, rows in enumerate((white, other)):
            insert(
                db,
                "RoutingItem",
                dict(
                    Id=str(i + 1),
                    Remarks=["white", "other"][i],
                    RuleSet=json.dumps(rows),
                    RuleNum=len(rows),
                    IsActive=int(i == active),
                    Enabled=1,
                    Sort=i,
                    DomainStrategy="AsIs",
                    Locked=0,
                ),
            )
        db.execute(
            "CREATE TABLE ProfileItem(IndexId TEXT PRIMARY KEY, ConfigType INTEGER, CoreType INTEGER,"
            "ConfigVersion INTEGER, Address TEXT, Port INTEGER, Subid TEXT, Remarks TEXT, Password TEXT,"
            "Network TEXT, StreamSecurity TEXT, AllowInsecure TEXT, Sni TEXT, Fingerprint TEXT, PublicKey TEXT,"
            "ShortId TEXT, ProtoExtra TEXT, TransportExtra TEXT, Finalmask TEXT, CertSha TEXT, DisplayLog INTEGER, PreSocksPort INTEGER)"
        )
        for i in range(1, 7):
            hy = i > 2
            fm = {"quicParams": {"congestion": "bbr"}}
            if i > 4:
                fm.update(
                    udp=[
                        dict(
                            type="udphop",
                            settings=dict(
                                mode="intervalLocal,intervalRemote",
                                interval=5 + i,
                                remotePorts=",".join(str(32100 + i * 10 + j) for j in range(4)),
                            ),
                        )
                    ]
                )
            insert(
                db,
                "ProfileItem",
                dict(
                    IndexId=str(i),
                    ConfigType=7 if hy else 5,
                    CoreType=2,
                    ConfigVersion=4,
                    Address="127.0.0." + str(i),
                    Port=32100 + i * 10,
                    Remarks="Test" + str(i),
                    Subid="",
                    DisplayLog=1,
                    Password=secrets.token_urlsafe(32) if hy else str(uuid.uuid4()),
                    Network="" if hy else "raw",
                    StreamSecurity="tls" if hy else "reality",
                    AllowInsecure="false",
                    Sni="fixture.example",
                    Fingerprint="" if hy else "chrome",
                    CertSha=secrets.token_hex(32) if hy else "",
                    PublicKey="" if hy else base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("="),
                    ShortId="" if hy else secrets.token_hex(8),
                    Finalmask=json.dumps(fm) if hy else "",
                    ProtoExtra="{}"
                    if hy
                    else json.dumps(dict(Flow="xtls-rprx-vision", VlessEncryption="none")),
                    TransportExtra="{}",
                ),
            )
        filename = str(uuid.uuid4()) + ".json"
        insert(
            db,
            "ProfileItem",
            dict(
                IndexId="7",
                ConfigType=2,
                CoreType=2,
                ConfigVersion=4,
                Address=filename,
                Port=0,
                Subid="",
                Remarks="Smart",
                DisplayLog=1,
            ),
        )
        db.commit()
    return port, folder / filename


def run(root, port, observe):
    runtime = root / "binConfigs" / "config.json"
    with subprocess.Popen(
        [str(root / "v2rayN.exe")], cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    ) as app:
        try:
            for _ in range(100):
                time.sleep(0.35)
                if app.poll() is not None:
                    break
                if runtime.is_file():
                    with socket.socket() as sock:
                        sock.settimeout(0.2)
                        if not sock.connect_ex(("127.0.0.1", port)):
                            time.sleep(0.4)
                            live = json.loads(runtime.read_bytes())
                            observe(live, app.pid)
                            return live
            print("startup diagnostics", app.poll(), "runtime written", runtime.is_file(), flush=True)
            for path in (root / "guiLogs").glob("*.txt"):
                lines = path.read_text(errors="ignore").splitlines()
                print("categories", [line.split(":")[0][-50:] for line in lines if "Exception" in line][-4:])
            raise AssertionError("official client did not start its loopback listener")
        finally:
            if app.poll() is None:
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(app.pid)], capture_output=True, timeout=8
                )
                app.wait(8)


def verify_outbound(official, actual):
    assert official["protocol"] == actual["protocol"]
    for key, value in actual["settings"].items():
        assert official["settings"].get(key) == value, ("settings", key)
    for key, value in actual["mux"].items():
        assert official["mux"].get(key) == value, ("mux", key)
    for key, value in actual["streamSettings"].items():
        source = official["streamSettings"].get(key)
        if key == "network" and value == "raw":
            assert source in ("raw", "tcp")
        elif isinstance(value, dict):
            for prop, setting in value.items():
                assert source.get(prop) == setting, (key, prop)
        else:
            assert source == value, key


def matrix():
    assert os.environ.get("GITHUB_ACTIONS") == "true" and os.name == "nt"
    original = Path(os.environ["P3_CORE"]).resolve().parents[2]
    tmp = Path(os.environ["RUNNER_TEMP"]).resolve()
    assert original.is_relative_to(tmp) and not (original / "guiConfigs/guiNDB.db").exists()
    sys.path.insert(0, str(tmp / "中文 双出口 P3D"))
    import compose
    import nodes
    import policy
    import publish
    import sources
    import verify_windows as verify

    white = whitelist()
    native = None
    custom_routing = None
    for active in (0, 1):
        for index in ("1", "7", "3", "5") if active == 0 else ("1", "7"):
            custom = index == "7"
            print(
                "official 7.25.6",
                {"1": "native VLESS", "3": "native HY2", "5": "native HY2-hop", "7": "custom Mix"}[index],
                "other" if active else "white",
                flush=True,
            )
            root = Path(tempfile.mkdtemp(dir=tmp)) / "隔离 测试"
            shutil.copytree(original, root, ignore=shutil.ignore_patterns("guiConfigs", "binConfigs"))
            port, target = fixtures(root, active, index, white)
            loc = sources.location(root, root)
            folder = root.parent / "隔离 工具"
            p = policy.project()
            p["location"] = loc
            rows, strategy = sources.routes(root, "1")
            p.update(rules=policy.import_rules(rows, {}), domainStrategy=strategy)
            p["rules"].insert(0, dict(domain=["full:local.example"], enabled=True, outboundTag="HOME"))
            app = sources.app_settings(root)
            for key, row in sources.profiles(root, list("123456")).items():
                node = nodes.candidate(
                    nodes.from_profile(row, app), "LC" if int(key) % 2 else "HOME", row["Remarks"], key
                )
                nodes.put(p, node, confirmed=True)
            hy, vl, hop = policy.presets(p)
            mix = policy.put_mode(
                p, "Mix", dict(LC=p["modes"][hy]["selected"]["LC"], HOME=p["modes"][vl]["selected"]["HOME"])
            )
            if custom:
                # Pre-launch fixture for the system-wide inbound settings, never an active file.
                native["inbounds"][0]["port"] = port
                (root / "binConfigs").mkdir(exist_ok=True)
                write(sources.live_path(root), native)
                assert publish.save(p, folder)["published"]
                expected = compose.generate(p)[mix]
                write(target, expected)
                publish.enroll(folder, mix, "7", confirm=True)
                p["rules"].insert(1, dict(domain=["full:extra.example"], enabled=True, outboundTag="block"))
                publish.save(p, folder)
                assert publish.apply(folder, mix, confirm=True)
                expected = compose.generate(p)[mix]

            def observe(live, pid):
                assert verify.observe(loc)["pid"] > 0
                if custom:
                    assert live == expected
                    refreshed = compose.generate(p)[mix]
                    assert refreshed == expected, [k for k in expected if refreshed.get(k) != expected[k]]
                    assert verify.running(folder, mix)["index"] == "7"
                    status = verify.diagnose(folder)
                    assert sum(row["loaded"] for row in status["modes"]) == 1
                    print(
                        "confirmed managed copy, mixed owner, active mode and full local policy", flush=True
                    )
                else:
                    official = live["outbounds"][0]
                    donor = next(n for n in p["nodes"].values() if n["source"] == index)
                    actual = donor["outbound"]
                    verify_outbound(official, actual)
                    print("confirmed adapter protocol, transport, trust, mask and MUX fields", flush=True)
                    assert any(
                        r.get("domain") == ["full:other.example"] for r in live["routing"]["rules"]
                    ) == bool(active)
                    assert any(
                        "geosite:cn" in r.get("domain", []) for r in live["routing"]["rules"]
                    ) != bool(active)
                    assert publish.save(p, folder)["published"]
                    print(
                        "confirmed native routing and independent generation with ordinary profile selected",
                        flush=True,
                    )

            live = run(root, port, observe)
            if custom:
                if custom_routing is not None:
                    assert custom_routing == live["routing"]
                    print("confirmed identical smart routing across different active GUI sets", flush=True)
                custom_routing = live["routing"]
            else:
                native = live
            print("confirmed runtime file and active local listener", flush=True)


if __name__ == "__main__":
    matrix()
