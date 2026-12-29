"""#19 loopback proof. Forward nothing. No website, external DNS, VPN or real profile.

Only the disposable Xray's mixed inbound and SOCKS receivers use sockets.
The real ordered routes and default are kept. Synthetic SOCKS payloads stand in for
HTTPS, so a simulated reply proves only the tagged receiver and result handling.
"""

import secrets
import select
import socket
import unittest
from contextlib import ExitStack
from copy import deepcopy
from ipaddress import IPv4Address
from unittest.mock import patch

import matcher
import policy
import probes
import test_modes
import test_verification19
import verify_windows as verify
from common import file_json

LOCAL = "127.0.0.1"


def read(stream, count):
    data = bytearray()
    while len(data) < count:
        block = stream.recv(count - len(data))
        assert block, "unexpected EOF from local server"
        data.extend(block)
    return bytes(data)


def packet(host):
    data = host.encode("ascii")
    return b"\x05\x01\x00\x03" + bytes([len(data)]) + data + (443).to_bytes(2, "big")


class Receivers:
    """Each proxy and even direct has its own rejecting, non-forwarding receiver."""

    def __init__(self, stack, cfg, targets):
        assert cfg["routing"]["domainStrategy"] == "AsIs"
        assert all(i["tag"] == "socks" for i in cfg["inbounds"])
        self.cfg = cfg
        self.targets = targets
        self.address = {k: IPv4Address("198.51.100." + str(i)) for i, k in enumerate(targets, 31)}
        self.fail = {}
        self.records = []
        self.sinks = {}
        exits = []
        for ob in cfg["outbounds"]:
            key = ob["tag"]
            if key == "block":
                assert ob["protocol"] == "blackhole"
                exits.append(ob)
                continue
            sock = stack.enter_context(socket.socket())
            sock.settimeout(4)
            sock.bind((LOCAL, 0))
            sock.listen()
            self.sinks[key] = sock
            server = dict(address=LOCAL, port=sock.getsockname()[1])
            exits.append(dict(tag=key, protocol="socks", settings=dict(servers=[server])))
        assert "direct" in self.sinks and set(targets) <= self.sinks.keys()
        self.entry = (LOCAL, test_modes.free())
        config = dict(
            log=dict(loglevel="none"),
            routing=deepcopy(cfg["routing"]),
            inbounds=[dict(tag="socks", listen=LOCAL, port=self.entry[1], protocol="mixed")],
            outbounds=exits,
        )
        self.process = stack.enter_context(test_modes.process(config))
        stack.enter_context(patch.object(verify, "reference", side_effect=self.sample))
        stack.enter_context(patch.object(verify, "query", side_effect=self.request))

    def ready(self, timeout):
        return select.select(list(self.sinks.values()), [], [], timeout)[0]

    def sample(self, loc, cfg, tag, domain=None):
        domain = domain or policy.TARGETS[tag]
        assert cfg == self.cfg and self.targets[tag] == domain
        return self.exchange(self.sinks[tag].getsockname(), tag, domain, "reference")

    def request(self, host, port, domain):
        assert host in (LOCAL, "::1") and port == self.cfg["inbounds"][0]["port"]
        tag = next(k for k, v in self.targets.items() if v == domain)
        return self.exchange(self.entry, tag, domain, "combination")

    def exchange(self, entry, tag, domain, phase):
        """Send the hostname as data. Never resolve it; return one test-only IPv4 packet."""
        assert self.process.poll() is None and entry[0] == LOCAL
        payload = secrets.token_bytes(20)
        target = packet(domain)
        with socket.socket() as client:
            client.settimeout(4)
            client.connect(entry)
            client.sendall(b"\x05\x01\x00")
            if phase == "combination":
                assert read(client, 2) == b"\x05\x00"
            client.sendall(target + payload)
            # Any request observed by *another* receiver, including direct, is fatal.
            assert self.ready(4) == [self.sinks[tag]], "missing or incorrect local receiver"
            peer, addr = self.sinks[tag].accept()
            with peer:
                assert addr[0] == LOCAL
                peer.settimeout(4)
                version, count = read(peer, 2)
                assert version == 5 and 0 in read(peer, count)
                peer.sendall(b"\x05\x00")
                if phase == "reference":
                    assert read(client, 2) == b"\x05\x00"
                assert read(peer, len(target)) == target
                self.records.append((phase, tag, domain))
                mode = self.fail.get(tag)
                reply = (
                    b"\x05"
                    + (b"\x05" if mode == "refuse" else b"\x00")
                    + b"\x00\x01"
                    + socket.inet_aton(LOCAL)
                    + b"\x00\x00"
                )
                peer.sendall(reply)
                if mode == "refuse":
                    if phase == "combination":
                        try:
                            # Wait for the isolated core to close the rejected connection.
                            while client.recv(256):
                                pass
                        except ConnectionResetError:
                            pass
                    assert not self.ready(0.15), "retried through a different receiver"
                    raise ConnectionRefusedError("local synthetic rejection")
                assert read(peer, len(payload)) == payload
                assert read(client, 2) == b"\x05\x00"
                kind = read(client, 2)[1]
                read(client, {1: 4, 4: 16}[kind] + 2)
                if mode == "timeout":
                    client.settimeout(0.16)
                    try:
                        client.recv(1)
                    except TimeoutError:
                        assert not self.ready(0)
                        raise
                    raise AssertionError("expected local read timeout")
                peer.sendall(self.address[tag].packed)
                result = IPv4Address(read(client, 4))
                assert not self.ready(0)
                return result

    def verify_routes(self, folder, mid, jp, us):
        """Exercise a success, isolated C rejection/timeout, same IP, dynamic IP, missing sample."""
        assert set(self.targets) == {"LC", "HOME", jp, us}
        ref = verify.establish(folder, mid)
        assert ref.values == self.address

        def expect(baseline=ref, **exceptions):
            start = len(self.records)
            results = verify.compare(folder, mid, baseline)
            assert results == {k: exceptions.get(k, verify.MATCH) for k in self.targets}
            assert self.records[start:] == [
                ("combination", k, v) for k, v in self.targets.items() if k in baseline.values
            ]
            assert not self.ready(0.06)

        expect()
        for mode in ("refuse", "timeout"):
            self.fail[jp] = mode
            expect(**{jp: verify.FAILED})
        self.fail.clear()
        self.address[jp] = self.address[us]
        expect(**{jp: verify.SAME, us: verify.SAME})
        same = verify.establish(folder, mid)
        expect(same, **{jp: verify.SAME, us: verify.SAME})
        self.address[jp] = ref.values[jp]
        self.address["HOME"] = IPv4Address("203.0.113.170")
        expect(HOME=verify.CHANGED)
        assert ref.values["HOME"] != self.address["HOME"]
        self.address["HOME"] = ref.values["HOME"]
        self.fail[jp] = "refuse"
        partial = verify.establish(folder, mid)
        assert set(partial.values) == self.targets.keys() - {jp}
        self.fail.clear()
        expect(partial, **{jp: verify.NO_SAMPLE})
        assert len(self.records) == 39 and not self.ready(0.15)
        assert all(key != "direct" for _, key, _ in self.records)
        assert self.process.poll() is None
        return ref


