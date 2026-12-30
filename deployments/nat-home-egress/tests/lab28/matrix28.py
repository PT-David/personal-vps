"""Differential receipt log for a sealed application, ordinary SOCKS, and a TUN-tagged mixed listener."""

from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
import re
import socket
import ssl
import time
import select

from receivers28 import Lab, connect, read, LOCAL, process
from fixture28 import create, templates, replay, gate
from stage2 import address
from sniff23 import decode

NOANSWER = (
    TimeoutError,
    ConnectionAbortedError,
    ConnectionResetError,
    BrokenPipeError,
    ssl.SSLEOFError,
    ssl.SSLZeroReturnError,
)


def wait_for_access(path, previous):
    # The access record is independent of the ID at the receiver. One operation at a time.
    end = time.monotonic() + 3
    while time.monotonic() < end:
        rows = path.read_text(encoding="utf8", errors="replace").splitlines() if path.exists() else []
        if len(rows) > previous:
            assert len(rows) == previous + 1
            m = re.search(r"\[(socks|tun) (>>|->) ([\w-]+)\]", rows[-1])
            assert m, "unrecognised route receipt"
            return m.groups()
        time.sleep(0.015)
    raise AssertionError("missing routing record")


def roundtrip(stream, name, marker):
    if name:
        stream.sendall(f"GET /{marker} HTTP/1.1\r\nHost: {name}\r\n\r\n".encode())
        header = b""
        while not header.endswith(b"\r\n\r\n"):
            header += read(stream, 1)
            assert len(header) < 1500
        assert header.startswith(b"HTTP/1.1 200 ") and b"Content-Length: " in header
        data = read(stream, int(header.split(b"Content-Length: ", 1)[1].split(b"\r\n")[0]))
    else:
        stream.sendall((marker + "\n").encode())
        data = b""
        while not data.endswith(b"\n"):
            data += read(stream, 1)
            assert len(data) < 128
        data = data.strip()
    label, got = data.decode().split(":")
    assert marker == got
    return label


def ready(udp, timeout):
    return select.select(list(udp.values()), [], [], timeout)[0]


