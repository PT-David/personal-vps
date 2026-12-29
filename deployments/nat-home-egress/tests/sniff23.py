"""#23. Send a real ClientHello after an IP-only SOCKS handshake. No external destinations.

Every outbound including direct ends at its own loopback SOCKS receiver.
Repeat the block controls with Xray's own blackhole and three negative sinks.
"""

import base64
import hashlib
import ipaddress
import os
import select
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from io import BytesIO
from pathlib import Path

from stage2 import LOCAL, address, listen, read, rule

IP = "192.0.2.87"
B = "choose-b.test"
A = "other-a.test"
COVER = "outer-only.test"
DENIED = "deny.test"
DIAGNOSTIC = "monitor.test"
TAGS = {"LC": "A", "HOME": "B", "direct": "direct", "block": "block"}


def port_pair(reservation):
    """Reserve both transports of both consecutive ports while independent sinks are allocated."""
    for _ in range(64):
        with ExitStack() as attempt:
            try:
                tcp = attempt.enter_context(socket.socket())
                tcp.bind((LOCAL, 0))
                port = tcp.getsockname()[1]
                if port >= 65530:
                    continue
                for kind, offset in ((socket.SOCK_STREAM, 1), (socket.SOCK_DGRAM, 0), (socket.SOCK_DGRAM, 1)):
                    entry = attempt.enter_context(socket.socket(type=kind))
                    entry.bind((LOCAL, port + offset))
            except OSError:
                continue
            reservation.enter_context(attempt.pop_all())
            return port
    raise AssertionError("no free local port pair")


@contextmanager
def loopback(cfg):
    """Surface bounded startup errors from this loopback-only test configuration."""
    from common import packed, NO_WINDOW

    assert all(i["protocol"] == "mixed" and i["listen"] == LOCAL for i in cfg["inbounds"])
    assert all(
        o["protocol"] == "blackhole"
        or (o["protocol"] == "socks" and all(s["address"] == LOCAL for s in o["settings"]["servers"]))
        for o in cfg["outbounds"]
    )
    with (
        tempfile.TemporaryFile() as output,
        subprocess.Popen(
            [os.environ["P3_CORE"], "run", "-c", "stdin:"],
            stdin=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdout=output,
            creationflags=NO_WINDOW,
        ) as child,
    ):
        try:
            child.stdin.write(packed(cfg).encode())
            child.stdin.close()
            for _ in range(80):
                if child.poll() is not None:
                    output.seek(0)
                    raise AssertionError(
                        (
                            "loopback core startup",
                            child.returncode,
                            output.read(1500).decode("utf8", "replace"),
                        )
                    )
                with socket.socket() as check:
                    check.settimeout(0.2)
                    if check.connect_ex((LOCAL, cfg["inbounds"][-1]["port"])) == 0:
                        break
                time.sleep(0.06)
            else:
                raise AssertionError("no loopback listener")
            yield child
        finally:
            if child.poll() is None:
                child.kill()


def hello(name):
    # Asking OpenSSL for a literal address suppresses SNI. No trust changes or TLS server needed.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    outgoing = ssl.MemoryBIO()
    stream = ctx.wrap_bio(ssl.MemoryBIO(), outgoing, server_hostname=name or IP)
    try:
        stream.do_handshake()
    except ssl.SSLWantReadError:
        pass
    buf = outgoing.read()
    assert buf[0] == 22 and buf[5] == 1 and len(buf) == 5 + int.from_bytes(buf[3:5], "big")
    assert (name.encode() in buf) if name else all(s.encode() not in buf for s in (IP, B, A, COVER))
    return buf


def decode(take):
    kind = take(1)[0]
    if kind == 3:
        host = take(take(1)[0]).decode("ascii")
    else:
        assert kind in (1, 4)
        host = str(ipaddress.ip_address(take(4 if kind == 1 else 16)))
    return kind, host, int.from_bytes(take(2), "big")


def observe(receiver, datagram, payload):
    # Read the actual ATYP and destination, rather than constructing a reply from the prediction.
    peer, sender = receiver.accept()
    with peer, ExitStack() as stack:
        assert sender[0] == LOCAL
        peer.settimeout(4)

        def take(n):
            return read(peer, n)

        version, count = take(2)
        assert version == 5 and 0 in take(count)
        peer.sendall(b"\x05\x00")
        assert take(3) == (b"\x05\x03\x00" if datagram else b"\x05\x01\x00")
        target = decode(take)
        if datagram:
            udp = listen(stack, socket.SOCK_DGRAM)
            peer.sendall(b"\x05\x00\x00" + address(*udp.getsockname()))
            packet, sender = udp.recvfrom(65535)
            assert sender[0] == LOCAL
            incoming = BytesIO(packet)
            assert incoming.read(3) == b"\x00\x00\x00"
            target = decode(incoming.read)
            assert incoming.read() == payload
        else:
            peer.sendall(b"\x05\x00\x00" + address(*receiver.getsockname()))
            assert take(len(payload)) == payload
        return target