@unittest.skipUnless(test_modes.CORE, "verified core required")
class Loopback(test_verification19.Fixture, unittest.TestCase):
    def test_two_proxies_plus_explicit_direct_has_exactly_two_probes(self):
        # Third policy destination for the two-line setup. Even direct is a
        # local non-forwarding test receiver, never the host's actual network.
        d = self.build(dual=True)
        self.edit(d, self.b, "third.example.org", "direct")
        plan = d.plan({self.b})
        self.assertEqual(plan["eligible"], [self.bv])
        d.publish(plan, [self.bv], True)
        self.activate(self.bv)
        self.hook("listener", lambda *_: self.live)
        targets = probes.targets(d.p)
        self.assertEqual(targets, policy.TARGETS)
        before = {mid: path.read_bytes() for mid, path in self.copies.items()}
        with ExitStack() as stack:
            lab = Receivers(stack, file_json(self.copies[self.bv]), targets)
            self.assertEqual(set(lab.sinks), {"direct", "LC", "HOME"})
            lab.address["direct"] = IPv4Address("192.0.2.150")
            ref = verify.establish(self.folder, self.bv)
            self.assertEqual(set(ref.values), {"LC", "HOME"})
            self.assertEqual(verify.compare(self.folder, self.bv, ref), {k: verify.MATCH for k in targets})
            self.assertEqual([tag for _, tag, _ in lab.records], ["LC", "HOME"] * 2)
            for host, tag in (
                ("third.example.org", "direct"),
                ("example.org", "LC"),
                ("default.test", "HOME"),
            ):
                self.assertEqual(matcher.analyze(d.p, host, 443, "tcp").tag, tag)
                self.assertEqual(lab.exchange(lab.entry, tag, host, "combination"), lab.address[tag])
            self.assertFalse(lab.ready(0.15))
        self.assertEqual({mid: path.read_bytes() for mid, path in self.copies.items()}, before)

    def test_4_receivers_success_timeout_rejection_missing_shared_changed_and_default(self):
        self.build()
        self.hook("listener", lambda *_: self.live)
        with ExitStack() as stack:
            cfg = file_json(self.copies[self.ah])
            lab = Receivers(stack, cfg, self.targets)
            lab.verify_routes(self.folder, self.ah, self.jp, self.us)
            for letter, tag in zip("abcde", ["HOME", "LC", self.jp, self.us, "LC"], strict=True):
                self.assertEqual(
                    lab.exchange(lab.entry, tag, letter + ".example.org", "combination"), lab.address[tag]
                )
            self.assertFalse(lab.ready(0.15))

    def test_4_receivers_skip_shadowed_request_before_it_can_hit_direct(self):
        self.build(shadow=True)
        self.hook("listener", lambda *_: self.live)
        with ExitStack() as stack:
            cfg = file_json(self.copies[self.ah])
            lab = Receivers(stack, cfg, self.targets)
            ref = verify.establish(self.folder, self.ah)
            replies = verify.compare(self.folder, self.ah, ref)
            self.assertEqual(
                replies, {k: verify.BLOCKED if k == self.jp else verify.MATCH for k in self.targets}
            )
            self.assertEqual(
                lab.records[4:], [("combination", k, v) for k, v in self.targets.items() if k != self.jp]
            )
            self.assertFalse(lab.ready(0.15))