class Ledger:
    def __init__(self, lab, destination):
        self.lab = lab
        self.dest = destination
        self.rows = []
        self.reused = 0
        self.holds = {}
        self.select("control", "no-proxy", None, {}, None)

    def select(self, combo, entry, port, mapping, access):
        self.combo, self.entry, self.port, self.mapping, self.access = combo, entry, port, mapping, access
        self.lines = 0

    @property
    def via(self):
        return {
            "wpf": "WPF-ordinary-SOCKS",
            "tun": "SOCKS-mixed-tag-tun",
            "socks": "SOCKS-ordinary",
            "no-proxy": "no-proxy",
        }[self.entry]

    def record(
        self,
        name,
        expected,
        received,
        match,
        *,
        traffic,
        dns="literal-address",
        address_family=4,
        tag=None,
        marker=None,
        signal=None,
    ):
        evidence = {}
        if self.access:
            entry, operator, out = wait_for_access(self.access, self.lines)
            self.lines += 1
            direction = self.mapping[expected] if expected in self.mapping else expected
            assert entry == self.entry and out == (tag or direction), (
                self.combo,
                self.entry,
                name,
                "core receipt",
            )
            assert operator == (">>" if match == "default" else "->"), (name, "fallback vs rule")
            # Keep the observed routing decision, mapped to stable synthetic labels.
            observed = {v: k for k, v in self.mapping.items()}.get(out, out)
            evidence.update(core_out=observed, core_match=operator)
        absent = expected in ("block", "unavailable", "closed")
        assert received == ("none" if absent else expected), (name, expected, received)
        assert not self.lab.failures
        row = dict(
            id=marker or self.marker(),
            combination=self.combo,
            entry=self.via,
            case=name,
            traffic=traffic,
            family=address_family,
            dns=dns,
            decision=match,
            expected=expected,
            received=received,
            evidence=signal or "receiver-id-and-response",
            **evidence,
        )
        self.rows.append(row)
        print("lab28", row["id"], self.combo, self.via, name, match, received, flush=True)

    def bypass_while_running(self):
        entry, port, access = self.entry, self.port, self.access
        self.entry, self.port, self.access = "no-proxy", None, None
        try:
            self.tcp("no-proxy-during-listener", "b", "bypass", "no-proxy")
            if self.lab.v6_port:
                self.tcp("no-proxy-v6-loopback", "b", "bypass-v6", "no-proxy", ipv6=True)
        finally:
            self.entry, self.port, self.access = entry, port, access

    def marker(self):
        return ("lab-wpf-" if self.dest.name == "ordinary.json" else "lab-") + f"{len(self.rows) + 1:04d}"

    def tcp(
        self,
        case,
        target,
        expected,
        decision,
        *,
        tls=True,
        ipv6=False,
        retain=None,
        tag=None,
        dns="literal-address",
    ):
        lab = self.lab
        marker = self.marker()
        starts, len_before = len(lab.starts), len(lab.records)
        host = "::1" if ipv6 else LOCAL
        name = target + ".routes.test" if target else None
        negative = expected in ("block", "unavailable")
        received = None
        signal = None
        with ExitStack() as client:
            destination = lab.v6_port if ipv6 and self.port is None else lab.destination
            sock = client.enter_context(connect(self.port, host, destination))
            sock.settimeout(2 if negative else 8)
            try:
                if tls:
                    assert name
                    sock = client.enter_context(lab.client.wrap_socket(sock, server_hostname=name))
                    assert sock.version() == "TLSv1.3"
                received = roundtrip(sock, name, marker)
            except NOANSWER as exc:
                if not negative:
                    raise
                received = "none"
                signal = type(exc).__name__ + "+no-receipt"
            if retain is not None:
                retain.enter_context(client.pop_all())
                self.held = sock
                self.holds[expected] = (sock, name, marker)
        if negative:
            time.sleep(0.12)
            assert len(lab.records) == len_before and len(lab.starts) == starts, (case, "unexpected delivery")
        else:
            assert lab.starts[starts:] == [expected] and lab.records[len_before:] == [
                (marker, expected, name if tls else None)
            ]
        self.record(
            case,
            expected,
            received,
            decision,
            traffic="tls" if tls else ("http" if name else "opaque"),
            dns=dns,
            address_family=6 if ipv6 else 4,
            tag=tag,
            marker=marker,
            signal=signal,
        )

    def datagram(self, case, data, expected, dest_port=443):
        with socket.socket() as control, socket.socket(type=socket.SOCK_DGRAM) as sender:
            control.settimeout(4)
            control.connect((LOCAL, self.port))
            control.sendall(b"\x05\x01\x00")
            assert read(control, 2) == b"\x05\x00"
            sender.bind((LOCAL, 0))
            control.sendall(b"\x05\x03\x00" + address(*sender.getsockname()))
            assert read(control, 3) == b"\x05\x00\x00"
            _, host, port = decode(lambda n: read(control, n))
            assert host == LOCAL and not ready(self.lab.udp, 0)
            sender.sendto(b"\x00\x00\x00" + address(LOCAL, dest_port) + data, (LOCAL, port))
            hits = ready(self.lab.udp, 0.6 if expected == "block" else 5)
            got = "none"
            if hits:
                assert len(hits) == 1
                payload, addr = hits[0].recvfrom(8192)
                assert payload == data and addr[0] == LOCAL
                got = next(k for k, v in self.lab.udp.items() if hits[0] is v)
            assert not ready(self.lab.udp, 0.1)
            self.record(
                case,
                expected,
                got,
                "rule",
                traffic="udp-" + str(dest_port),
                signal="exact-payload" if hits else "no-datagram",
            )

    def resolve(self, *, nx=False):
        # One wire ID, an independently identified DNS receiver and an optional new app request.
        import struct
        from dns27 import packet

        domain = "failed.routes.test" if nx else "b.routes.test"
        query_id = 1000 + len(self.rows)
        question = packet(domain, query_id)
        start_records = len(self.lab.starts)
        with socket.socket() as tcp, socket.socket(type=socket.SOCK_DGRAM) as udp:
            tcp.settimeout(4)
            udp.settimeout(5)
            udp.bind((LOCAL, 0))
            assert not ready(self.lab.udp, 0)
            if self.entry == "tun":
                tcp.connect((LOCAL, self.port))
                tcp.sendall(b"\x05\x01\x00")
                assert read(tcp, 2) == b"\x05\x00"
                tcp.sendall(b"\x05\x03\x00" + address(*udp.getsockname()))
                assert read(tcp, 3) == b"\x05\x00\x00"
                _, bind, port = decode(lambda n: read(tcp, n))
                assert bind == LOCAL
                udp.sendto(b"\0\0\0" + address(LOCAL, 53) + question, (LOCAL, port))
                expected = "A"
            else:
                expected = "direct"
                udp.sendto(question, (LOCAL, self.lab.receivers["direct"]))
            hits = ready(self.lab.udp, 5)
            assert len(hits) == 1 and hits[0] is self.lab.udp[expected], "unexpected DNS receiver"
            observed = next(k for k, v in self.lab.udp.items() if hits[0] is v)
            incoming, origin = hits[0].recvfrom(8192)
            assert origin[0] == LOCAL and incoming[12 : len(question)] == question[12:]
            rr = b"" if nx else b"\xc0\x0c\x00\x01\x00\x01\x00\x00\x00\x20\x00\x04" + socket.inet_aton(LOCAL)
            answer = (
                incoming[:2]
                + struct.pack("!5H", 0x8183 if nx else 0x8180, 1, int(not nx), 0, 0)
                + question[12:]
                + rr
            )
            hits[0].sendto(answer, origin)
            reply, _ = udp.recvfrom(8192)
            if self.entry == "tun":
                assert reply[:4] == b"\x00\x00\x00\x01"
                reply = reply[10:]
            actual_id, flags, qd, an, _, _ = struct.unpack("!6H", reply[:12])
            assert query_id == actual_id and qd == 1 and an == int(not nx)
            assert flags & 0x8000 and flags & 0xF == (3 if nx else 0), (flags, an)
            if not nx:
                assert reply[-4:] == socket.inet_aton(LOCAL)
            assert not ready(self.lab.udp, 0.16) and len(self.lab.starts) == start_records
        if self.entry == "tun":
            # One DNS inbound and the DNS module outbound. The physical receiver
            # is separate evidence, checked even if logging is incomplete.
            time.sleep(0.08)
            lines = self.access.read_text(encoding="utf8", errors="replace").splitlines()
            fresh = lines[self.lines :]
            assert any("[tun -> dns]" in line for line in fresh)
            assert all("[tun -> dns]" in line or "[dns-module -> LC]" in line for line in fresh)
            self.lines = len(lines)
        path = "tag-53/A" if self.entry == "tun" else "app-local/direct"
        row = dict(
            id=self.marker(),
            combination=self.combo,
            entry=self.via,
            case="dns-failure" if nx else "dns-success",
            traffic="udp-dns",
            family=4,
            dns=path,
            decision="stop-NXDOMAIN" if nx else "A-record",
            query_id=query_id,
            rcode=flags & 0xF,
            expected=expected,
            received=observed,
            evidence="question-and-reply-id",
        )
        self.rows.append(row)
        print("lab28", row["id"], path, "DNS rcode", flags & 0xF, flush=True)
        if not nx:
            self.tcp("application-resolved-ip", "b", "B", "rule", dns=path)
            self.tcp("resolved-ip-no-name", None, "A", "default", tls=False, dns=path)

    def http3(self, *, fallback=False):
        from http328 import request

        marker = self.marker()
        actual, counts = request(self.lab, self.port, marker)
        if self.port:
            case = "h3-sniff-off" if fallback else "h3-visible-name"
            expected = "A" if fallback else "B"
            decision = "default" if fallback else "rule"
        else:
            case = "h3-no-proxy"
            expected = "bypass"
            decision = "no-proxy"
        self.record(
            case, expected, actual, decision, traffic="http3", marker=marker, signal="h3-both-handshakes-and-id"
        )
        self.rows[-1].update(status=200, alpn="h3", quic_version=1, datagrams=counts, hostname_verified=True)

    def finish(self):
        assert not self.lab.failures and not ready(self.lab.udp, 0.15)
        assert len(self.lab.starts) + self.reused == len(self.lab.records)
        assert len(self.lab.records) == len(set(key for key, _, _ in self.lab.records))
        assert len({row["id"] for row in self.rows}) == len(self.rows)
        self.dest.write_text(json.dumps(self.rows, indent=2) + "\n", encoding="utf8")