def send(port, sinks, submitted, payload, network, dest_port, blackhole=False):
    target = address(submitted, dest_port)
    datagram = network == "udp"
    if submitted == IP:
        assert target == b"\x01\xc0\x00\x02\x57" + dest_port.to_bytes(2, "big")
    elif submitted == "224.0.0.1":
        # Guard control only. A TCP SOCKS address field; no socket sends to this destination.
        assert not datagram and target == b"\x01\xe0\x00\x00\x01" + dest_port.to_bytes(2, "big")
    else:
        assert target[0] == 3
    with socket.socket() as client, socket.socket(type=socket.SOCK_DGRAM) as udp:
        client.settimeout(4)
        client.connect((LOCAL, port))
        client.sendall(b"\x05\x01\x00")
        assert read(client, 2) == b"\x05\x00"
        if datagram:
            udp.bind((LOCAL, 0))
            client.sendall(b"\x05\x03\x00" + address(*udp.getsockname()))
        else:
            # No domain or application bytes in this write for a numeric probe.
            client.sendall(b"\x05\x01\x00" + target)
        assert read(client, 3) == b"\x05\x00\x00"
        _, bound, relay = decode(lambda n: read(client, n))
        if datagram:
            assert bound == LOCAL and 0 < relay < 65536
            udp.sendto(b"\x00\x00\x00" + target + payload, (LOCAL, relay))
        else:
            # Send the ClientHello / HTTP Host only AFTER Xray accepted the SOCKS destination.
            client.sendall(payload)
        ready = select.select(list(sinks.values()), [], [], 0.55 if blackhole else 5)[0]
        if blackhole:
            assert not ready, "blackhole leaked to a receiver"
            return target[0], "none", None
        assert len(ready) == 1, "missing or multiple receivers"
        hit = next(name for name, sock in sinks.items() if sock == ready[0])
        observed = observe(ready[0], datagram, payload)
        assert not select.select(list(sinks.values()), [], [], 0.055)[0], "second receiver was used"
        return target[0], hit, observed


def generated(fixture, sniff, route, quic, before, lan):
    import compose
    from test_inbound23 import switch

    # One default, one literal domain route, two explicit controls. Only the test project is modified.
    project = deepcopy(fixture.p)
    project["rules"] = before + [
        rule("HOME", domain=["full:" + B]),
        rule("block", domain=["full:" + DENIED]),
        rule("direct", domain=["full:" + DIAGNOSTIC]),
    ]
    switch(fixture, sniff=sniff, route=route, quic=quic, lan=lan)
    cfg = compose.generate(project)[fixture.vl]
    assert cfg["outbounds"][0]["tag"] == "LC" and cfg["routing"]["domainStrategy"] == "AsIs"
    tags = ["socks", "socks2"] + (["socks3"] if lan else [])
    assert [s["tag"] for s in cfg["inbounds"]] == tags
    return cfg


def run_group(
    fx, label, cases, *, sniff=True, route=False, quic=False, before=None, blackhole=False, lan=False
):
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        reservation = stack.enter_context(ExitStack())
        fx.port = fx.app["Inbound"][0]["LocalPort"] = port_pair(reservation)
        cfg = generated(fx, sniff, route, quic, before or [], lan)
        log = Path(tmp) / "access.log"
        ins = deepcopy(cfg["inbounds"])
        if lan:
            # The wildcard from the generated template must never be opened.
            # Test the exact socks3 parser, tag and routes only inside loopback.
            assert ins[-1]["tag"] == "socks3" and ins[-1]["listen"] == "0.0.0.0"
            ins[-1].update(listen=LOCAL, port=port_pair(reservation))
        assert all(i["listen"] == LOCAL and i["protocol"] == "mixed" for i in ins)
        assert {o["tag"] for o in cfg["outbounds"]} == TAGS.keys()
        sinks, outbounds = {}, []
        for original in cfg["outbounds"]:
            tag = original["tag"]
            if blackhole and tag == "block":
                assert original == dict(protocol="blackhole", tag="block")
                outbounds.append(original)
            else:
                listener = sinks[TAGS[tag]] = listen(stack)
                server = dict(address=LOCAL, port=listener.getsockname()[1])
                outbounds.append(dict(protocol="socks", tag=tag, settings=dict(servers=[server])))
        # Only the inbounds, routing and exit order survive. No real proxy, OS DNS or freedom.
        confined = dict(
            inbounds=ins,
            routing=cfg["routing"],
            outbounds=outbounds,
            log=dict(access=str(log), loglevel="warning"),
        )
        observed = []
        assert {s.getsockname()[1] for s in sinks.values()}.isdisjoint(i["port"] for i in ins)
        reservation.close()
        with loopback(confined) as child:
            for inbound in ins[-1:] if lan else ins:
                for name, host, data, net, port, want, final in cases:
                    assert child.poll() is None
                    kind, hit, actual = send(inbound["port"], sinks, host, data, net, port, blackhole)
                    detail = (label, inbound["tag"], name, kind, hit, actual, int(hit == "direct"))
                    print("lan23 result" if lan else "sniff23 result", *detail, flush=True)
                    if blackhole:
                        assert hit == "none" and actual is None
                    else:
                        assert hit == want, (detail, want)
                        assert actual == (1 if final == IP else 3, final, port), (detail, final)
                    observed.append(detail)
            time.sleep(0.15)
            assert child.poll() is None and not select.select(list(sinks.values()), [], [], 0)[0]
        if blackhole:
            lines = [r for r in log.read_text(encoding="utf8").splitlines() if " accepted " in r]
            assert len(lines) == len(observed) and all("-> block]" in r for r in lines), lines
        return observed


