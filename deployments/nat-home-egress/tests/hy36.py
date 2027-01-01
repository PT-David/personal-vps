"""Fixed HY2 integration test. Three real Hysteria servers, one client Xray, no system routing.

The only upstreams are terminating SOCKS test receivers on loopback. No DNS, Internet
requests, real client data, TUN surrogate, network setting, or additional Xray server.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import select
import socket
import ssl
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sniff23
from stage2 import LOCAL, address, listen, read

HY_DIGEST = {
    "nt": "6ee18e99f826670a249ad20400c536900cb6fb5369237e30768df9032ac92d80",
    "posix": "fc25edff9948708cb00a4ff01f3bccde677660aca050133bb1ad46c6860362d2",
}
HOSTS = ("a.example.org", "b.example.org", "c.example.org")
EXITS = ("JP", "US", "TW")


def halt(child):
    if child.poll() is None:
        child.terminate()
    child.wait(timeout=8)


class Fixed:
    def __init__(self, stack):
        import test_modes
        from common import NO_WINDOW

        assert __debug__ and sys.flags.isolated
        hy = Path(os.environ["P3_HYSTERIA"]).resolve(strict=True)
        assert hashlib.sha256(hy.read_bytes()).hexdigest() == HY_DIGEST[os.name]
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        # Generate before launching v2rayN. Never disable verification or persist a trust anchor.
        certificate = json.loads(subprocess.check_output(
            [test_modes.CORE, "tls", "cert", "-domain=*.example.org"],
            timeout=12, creationflags=NO_WINDOW, stderr=subprocess.DEVNULL,
        ))
        for part in ("certificate", "key"):
            text = "\n".join(certificate[part]) + "\n"
            (tmp / part).write_text(text.replace("RSA PRIVATE KEY", "PRIVATE KEY"), encoding="ascii")
        pem = (tmp / "certificate").read_text(encoding="ascii")
        pin = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()
        self.web = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.web.load_cert_chain(tmp / "certificate", tmp / "key")
        self.web.set_servername_callback(lambda s, n, ctx: setattr(s, "name_seen", n))
        self.client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.client.load_verify_locations(cadata=pem)
        self.sinks = {k: listen(stack) for k in EXITS}
        self.sinks["outside4"] = listen(stack)
        if socket.has_ipv6:
            try:
                six = stack.enter_context(socket.socket(socket.AF_INET6))
                six.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                six.bind(("::1", 0))
                six.listen(8)
                six.settimeout(4)
                self.sinks["outside6"] = six
            except OSError:
                pass
        self.cores, self.profiles, self.receipts = {}, {}, []
        self.worker = stack.enter_context(ThreadPoolExecutor(2))
        reservations = {key: listen(stack, socket.SOCK_DGRAM) for key in EXITS}
        for tag, sock in reservations.items():
            port = sock.getsockname()[1]
            profile = dict(test_modes.profile(3), Port=port, Sni="hy.example.org", CertSha=pin)
            self.profiles[tag] = profile
            sink = self.sinks[tag].getsockname()[1]
            config = dict(
                listen=f"{LOCAL}:{port}", tls=dict(cert="certificate", key="key"),
                auth=dict(type="password", password=profile["Password"]),
                outbounds=[dict(name="sink", type="socks5", socks5=dict(addr=f"{LOCAL}:{sink}"))],
            )
            path = tmp / (tag + ".json")
            path.write_text(json.dumps(config), encoding="utf8")
            sock.close()
            child = subprocess.Popen(
                [str(hy), "server", "--disable-update-check", "-c", path.name], cwd=tmp,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=NO_WINDOW,
            )
            stack.callback(halt, child)
            self.cores[tag] = child
        assert len({r["Port"] for r in self.profiles.values()}) == 3
        time.sleep(0.55)
        self.quiet()

    def quiet(self, timeout=0.08):
        assert not select.select(list(self.sinks.values()), [], [], timeout)[0], "unexpected delivery"
        assert all(p.poll() is None for p in self.cores.values()), "isolated HY2 endpoint stopped"

    def check_client(self, phase):
        """Account for only the stock app's configured loopback health check, never a test request."""
        assert all(p.poll() is None for p in self.cores.values())
        # The WPF app can ping its test URL on reload, before any measured application runs.
        # ConnectionHandler.GetRealPingTimeInfo repeats a failure after 500 ms.
        # Keep this distinct phase open past the retry, then require a quiet receiver set.
        deadline = time.monotonic() + 10
        checks = 0
        while select.select(list(self.sinks.values()), [], [], 1.65)[0]:
            assert time.monotonic() < deadline
            checks += 1
            assert checks <= 2, "more than the stock pair of URL probes"
            _, conn = self.hit("TW")
            with conn:
                version, count = read(conn, 2)
                assert version == 5 and 0 in read(conn, count)
                conn.sendall(b"\x05\x00")
                assert read(conn, 3) == b"\x05\x01\x00"
                _, host, port = sniff23.decode(lambda n: read(conn, n))
                assert (host, port) == (LOCAL, 443), (
                    "unidentified traffic before the test", host == LOCAL, port == 443, host in HOSTS
                )
                conn.sendall(b"\x05\x05\x00" + address(LOCAL, 443))
            self.receipts.append(dict(case=phase, client="WPF", observed="TW-health-check-refused"))
            print("fixed36 separate stock URL probe rejected on loopback", phase, flush=True)

    def project(self, loc):
        import nodes
        import sources
        import egress
        import policy
        import test_modes
        import switch32

        app = sources.app_settings(Path(loc["data"]))
        p = policy.project()
        p.update(location=loc, domainStrategy="AsIs", default="LC")
        egress.rename(p, "LC", "TW")
        egress.rename(p, "HOME", "JP")
        self.tags = {"TW": "LC", "JP": "HOME", "US": egress.add(p, "US")}
        p["rules"] = [
            dict(enabled=True, network="udp", port="443", outboundTag="block"),
            dict(enabled=True, domain=["full:" + HOSTS[0]], outboundTag=self.tags["JP"]),
            dict(enabled=True, domain=["full:" + HOSTS[1]], outboundTag=self.tags["US"]),
            dict(enabled=True, domain=["full:entry.example.org"], inboundTag=["socks2"],
                 outboundTag=self.tags["US"]),
        ]
        self.ids = []
        for n, (name, index) in enumerate(zip(switch32.LABELS, (1, 3, 5), strict=True)):
            selection = {}
            for key, label in self.tags.items():
                row = self.profiles[key] if n == 1 else test_modes.profile(index)
                entry = nodes.candidate(nodes.from_profile(row, app), label, key + " " + name)
                selection[label] = nodes.put(p, entry, confirmed=True)
            self.ids.append(policy.put_mode(p, name, selection))
        return p

    def assert_ordinary(self, cfg):
        assert [k["tag"] for k in cfg["inbounds"]] == ["socks", "socks2"]
        assert all(k["protocol"] == "mixed" and k["listen"] == LOCAL for k in cfg["inbounds"])
        assert all(k["sniffing"]["routeOnly"] for k in cfg["inbounds"])
        assert cfg["outbounds"][0]["tag"] == self.tags["TW"]
        assert cfg["routing"]["domainStrategy"] == "AsIs"
        assert all(rule["outboundTag"] in {*self.tags.values(), "block", "direct"}
                   for rule in cfg["routing"]["rules"])
        proxies = [ob for ob in cfg["outbounds"] if ob["tag"] in self.tags.values()]
        assert len(proxies) == 3
        for ob in proxies:
            assert ob["protocol"] == "hysteria" and ob["settings"]["address"] == LOCAL
            tag = next(k for k, t in self.tags.items() if t == ob["tag"])
            assert ob["settings"]["port"] == self.profiles[tag]["Port"]
        self.ports = [k["port"] for k in cfg["inbounds"]]

    def hit(self, expected, timeout=6):
        ready = select.select(list(self.sinks.values()), [], [], timeout)[0]
        actual = [tag for tag, sink in self.sinks.items() if sink in ready]
        assert actual == [expected], ("unexpected destination", actual, expected)
        conn, peer = ready[0].accept()
        conn.settimeout(6)
        assert peer[0] in (LOCAL, "::1")
        return actual[0], conn

    def sink(self, expected, endpoint=None, *, refuse=False):
        tag, conn = self.hit(expected)
        try:
            if endpoint:
                version, count = read(conn, 2)
                assert version == 5 and 0 in read(conn, count)
                conn.sendall(b"\x05\x00")
                assert read(conn, 3) == b"\x05\x01\x00"
                _, host, port = sniff23.decode(lambda n: read(conn, n))
                assert (host, port) == endpoint, "unexpected SOCKS destination or routeOnly rewrite"
                status = b"\x05\x05\x00" if refuse else b"\x05\x00\x00"
                conn.sendall(status + address(*self.sinks[expected].getsockname()))
            return tag, conn
        except BaseException:
            conn.close()
            raise

    def receive(self, expected, endpoint, request, sni, result):
        label, peer = self.sink(expected, endpoint)
        with ExitStack() as resources:
            resources.enter_context(peer)
            if sni:
                peer = resources.enter_context(self.web.wrap_socket(peer, server_side=True))
                assert peer.name_seen == sni
            assert read(peer, len(request)) == request
            peer.sendall(result)
            return label

    def target(self, host):
        return self.sinks["outside6" if host == "::1" else "outside4"].getsockname()[1]

    def origin(self, sock, index, host):
        port = self.target(host)
        if index is None:  # B is a raw numeric socket. It cannot inherit any proxy/PAC settings.
            assert host in (LOCAL, "::1")
            sock.connect((host, port))
            return
        sock.connect((LOCAL, self.ports[index]))
        sock.sendall(b"\x05\x01\x00")
        assert read(sock, 2) == b"\x05\x00"
        sock.sendall(b"\x05\x01\x00" + address(host, port))
        assert read(sock, 3) == b"\x05\x00\x00"
        sniff23.decode(lambda n: read(sock, n))

    def request(self, case, expected, host, *, site=None, tls=False, index=0):
        nonce = secrets.token_hex(8)
        sni = site if tls else None
        request = (f"GET /{nonce} HTTP/1.1\r\nHost: {site}\r\nConnection: close\r\n\r\n".encode()
                   if site else (nonce + "\n").encode())
        reply = f"{expected}-{nonce}".encode()
        result = (b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(reply)).encode()
                  + b"\r\n\r\n" + reply if site else reply)
        endpoint = (host, self.target(host)) if index is not None else None
        start = time.monotonic()
        with ExitStack() as stack:
            client = stack.enter_context(socket.socket(socket.AF_INET6 if index is None and host == "::1"
                                                       else socket.AF_INET))
            client.settimeout(9)
            self.origin(client, index, host)
            receive = self.worker.submit(self.receive, expected, endpoint, request, sni, result)
            try:
                if sni:
                    client = stack.enter_context(self.client.wrap_socket(client, server_hostname=sni))
                client.sendall(request)
                assert read(client, len(result)) == result
            finally:
                got = receive.result(timeout=9)
        self.quiet()
        self.receipts.append(dict(case=case, client="B" if index is None else "A", id=nonce,
                                  observed=got, destination=host, name=site, entry=index,
                                  elapsedMs=round(1000 * (time.monotonic() - start))))
        print("fixed36", case, expected, "matched", flush=True)

    def windows_proxy(self, phase):
        """Client C follows the current user's static HTTP proxy. Never load PAC or contact a proxy."""
        import urllib.request
        import network_state

        assert os.name == "nt"
        network = network_state.read()
        proxies = urllib.request.getproxies_registry()
        if not network or network["pac"] or network["proxy"] or proxies:
            self.receipts.append(dict(case=phase, client="C", observed="not-run-proxy-uncertain"))
            return
        seq = secrets.token_hex(8)
        port = self.target(LOCAL)
        uri = f"http://{LOCAL}:{port}/{seq}"
        # Explicitly use WinINET's static setting, without inheriting the CI environment.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies))

        def reply():
            label, peer = self.sink("outside4")
            with peer:
                headers = b""
                while not headers.endswith(b"\r\n\r\n"):
                    headers += read(peer, 1)
                    assert len(headers) < 4096
                assert headers.startswith(f"GET /{seq} HTTP/".encode())
                peer.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 16\r\nConnection: close\r\n\r\n" + seq.encode())
            return label

        task = self.worker.submit(reply)
        with opener.open(uri, timeout=8) as answer:
            assert answer.read(17) == seq.encode()
        got = task.result(timeout=8)
        self.quiet()
        self.receipts.append(dict(case=phase, id=seq, observed=got, client="C", proxy="manual-off-no-pac"))

    def udp(self, host, deny):
        # A separate positive control for each AF. Observe both the three HY2 exits and local bypass.
        family = socket.AF_INET6 if host == "::1" else socket.AF_INET
        with ExitStack() as stack:
            direct = stack.enter_context(socket.socket(family, socket.SOCK_DGRAM))
            if family == socket.AF_INET6:
                direct.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            direct.bind((host, 443 if deny else 0))
            dest = direct.getsockname()[1]
            nonce = secrets.token_hex(8)
            packet = b"\x00\x00\x00" + address(host, dest) + nonce.encode()
            channel = stack.enter_context(socket.socket())
            channel.settimeout(5)
            channel.connect((LOCAL, self.ports[0]))
            channel.sendall(b"\x05\x01\x00")
            assert read(channel, 2) == b"\x05\x00"
            client = listen(stack, socket.SOCK_DGRAM)
            channel.sendall(b"\x05\x03\x00" + address(*client.getsockname()))
            assert read(channel, 3) == b"\x05\x00\x00"
            _, peer, port = sniff23.decode(lambda n: read(channel, n))
            assert peer == LOCAL
            client.sendto(packet, (peer, port))
            if not deny:
                tag, conn = self.hit("TW")
                stack.enter_context(conn)
                version, count = read(conn, 2)
                assert version == 5 and 0 in read(conn, count)
                conn.sendall(b"\x05\x00")
                assert read(conn, 3) == b"\x05\x03\x00"
                sniff23.decode(lambda n: read(conn, n))
                inbound = listen(stack, socket.SOCK_DGRAM)
                conn.sendall(b"\x05\x00\x00" + address(*inbound.getsockname()))
                data, sender = inbound.recvfrom(4096)
                assert data == packet and sender[0] == LOCAL
            self.quiet(1.2 if deny else 0.08)
            assert not select.select([direct], [], [], 0)[0]
            case = ("udp443" if deny else "udp-allowed") + ("-v6" if host == "::1" else "-v4")
            self.receipts.append(dict(case=case, id=nonce, destination=host, client="A",
                                      observed="none-1200ms" if deny else tag))
            print("fixed36", case, "observed", self.receipts[-1]["observed"], flush=True)

    @contextmanager
    def old_stream(self):
        """Identify one successful connection by its open sockets, not by a repeated marker."""
        with ExitStack() as stack:
            client = stack.enter_context(socket.socket())
            client.settimeout(5)
            self.origin(client, 0, HOSTS[0])
            seq = secrets.token_hex(8)
            client.sendall(seq.encode() + b"\n")
            label, peer = self.sink("JP", (HOSTS[0], self.target(HOSTS[0])))
            stack.enter_context(peer)
            assert read(peer, len(seq) + 1) == seq.encode() + b"\n"
            peer.sendall(b"seen")
            assert read(client, 4) == b"seen"
            self.receipts.append(dict(case="open-old", id=seq, observed=label, client="A"))

            def check(closed=False):
                if closed:
                    assert select.select([client], [], [], 8)[0]
                    try:
                        assert not client.recv(256)
                    except ConnectionResetError:
                        pass
                else:
                    client.sendall(b"same\n")
                    assert read(peer, 5) == b"same\n"
                    peer.sendall(b"same\n")
                    assert read(client, 5) == b"same\n"
                self.receipts.append(dict(case="old-closed" if closed else "kept-old", old=seq,
                                          observed="closed" if closed else label, client="A"))
                self.quiet()

            yield check

    @contextmanager
    def old_after_exit(self, cfg):
        import test_modes
        with ExitStack() as stack:
            with test_modes.process(cfg):
                check = stack.enter_context(self.old_stream())
                yield
                check()
            check(True)

    def refused(self):
        """Count retries to the same failed upstream separately. No client retry or alternate path."""
        seq = secrets.token_hex(8)
        port = self.target(LOCAL)
        attempts = 0
        with socket.socket() as client:
            client.settimeout(6)
            self.origin(client, 0, LOCAL)
            client.sendall(f"GET /{seq} HTTP/1.1\r\nHost: {HOSTS[0]}\r\nConnection: close\r\n\r\n".encode())
            deadline = time.monotonic() + 8
            while True:
                ready = select.select([client, *self.sinks.values()], [], [], max(0, deadline - time.monotonic()))[0]
                assert ready, "no failure confirmation"
                if client in ready:
                    try:
                        assert not client.recv(1)
                    except ConnectionResetError:
                        pass
                    break
                _, rejected = self.sink("JP", (LOCAL, port), refuse=True)
                rejected.close()
                attempts += 1
                assert time.monotonic() < deadline
        assert attempts > 0
        self.quiet(1.2)
        self.receipts.append(dict(case="refused-no-fallback", id=seq, client="A", observed="JP-refused",
                                  requests=1, upstreamAttempts=attempts, otherReceivers=0, windowMs=1200))
        print("fixed36 refused JP attempts", attempts, "without fallback", flush=True)

    def web_matrix(self):
        for host, label in zip(HOSTS, EXITS, strict=True):
            self.request("domain-" + label, label, host)
        for host in (LOCAL, "::1") if "outside6" in self.sinks else (LOCAL,):
            family = "v6" if host == "::1" else "v4"
            for site, label in zip(HOSTS, EXITS, strict=True):
                self.request(f"{family}-tls-{label}", label, host, site=site, tls=True)
            self.request(f"{family}-http", "US", host, site=HOSTS[1])
            self.request(f"{family}-no-name", "TW", host)
            self.request(f"{family}-bypass", "outside" + family[-1], host, site=HOSTS[0], tls=True, index=None)
            self.udp(host, False)
            self.udp(host, True)
        self.refused()
        for index, label in enumerate(("TW", "US")):
            self.request(f"restricted-{index}", label, LOCAL, site="entry.example.org", tls=True, index=index)


def local():
    """Supplementary transport only on Linux. Exercise the unedited ordinary generated file."""
    assert os.name == "posix" and sys.flags.isolated
    sys.path.insert(0, str(HERE.parent / "client"))
    import compose
    import test_modes
    from test_inbound23 import switch

    with ExitStack() as stack:
        lab = Fixed(stack)
        fixture = test_modes.Cases()
        fixture.setUp()
        stack.callback(fixture.doCleanups)
        switch(fixture, route=True)
        p = lab.project(fixture.p["location"])
        cfg = compose.generate(p, mid=lab.ids[1])[lab.ids[1]]
        lab.assert_ordinary(cfg)
        with lab.old_after_exit(cfg):
            lab.web_matrix()
        if len(sys.argv) == 2:
            Path(sys.argv[1]).write_text(json.dumps(lab.receipts, indent=2) + "\n", encoding="ascii")


if __name__ == "__main__":
    local()