@contextmanager
def stage(log, loc, clients, kind, tun=True, *, sniff=True, swap=False, down=False, block=True):
    lab = log.lab
    with ExitStack() as held, ExitStack() as reserved:
        port = gate(reserved)
        ordinary, native, mapping = templates(loc, clients, port, sniff=sniff, swap=swap, block_udp=block)
        access = lab.folder / (str(len(log.rows)) + "-log.txt")
        stopped = None
        if down:
            missing = held.enter_context(
                socket.socket(type=socket.SOCK_DGRAM if "HY2" in kind else socket.SOCK_STREAM)
            )
            missing.bind((LOCAL, 0))
            stopped = (mapping["B"], missing.getsockname()[1])
        config = replay(native if tun else ordinary, lab, mapping, clients, port, access, bad=stopped)
        reserved.close()
        log.select(kind, "tun" if tun else "socks", port, mapping, access)
        with process(config) as running:
            yield
            assert running.poll() is None and lab.server_process.poll() is None


def old_stream(log):
    before = len(log.lab.records)
    try:
        log.held.settimeout(3)
        closed = log.held.recv(1) == b""
    except (ConnectionAbortedError, ConnectionResetError, ssl.SSLEOFError, ssl.SSLZeroReturnError):
        closed = True
    assert closed and len(log.lab.records) == before
    log.access = None
    log.record(
        "prior-stream-after-client-stop",
        "closed",
        "none",
        "closed",
        traffic="previous-tls",
        signal="EOF-or-reset",
    )
    log.rows[-1]["stream"] = log.holds["B"][2]
    log.holds.clear()


