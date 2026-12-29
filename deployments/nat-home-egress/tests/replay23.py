"""Issue #23. Independently reconstruct official inbound shapes and replay both actual ZIPs.

From client/ run python -I -B -X utf8 ../tests/replay23.py
Only disposable JSON, no calls to a core, no DNS, network or UI.
"""

import hashlib
import itertools
import os
import socket
import subprocess
import sys
import tempfile
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
TRIALS = HERE.parent / "client" / "trials"


def fixture(native, second, lan, sniff, route, fake, http, tls, quic):
    # ServiceLib/Services/CoreConfig/V2ray/V2rayInboundService.cs 13-100 and 162-181.
    item = dict(
        LocalPort=12051,
        AllowLANConn=lan != "no",
        NewPort4LAN=lan == "independent",
        SecondLocalPortEnabled=second,
        UdpEnabled=True,
        SniffingEnabled=sniff,
        RouteOnly=route,
        DestOverride=[p for p, enabled in (("http", http), ("tls", tls), ("quic", quic)) if enabled],
    )
    tun = dict(EnableTun=native, EnableLegacyProtect=False, Mtu=1440, StrictRoute=True)
    app = dict(Inbound=[item], CoreBasicItem={}, TunModeItem=tun, SimpleDNSItem=dict(FakeIP=fake))

    def build(tag, offset):
        sniffing = dict(
            enabled=sniff, destOverride=item["DestOverride"] + (["fakedns"] if fake else []), routeOnly=route
        )
        return dict(
            protocol="mixed",
            tag=tag,
            port=12051 + offset,
            settings=dict(udp=True),
            listen="127.0.0.1",
            sniffing=sniffing,
        )

    mixed = build("socks", 0)
    entries = [mixed]
    if second:
        entries.append(build("socks2", 1))
    if lan == "shared":
        mixed["listen"] = "0.0.0.0"
    if lan == "independent":
        entries.append(dict(build("socks3", 2), listen="0.0.0.0"))
    rules = []
    if native:
        inbound = dict(
            protocol="tun",
            tag="tun",
            sniffing=mixed["sniffing"],
            settings=dict(
                MTU=1440,
                dns=["192.0.2.53"],
                autoSystemRoutingTable=["0.0.0.0/0"],
                autoSystemWfpBlockLeak=["dns", "misconfigtun"],
            ),
        )
        inbound["sniffing"]["routeOnly"] = True
        entries.append(inbound)
        rules = [
            dict(network="udp", port="135,137-139,5353", outboundTag="block"),
            dict(ip=["224.0.0.0/3", "ff00::/8"], outboundTag="block"),
            dict(process=["self/", "xray/"], port="53", outboundTag="dns"),
            dict(process=["self/", "xray/"], outboundTag="direct"),
            dict(inboundTag=["tun"], port="53", outboundTag="dns"),
        ]
    live = dict(inbounds=entries, routing=dict(rules=rules))
    if fake:
        live["fakedns"] = dict(ipPool="198.18.0.0/15", poolSize=131071)
        live["dns"] = dict(servers=[dict(address="fakedns", domains=["full:example.test"])])
    return app, live


def replay(archive, root):
    import compose
    import probes
    import sources
    import verify_windows as verify
    from common import Refused, file_json, packed

    assert all(Path(m.__file__).parent == archive for m in (compose, sources, verify))
    revised = archive.name == "Workbench-r8.2.zip"
    path = sources.live_path(root)
    path.parent.mkdir()
    bit = [False, True]
    rejected = tested = 0
    for values in itertools.product(bit, bit, ("no", "shared", "independent"), bit, bit, bit, bit, bit, bit):
        app, live = fixture(*values)
        original = deepcopy(app)
        native, second, lan, sniff, route = values[:5]
        path.write_text(packed(live), encoding="utf8")
        expected_rejection = (
            not revised and native and not route and sniff and (second or lan == "independent")
        )
        try:
            base, guards, _ = compose.baseline(root, app)
        except Refused as exc:
            assert expected_rejection and "嗅探" in str(exc), values
            rejected += 1
        else:
            assert not expected_rejection and base["inbounds"] == live["inbounds"]
            assert guards == live["routing"]["rules"]
        assert app == original and file_json(path) == live
        tested += 1
    assert tested == 768 and rejected == (0 if revised else 64)
    print("replay23", archive.name, tested, "official shapes,", rejected, "false refusals")

    def accepts(app, live):
        path.write_text(packed(live), encoding="utf8")
        try:
            compose.baseline(root, app)
        except Refused:
            return False
        return True

    gaps = 0
    for tag, key, value in (
        ("tun", "enabled", False),
        ("tun", "destOverride", ["http"]),
        ("socks", "metadataOnly", True),
        ("socks2", "domainsExcluded", ["private.test"]),
        ("socks3", "ipsExcluded", ["192.0.2.87"]),
        ("socks", "enabled", 1),
    ):
        app, live = fixture(True, True, "independent", True, True, False, True, True, False)
        row = next(i for i in live["inbounds"] if i["tag"] == tag)
        row["sniffing"] = dict(row["sniffing"], **{key: value})  # deliberately detach the TUN object
        admitted = accepts(app, live)
        assert admitted != revised, (tag, key)
        gaps += admitted
    print("replay23", archive.name, gaps, "of 6 invalid rows admitted")
    app, live = fixture(True, True, "independent", True, True, False, True, True, False)
    for i in range(5):
        partial = deepcopy(live)
        partial["routing"]["rules"].pop(i)
        assert not accepts(app, partial)
    app["TunModeItem"]["EnableLegacyProtect"] = True
    assert not accepts(app, live)
    with (
        patch.dict(os.environ, {"SystemRoot": "test"}),
        patch.object(verify, "run_local", return_value=b"224.0.0.1\n"),
    ):
        try:
            verify.query("127.0.0.1", 12051, probes.HOSTS[0])
        except Refused:
            assert revised
        else:
            assert not revised
    print("replay23", archive.name, "five missing-guard cases + legacy refused, multicast refused =", revised)


if __name__ == "__main__":
    assert not sys.flags.optimize and sys.flags.isolated
    sys.path.insert(0, str(HERE))
    import matrix19

    if not sys.argv[1:]:
        for name in ("Workbench-r8.1.zip", "Workbench-r8.2.zip"):
            subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", __file__, name], check=True, timeout=60)
    else:
        archive = TRIALS / sys.argv[1]
        assert hashlib.sha256(archive.read_bytes()).hexdigest() == matrix19.TRIALS[archive.name]
        sys.path.insert(0, str(archive))
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(socket.socket, "connect", side_effect=AssertionError),
            patch.object(socket, "getaddrinfo", side_effect=AssertionError),
            patch.object(subprocess, "Popen", side_effect=AssertionError),
        ):
            replay(archive, Path(temp))
