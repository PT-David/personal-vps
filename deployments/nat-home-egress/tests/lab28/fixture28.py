"""Generate the test policy with the exact Workbench trial. Run only a numeric loopback transport."""

from contextlib import closing
from copy import deepcopy
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile

import books
import compose
import egress
import native_tun
import nodes
import policy
import sources
from common import atomic, packed
from test_modes import CORE
from sniff23 import port_pair
from receivers28 import LOCAL, redirect


def create(stack):
    # Nothing is opened from %APPDATA%, a discovered install or a previous project.
    root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
    (root / "binConfigs").mkdir()
    (root / "guiConfigs").mkdir()
    with closing(sqlite3.connect(sources.database(root))) as db:
        db.execute("CREATE TABLE Fixture(row_id INTEGER)")
        db.commit()
    core = Path(CORE).resolve(strict=True)
    if os.name == "nt":
        tmp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
        assert os.environ.get("GITHUB_ACTIONS") == "true" and core.is_relative_to(tmp)
        assert root.is_relative_to(tmp)
        original = core.parents[2]
        for name in ("v2rayN.exe", "bin/xray/xray.exe", "bin/sing_box/sing-box.exe"):
            file = root / name
            file.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(original / name, file)
        core = root / "bin/xray/xray.exe"
    return dict(root=str(root), data=str(root), core=str(core))


def templates(loc, providers, port, *, sniff=True, block_udp=True, swap=False):
    root = Path(loc["root"])
    app = dict(
        IndexId="lab",
        Inbound=[
            dict(
                Protocol="socks",
                LocalPort=port,
                SecondLocalPortEnabled=True,
                UdpEnabled=True,
                SniffingEnabled=sniff,
                RouteOnly=True,
                DestOverride=["http", "tls", "quic"],
            )
        ],
        CoreBasicItem={},
        SimpleDNSItem=dict(DirectDNS=LOCAL, RemoteDNS=LOCAL, BootstrapDNS=LOCAL),
        TunModeItem=dict(
            EnableTun=False,
            EnableLegacyProtect=False,
            AutoRoute=True,
            StrictRoute=True,
            Mtu=1400,
            EnableIPv6Address=True,
        ),
    )
    mixed = native_tun.mixed_entries(app)
    live = dict(inbounds=mixed, log=dict(loglevel="none"), routing=dict(rules=[]))
    atomic(root / "guiConfigs/guiNConfig.json", app)
    atomic(sources.live_path(root), live)
    p = policy.project()
    p["location"] = loc
    tags = {"A": "LC", "B": "HOME"}
    for k in list(providers)[2:]:
        tags[k] = egress.add(p, "Lab " + k)
    assert tags.keys() == providers.keys()
    mapping = dict(tags)
    if swap:
        mapping["A"], mapping["B"] = tags["B"], tags["A"]
    selection = {}
    for label, tag in mapping.items():
        selection[tag] = nodes.put(
            p, nodes.candidate(providers[label], tag, "Synthetic " + label), confirmed=True
        )

    def target(host, tag):
        return dict(enabled=True, domain=["full:" + host], outboundTag=tag, ruleType=1)

    p["rules"] = [
        dict(enabled=block_udp, network="udp", port="443", outboundTag="block"),
        dict(enabled=True, ip=["192.168.0.0/16"], outboundTag="direct"),
        target("choose-b.test", "HOME"),
        target("deny.routes.test", "block"),
        target("local.routes.test", "direct"),
        *[target(label.lower() + ".routes.test", tag) for label, tag in tags.items()],
    ]
    parent = policy.put_mode(p, "ordinary", selection)
    main = compose.generate(p)[parent]
    if os.name == "nt":
        project = books.upgrade(p, root)
        child = policy.put_mode(
            project, "TUN · ordinary", selection, rule_set=project["modes"][parent]["rule_set"]
        )
        project["modes"][child]["tun_of"] = parent
        both = compose.generate(project, anchors={parent: main})
        assert both[parent] == main
        native = both[child]
        companion = native_tun.verify_build(loc)
    else:
        # Linux only replays the template. No Windows identity or link proof is claimed.
        companion = ""
        app = native_tun.for_kind(app, True)
        entries, prefix = native_tun.project(app, mixed, False, companion)
        atomic(root / "guiConfigs/guiNConfig.json", app)
        atomic(sources.live_path(root), dict(live, inbounds=entries, routing=dict(rules=prefix)))
        native = compose.generate(p)[parent]
    assert native["routing"]["rules"][:5] == native_tun.guard_rules(companion)
    assert main["dns"] == native["dns"] and native["routing"]["rules"][5]["inboundTag"] == ["dns-module"]
    assert native["routing"]["rules"][6:] == main["routing"]["rules"][:-1]
    assert [ob for ob in native["outbounds"] if ob["tag"] != "dns"] == main["outbounds"]
    assert native["inbounds"][-1]["settings"]["autoSystemWfpBlockLeak"] == ["dns", "misconfigtun"]
    assert native["inbounds"][-1]["settings"]["autoSystemRoutingTable"] == ["0.0.0.0/0", "::/0"]
    # Parse only. This is the sole code path that supplies a TUN object to Xray.
    for cfg in (main, native):
        result = subprocess.run(
            [CORE, "run", "-test", "-c", "stdin:"],
            input=packed(cfg).encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=20,
        )
        assert result.returncode == 0 and b"Configuration OK" in result.stdout
    return main, native, mapping


def replay(template, lab, mapping, providers, port, access, *, bad=None):
    cfg = deepcopy(template)
    tun = cfg["inbounds"][-1]["protocol"] == "tun"
    inbound = cfg["inbounds"][-1] if tun else cfg["inbounds"][0]
    if tun:
        # Deliberately replace only the device by a loopback test listener.
        # All five protections still see the same tag and order.
        inbound = dict(
            tag="tun",
            protocol="mixed",
            listen=LOCAL,
            port=port,
            settings=dict(udp=True),
            sniffing=deepcopy(inbound["sniffing"]),
        )
    assert inbound["listen"] == LOCAL and inbound["port"] == port and inbound["protocol"] == "mixed"
    assert inbound["tag"] == ("tun" if tun else "socks")
    cfg["inbounds"] = [inbound]
    cfg["log"] = dict(loglevel="warning", access=str(access))
    assert cfg["dns"]["servers"] == [LOCAL]
    assert set(cfg["dns"]) == {"tag", "servers"}
    reverse = {v: k for k, v in mapping.items()}
    for n, ob in enumerate(cfg["outbounds"]):
        tag = ob["tag"]
        if tag in reverse:
            assert ob == dict(providers[reverse[tag]], tag=tag)
            assert ob["settings"]["address"] == LOCAL
            if bad and bad[0] == tag:
                # Point one synthetic upstream at a bound, non-listening loopback socket.
                ob["settings"]["port"] = bad[1]
        elif tag == "direct":
            cfg["outbounds"][n] = redirect(tag, lab.receivers["direct"])
        elif tag == "block":
            assert ob == dict(protocol="blackhole", tag=tag)
        else:
            assert tag == "dns" and ob == dict(protocol="dns", tag=tag)
    assert cfg["routing"] == template["routing"]
    assert cfg["routing"]["domainStrategy"] == "AsIs"
    return cfg


def gate(slots):
    return port_pair(slots)