def exercise(dest, check=lambda _: None):
    import base64
    import hashlib
    import sniff23

    quic = base64.b64decode(
        Path(sniff23.__file__).with_name("initial23.b64").read_bytes().strip(), validate=True
    )
    assert hashlib.sha256(quic).hexdigest() == "c39698d15117577ba835afe6bcd866b0061d790b73bb75d9db73b39c0af19bca"
    with ExitStack() as all_tests:
        loc = create(all_tests)
        lab = Lab(all_tests)
        log = Ledger(lab, dest)
        log.tcp("no-proxy-before", "b", "bypass", "no-proxy")
        log.http3()
        if lab.v6_port:
            log.tcp("no-proxy-v6-before", "b", "bypass-v6", "no-proxy", ipv6=True)
        for kind in ("VLESS", "HY2", "HY2-hop", "MULTI"):
            names = ("A", "B", "C", "D") if kind == "MULTI" else ("A", "B")
            with ExitStack() as servers:
                clients = lab.endpoints(servers, names, "HY2" if kind == "MULTI" else kind)
                for tun in (False, True):
                    with ExitStack() as old:
                        with stage(log, loc, clients, kind, tun):
                            if tun:
                                log.bypass_while_running()
                            log.tcp(
                                "specified-a",
                                "a",
                                "A",
                                "rule",
                                retain=old if kind == "HY2-hop" and tun else None,
                            )
                            log.tcp("specified-b", "b", "B", "rule", retain=old)
                            log.tcp("other-sni", "other", "A", "default")
                            if kind in ("VLESS", "HY2"):
                                check(kind + ("-mixed-with-tun-tag" if tun else "-ordinary"))
                            if kind == "MULTI":
                                log.tcp("specified-c", "c", "C", "rule")
                                log.tcp("specified-d", "d", "D", "rule")
                            if kind in ("VLESS", "HY2"):
                                log.tcp("sni-denied", "deny", "block", "rule")
                                log.tcp("only-http-host", "b", "B", "rule", tls=False)
                                log.tcp("no-visible-domain", None, "A", "default", tls=False)
                                log.tcp("v6-numeric", "b", "B", "rule", ipv6=True)
                                log.tcp("direct-control", "local", "direct", "rule")
                                log.datagram("udp443-denied", log.marker().encode(), "block")
                                log.http3()
                            if kind == "HY2":
                                log.resolve()
                                log.resolve(nx=True)
                                log.datagram("quic-initial-denied", quic, "block")
                                log.datagram("quic-initial-lab-port", quic, "B", 8443)
                            if kind == "HY2-hop" and tun:
                                exercise_hop(log)
                        old_stream(log)
                if kind == "VLESS":
                    with stage(log, loc, clients, kind + "-swapped", True, swap=True):
                        log.tcp("new-stream-after-swap", "b", "A", "rule")
                        check("VLESS-new-after-swap")
                    with stage(log, loc, clients, kind + "-sniff-off", True, sniff=False):
                        log.tcp("visible-not-read", "b", "A", "default")
                        log.http3(fallback=True)
                    with stage(log, loc, clients, kind + "-upstream-down", True, down=True):
                        log.tcp("upstream-down", "b", "unavailable", "rule", tag="HOME")
                        log.tcp("other-exit-remains", "a", "A", "rule")
                if kind == "HY2":
                    with stage(log, loc, clients, kind + "-upstream-down", True, down=True):
                        log.tcp("upstream-down", "b", "unavailable", "rule", tag="HOME")
                        log.tcp("other-exit-remains", "a", "A", "rule")
        log.select("control", "no-proxy", None, {}, None)
        log.tcp("no-proxy-after", "b", "bypass", "no-proxy")
        if lab.v6_port:
            log.tcp("no-proxy-v6-after", "b", "bypass-v6", "no-proxy", ipv6=True)
        log.finish()
        return log.rows


