"""Issue #13. Exercise generated routing in the real Xray binary on loopback.

The mixed inbound receives SOCKS metadata, never a connection to the named
destination. All non-blocking exits (even "direct") end at separate, local
SOCKS sinks. They verify the target and payload and never forward anything.
This checks routing only, not VLESS/HY2 transport, DNS or an Internet exit.
"""

import ipaddress
import os
import secrets
import select
import socket
import sys
import tempfile
import time
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path

LOCAL = "127.0.0.1"
REFUSE = "refuse.example.org"
MAPPED = ("::ffff:192.0.2.4", "::ffff:c000:204")


def address(host, port):
    """Encode a literal IP or a domain with no resolver."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        data = host.encode("ascii")
        addr = bytes([3, len(data)]) + data
    else:
        addr = bytes([1 if ip.version == 4 else 4]) + ip.packed
    return addr + port.to_bytes(2, "big")


def read(sock, size):
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        assert chunk, "local SOCKS stream closed early"
        data.extend(chunk)
    return bytes(data)


def listen(stack, kind=socket.SOCK_STREAM):
    sock = stack.enter_context(socket.socket(type=kind))
    sock.settimeout(4)
    sock.bind((LOCAL, 0))
    if kind == socket.SOCK_STREAM:
        sock.listen()
    return sock


def receive(listener, target, payload, net, refuse):
    """Terminate a single upstream request on loopback. No outbound socket."""
    sock, peer = listener.accept()
    with sock, ExitStack() as stack:
        assert peer[0] == LOCAL
        sock.settimeout(4)
        version, count = read(sock, 2)
        assert version == 5 and 0 in read(sock, count)
        sock.sendall(b"\x05\x00")
        if net == "tcp":
            assert read(sock, len(target) + 3) == b"\x05\x01\x00" + target
            if refuse:
                sock.sendall(b"\x05\x05\x00" + address(*listener.getsockname()))
                return
            sock.sendall(b"\x05\x00\x00" + address(*listener.getsockname()))
            assert read(sock, len(payload)) == payload
        else:
            assert read(sock, 3) == b"\x05\x03\x00"
            kind = read(sock, 1)[0]
            read(sock, {1: 4, 4: 16}[kind] + 2)
            udp = listen(stack, socket.SOCK_DGRAM)
            sock.sendall(b"\x05\x00\x00" + address(*udp.getsockname()))
            packet, sender = udp.recvfrom(2048)
            assert sender[0] == LOCAL and packet == b"\x00\x00\x00" + target + payload


def probe(entry, sinks, host, port, net, expected):
    target = address(host, port)
    payload = secrets.token_bytes(24)
    with socket.socket() as client, socket.socket(type=socket.SOCK_DGRAM) as udp:
        client.settimeout(4)
        client.connect(entry)
        client.sendall(b"\x05\x01\x00")
        assert read(client, 2) == b"\x05\x00"
        if net == "tcp":
            client.sendall(b"\x05\x01\x00" + target + payload)
        else:
            udp.bind((LOCAL, 0))
            client.sendall(b"\x05\x03\x00" + address(*udp.getsockname()))
            reply = read(client, 10)
            assert reply[:8] == b"\x05\x00\x00\x01" + socket.inet_aton(LOCAL)
            udp.sendto(b"\x00\x00\x00" + target + payload, (LOCAL, int.from_bytes(reply[-2:], "big")))
        if expected != "block":
            ready = select.select(list(sinks.values()), [], [], 4)[0]
            assert ready == [sinks[expected]], "wrong or missing local receiver"
            receive(ready[0], target, payload, net, host == REFUSE)
            if host == REFUSE:
                # Keep observing through Xray's disconnect, not just the first route choice.
                try:
                    while client.recv(1024):
                        pass
                except ConnectionResetError:
                    pass
        # Even an unsuccessful exit may not fall through to a second sink.
        assert not select.select(list(sinks.values()), [], [], 0.05)[0]


def run_core(config, cases):
    import test_modes

    assert config["routing"]["domainStrategy"] == "AsIs"
    assert [i["tag"] for i in config["inbounds"]] == ["socks"]
    assert {o["tag"] for o in config["outbounds"]} == {"LC", "HOME", "direct", "block"}
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        log = Path(tmp) / "access.log"
        sinks = {tag: listen(stack) for tag in ("LC", "HOME", "direct")}
        outbounds = []
        for original in config["outbounds"]:
            tag = original["tag"]
            if tag == "block":
                assert original == dict(protocol="blackhole", tag="block")
                outbounds.append(original)
            else:
                server = dict(address=LOCAL, port=sinks[tag].getsockname()[1])
                outbounds.append(dict(tag=tag, protocol="socks", settings=dict(servers=[server])))
        # Retain the complete generated routing object, inbound tag and default
        # outbound order. No DNS servers or freedom outbounds are passed through.
        entry = LOCAL, test_modes.free()
        inbound = dict(config["inbounds"][0], port=entry[1], settings=dict(udp=True))
        assert inbound["listen"] == LOCAL and inbound["protocol"] == "mixed"
        confined = dict(
            routing=deepcopy(config["routing"]),
            inbounds=[inbound],
            outbounds=outbounds,
            log=dict(loglevel="warning", access=str(log)),
        )
        with test_modes.process(confined) as child:
            for host, tag, _, port, net in cases:
                assert child.poll() is None
                probe(entry, sinks, host, port, net, tag)
            assert child.poll() is None
            time.sleep(0.1)
        # A timeout does not count as a block. Require a positive Xray route
        # record for every request and the payload for every successful route.
        accepted = [r for r in log.read_text(encoding="utf8").splitlines() if " accepted " in r]
        assert len(accepted) == len(cases), "missing Xray access evidence"
        for line, (host, tag, number, port, net) in zip(accepted, cases):
            # probe() encodes both mapped forms as 16-byte destinations.
            # Expect the core to report the canonical four-byte address.
            if host in MAPPED:
                host = "192.0.2.4"
            host = f"[{host}]" if ":" in host else host
            arrow = ">>" if number is None else "->"
            assert f"{net}:{host}:{port} [socks {arrow} {tag}]" in line


def rule(tag, **conditions):
    return {"enabled": True, "outboundTag": tag, **conditions}


def check(project, mid, label, cases, published=None):
    import books
    import compose
    import matcher
    from common import file_json, packed

    original = deepcopy(project)
    p = books.view(project, project["modes"][mid]["rule_set"])
    for host, tag, number, port, net in cases:
        match = matcher.analyze(p, host, port=port, net=net)
        assert (match.tag, match.number) == (tag, number), f"{label}: expected {tag} at row {number}"
        assert match.row_id == (p["rule_ids"][number - 1] if number else None)
    config = compose.generate(project)[mid]
    assert config["outbounds"][0]["tag"] == p["default"]
    if published:
        assert config == file_json(published)
        assert ("udphop" in packed(config)) == (label == "A-hop")
    run_core(config, cases)
    assert project == original, "analysis or generation mutated the project"
    print(
        f"core {label} ({len(cases)}) passed offline row, Xray tag, default and sink checks",
        flush=True,
    )


def matrix(fixture):
    import books
    import editor
    import test_workbench as fx

    d = fixture.pair()
    fixture.activate(fixture.bv)
    fixture.edit(d, fixture.b, "pending.example.org", "block")
    assert d.dirty
    before = fx.snapshot(fixture.folder), fx.snapshot(fixture.root)
    state = deepcopy((d.saved, d.project))
    for mid, name, exact, default in (
        (fixture.av, "A-VLESS", "HOME", "LC"),
        (fixture.bv, "B-VLESS", "LC", "HOME"),
        (fixture.ah, "A-hop", "HOME", "LC"),
    ):
        cases = [
            ("example.org", exact, 1, 443, "tcp"),
            ("example.net", default, None, 443, "tcp"),
            ("www.example.org", default, None, 443, "tcp"),
        ]
        check(d.saved, mid, name, cases, fixture.copies[mid])
    check(d.project, fixture.bv, "unpublished B", [("pending.example.org", "block", 2, 443, "tcp")])

    def replace(rows):
        p = deepcopy(books.view(d.saved, fixture.a))
        p.update(rules=[], rule_ids=[], origins={})
        for row in rows:
            editor.edit_rule(p, row, index=len(p["rules"]))
        return p

    def run(p, name, cases):
        check(books.from_view(d.saved, fixture.a, p), fixture.av, name, cases)

    host = "a.example.org"
    p = replace([rule("LC", domain=["domain:example.org"]), fx.site(host, "HOME")])
    run(p, "suffix first", [(host, "LC", 1, 443, "tcp")])
    editor.move_rule(p, p["rule_ids"][1], 0)
    run(p, "exact first", [(host, "HOME", 1, 443, "tcp")])

    p = replace(
        [
            rule("block", port="443", enabled=False),
            rule("direct", domain=["full:example.org"], ruleType=2),
            rule("block", domain=["full:blocked.example.org"]),
            rule("LC", domain=["domain:example.org"], network="tcp"),
            rule("direct", network="udp", port="443"),
            rule("LC", port="1-65535"),
        ]
    )
    run(p, "six rows", [(host, "LC", 4, 443, "tcp")])
    row = rule("HOME", domain=["full:" + host], ip=["192.0.2.1"], port="443,1000-2000", network="tcp")
    editor.edit_rule(p, row, index=editor.position_index("4", 7))
    run(
        p,
        "insert 4 and split branches",
        [
            (host, "HOME", 4, 443, "tcp"),
            (host, "direct", 6, 443, "udp"),
            (host, "LC", 5, 80, "tcp"),
            ("192.0.2.1", "HOME", 4, 1000, "tcp"),
            ("192.0.2.1", "HOME", 4, 2000, "tcp"),
            ("192.0.2.1", "LC", 7, 2001, "tcp"),
            ("192.0.2.1", "direct", 6, 443, "udp"),
            ("blocked.example.org", "block", 3, 443, "udp"),
            ("blocked.example.org", "block", 3, 443, "tcp"),
            ("example.net", "LC", 7, 65535, "tcp"),
        ],
    )

    p = replace([rule("direct", ip=["192.0.2.0/24"]), rule("block", ip=["2001:db8::/32"])])
    run(
        p,
        "CIDR first and last addresses and neighbours",
        [
            ("192.0.1.255", "LC", None, 443, "tcp"),
            ("192.0.2.0", "direct", 1, 443, "tcp"),
            ("192.0.2.255", "direct", 1, 443, "tcp"),
            ("192.0.3.0", "LC", None, 443, "tcp"),
            ("2001:db7:ffff:ffff:ffff:ffff:ffff:ffff", "LC", None, 443, "tcp"),
            ("2001:db8::", "block", 2, 443, "tcp"),
            ("2001:db8:ffff:ffff:ffff:ffff:ffff:ffff", "block", 2, 443, "tcp"),
            ("2001:db9::", "LC", None, 443, "tcp"),
        ],
    )
    p = replace([rule("block", ip=["192.0.2.0/24"]), rule("direct", ip=["::/0"])])
    assert all(address(t, 443)[0] == 4 for t in MAPPED)
    run(
        p,
        "IPv4 + mapped dotted/hex blocked, genuine IPv6 direct",
        [
            ("192.0.2.4", "block", 1, 443, "tcp"),
            (MAPPED[0], "block", 1, 443, "tcp"),
            (MAPPED[1], "block", 1, 443, "tcp"),
            ("2001:db8::4", "direct", 2, 443, "tcp"),
        ],
    )
    p = replace([fx.site(REFUSE, "HOME"), rule("direct", network="tcp")])
    run(p, "HOME refused, no direct fallback", [(REFUSE, "HOME", 1, 443, "tcp")])
    assert state == (d.saved, d.project)
    assert before == (fx.snapshot(fixture.folder), fx.snapshot(fixture.root))
    print("synthetic saved project, draft, grants, copies, active ID, database and runtime bytes unchanged")


if __name__ == "__main__":
    core = Path(os.environ["P3_CORE"]).resolve(strict=True)
    client = Path(__file__).resolve().parents[1] / "client"
    if os.name == "nt":
        assert os.environ["GITHUB_ACTIONS"] == "true"
        tmp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
        assert core.is_relative_to(tmp)
        client = (tmp / "中文 双出口 P3D").resolve(strict=True)
        assert client.is_relative_to(tmp)
        tempfile.tempdir = str(tmp)
    sys.path.insert(0, str(client))
    import test_workbench

    fixture = test_workbench.Workbench()
    try:
        fixture.setUp()
        matrix(fixture)
    finally:
        fixture.doCleanups()