def matrix(fx):
    q = base64.b64decode(Path(__file__).with_name("initial23.b64").read_bytes().strip(), validate=True)
    assert hashlib.sha256(q).hexdigest() == "c39698d15117577ba835afe6bcd866b0061d790b73bb75d9db73b39c0af19bca"
    assert len(q) == 1200 and q[1:5] == b"\x00\x00\x00\x01"
    http = b"GET / HTTP/1.1\r\nHost: " + B.encode() + b"\r\nConnection: close\r\n\r\n"
    results = []
    for label, sniff, route in (("rewrite", True, False), ("route", True, True), ("off", False, False)):

        def target(name):
            return name if sniff and not route else IP

        cases = [
            ("socks-domain", B, hello(None), "tcp", 443, "B", B),
            ("tls-B", IP, hello(B), "tcp", 443, "B" if sniff else "A", target(B)),
            ("tls-A", IP, hello(A), "tcp", 443, "A", target(A)),
            ("no-sni", IP, hello(None), "tcp", 443, "A", IP),
            ("outer-only", IP, hello(COVER), "tcp", 443, "A", target(COVER)),
            ("http-host", IP, http, "tcp", 80, "B" if sniff else "A", target(B)),
            ("no-quic", IP, q, "udp", 443, "A", IP),
            ("direct-control", DIAGNOSTIC, hello(None), "tcp", 443, "direct", DIAGNOSTIC),
        ]
        results += run_group(fx, label, cases, sniff=sniff, route=route)
        results += run_group(
            fx,
            label + "-quic",
            [("quic", IP, q, "udp", 443, "B" if sniff else "A", target(B))],
            sniff=sniff,
            route=route,
            quic=True,
        )
    results += run_group(
        fx,
        "early",
        [("tls-B", IP, hello(B), "tcp", 443, "A", B)],
        before=[rule("LC", network="tcp", port="443")],
    )
    denied = [
        ("tls-denied", IP, hello(DENIED), "tcp", 443, "block", DENIED),
        ("udp443", IP, q, "udp", 443, "block", B),
    ]
    for monitored in (True, False):
        results += run_group(
            fx,
            "instrumented" if monitored else "blackhole",
            denied,
            quic=True,
            before=[rule("block", network="udp", port="443")],
            blackhole=not monitored,
        )
    assert len(results) == 64
    direct = [r for r in results if r[-1]]
    assert len(direct) == 6 and all(r[2] == "direct-control" for r in direct)
    print(
        "sniff23 passed 64 cases, 2 real mixed inbounds, 6/6 direct controls, 0/58 unexpected direct",
        flush=True,
    )


def independent_lan(fx):
    results = []
    for label, sniff, route in (("rewrite", True, False), ("route", True, True), ("off", False, False)):
        cases = [
            ("tls-B", IP, hello(B), "tcp", 443, "B" if sniff else "A", B if sniff and not route else IP),
            ("tls-A", IP, hello(A), "tcp", 443, "A", A if sniff and not route else IP),
            ("no-sni", IP, hello(None), "tcp", 443, "A", IP),
            ("direct-control", DIAGNOSTIC, hello(None), "tcp", 443, "direct", DIAGNOSTIC),
        ]
        results += run_group(fx, label, cases, sniff=sniff, route=route, lan=True)
    assert len(results) == 12 and all(
        r[1] == "socks3" and r[-1] == (r[2] == "direct-control") for r in results
    )
    print(
        "lan23 passed 12 socks3 cases on loopback only, 3/3 direct controls, 0/9 unexpected direct",
        flush=True,
    )


def main():
    assert not sys.flags.optimize
    core = Path(os.environ["P3_CORE"]).resolve(strict=True)
    client = Path(__file__).resolve().parents[1] / "client"
    if os.name == "nt":
        tmp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
        assert os.environ["GITHUB_ACTIONS"] == "true" and core.is_relative_to(tmp)
        client = (tmp / "中文 双出口 P3D").resolve(strict=True)
        assert client.is_relative_to(tmp)
        tempfile.tempdir = str(tmp)
    sys.path.insert(0, str(client))
    import test_modes

    fixture = test_modes.Cases()
    try:
        fixture.setUp()
        matrix(fixture)
        independent_lan(fixture)
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    main()