def exercise_hop(log):
    """Observe both changing ports within a single client run. Reuse both TLS streams."""
    for relay in log.lab.relays.values():
        relay.begin()
    end = time.monotonic() + 27
    while time.monotonic() < end:
        time.sleep(1.0)
        # Keep the original TCP streams open, without starting a new upstream connection.
        counts = {k: relay.counts() for k, relay in log.lab.relays.items()}
        hopped = all(min(pair) > 1 for pair in counts.values())
        for tag in ("A", "B"):
            stream, name, original = log.holds[tag]
            marker = log.marker()
            before, starts = len(log.lab.records), len(log.lab.starts)
            observed = roundtrip(stream, name, marker)
            assert observed == tag and log.lab.records[before:] == [(marker, tag, name)]
            assert len(log.lab.starts) == starts
            log.reused += 1
            log.rows.append(
                dict(
                    id=marker,
                    combination=log.combo,
                    entry=log.via,
                    case="existing-stream-after-hop" if hopped else "keep-stream-active",
                    traffic="tls",
                    family=4,
                    dns="literal-address",
                    decision="reuse",
                    stream=original,
                    evidence="same-tls-receiver-id-and-response",
                    expected=tag,
                    received=observed,
                    distinct_destination_ports=counts[tag][0],
                    distinct_source_ports=counts[tag][1],
                )
            )
        if hopped:
            print("lab28 distinct relay destination and client source ports", counts, flush=True)
            for tag in ("A", "B"):
                log.tcp("new-stream-across-hop", tag.lower(), tag, "rule")
            return
    raise AssertionError("did not observe both ends changing on both paths")
