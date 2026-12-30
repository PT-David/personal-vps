"""Controlled loopback protocol endpoints. No adapter, public DNS, remote target or imported credentials."""

from contextlib import ExitStack, contextmanager
import hashlib
import json
from pathlib import Path
import socket
import ssl
import subprocess
import tempfile
import threading
import select

from stage2 import LOCAL, address, read
from sniff23 import decode
import nodes
from common import packed
from test_modes import CORE, process, profile

HOST = "edge.routes.test"


def core_output(*args):
    return subprocess.run(
        [CORE, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12, check=True
    ).stdout.decode("utf8")


def listener(stack, kind=socket.SOCK_STREAM):
    s = stack.enter_context(socket.socket(type=kind))
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    s.bind((LOCAL, 0))
    if kind == socket.SOCK_STREAM:
        s.listen(20)
    s.settimeout(0.2)
    return s


def thread(stack, fn, *args):
    stop = threading.Event()
    job = threading.Thread(target=fn, args=(stop, *args), daemon=True)
    job.start()

    def close():
        stop.set()
        job.join(2)
        assert not job.is_alive(), "loopback fixture failed to stop"

    stack.callback(close)


@contextmanager
def connect(proxy, host, port):
    """Numeric socket only. Proxy=None is the application with proxy APIs entirely absent."""
    assert host in (LOCAL, "::1") and 0 < port < 65536
    with socket.socket(socket.AF_INET if proxy or host == LOCAL else socket.AF_INET6) as s:
        s.settimeout(7)
        s.connect((LOCAL, proxy) if proxy else (host, port))
        if proxy:
            s.sendall(b"\x05\x01\x00")
            assert read(s, 2) == b"\x05\x00"
            s.sendall(b"\x05\x01\x00" + address(host, port))
            assert read(s, 3) == b"\x05\x00\x00"
            decode(lambda n: read(s, n))
        yield s


def redirect(tag, port):
    return dict(
        tag=tag,
        protocol="freedom",
        settings=dict(
            redirect=f"{LOCAL}:{port}",
            finalRules=[dict(action="allow", ip=[LOCAL], port=str(port)), dict(action="block")],
        ),
    )


class Relay:
    """An ephemeral UDP fan-in for one lab HY2 server. The only allowed peer is loopback."""

    def __init__(self, stack, port):
        self.ports = [listener(stack, socket.SOCK_DGRAM) for _ in range(8)]
        self.back = listener(stack, socket.SOCK_DGRAM)
        self.destination = (LOCAL, port)
        self.samples = []
        self.lock = threading.Lock()
        self.names = [str(s.getsockname()[1]) for s in self.ports]
        thread(stack, self.forward)

    def forward(self, stop):
        last = None
        while not stop.is_set():
            ready = select.select([*self.ports, self.back], [], [], 0.15)[0]
            for sock in ready:
                payload, origin = sock.recvfrom(65535)
                assert origin[0] == LOCAL
                if sock is self.back:
                    assert origin == self.destination and last
                    last[0].sendto(payload, last[1])
                else:
                    last = sock, origin
                    sample = (self.ports.index(sock), origin[1])
                    with self.lock:
                        if not self.samples or sample != self.samples[-1]:
                            self.samples.append(sample)
                    self.back.sendto(payload, self.destination)

    def counts(self):
        with self.lock:
            return len({a for a, _ in self.samples}), len({b for _, b in self.samples})

    def begin(self):
        # Discard the previous client run, including any final packets in flight.
        with self.lock:
            assert self.samples
            self.samples[:] = self.samples[-1:]


class Lab:
    def __init__(self, stack):
        self.folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.certificate = json.loads(core_output("tls", "cert", "-domain=*.routes.test"))
        chain = "\n".join(self.certificate["certificate"]) + "\n"
        self.pin = hashlib.sha256(ssl.PEM_cert_to_DER_cert(chain)).hexdigest()
        self.client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.client.load_verify_locations(cadata=chain)
        self.server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        for item in ("certificate", "key"):
            # This pinned Xray emits PKCS#8 with an RSA label even for generated P-256 keys.
            pem = "\n".join(self.certificate[item]) + "\n"
            (self.folder / item).write_text(pem.replace("RSA PRIVATE KEY", "PRIVATE KEY"), encoding="ascii")
        self.server.load_cert_chain(self.folder / "certificate", self.folder / "key")
        self.server.set_alpn_protocols(["h2", "http/1.1"])
        self.server.set_servername_callback(self.sni)
        self.records = []
        self.profiles = {}
        self.relays = {}
        self.failures = []
        self.udp = {}
        self.starts = []
        self.probes = {}
        self.probe_events = []
        self.receivers = {
            k: self.add_receiver(stack, k) for k in ("A", "B", "C", "D", "direct", "bypass", "cover")
        }
        self.destination = self.receivers["bypass"]
        self.v6_port = None
        if socket.has_ipv6:
            try:
                v6 = stack.enter_context(socket.socket(socket.AF_INET6))
                v6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                v6.bind(("::1", 0))
                v6.listen(8)
                v6.settimeout(0.2)
            except OSError:
                pass
            else:
                self.v6_port = v6.getsockname()[1]
                thread(stack, self.serve, v6, "bypass-v6")

    @staticmethod
    def sni(sock, name, ctx):
        sock.test_name = name

    def add_receiver(self, stack, tag):
        for _ in range(48):
            with ExitStack() as pair:
                sock = listener(pair)
                if tag != "cover":
                    udp = pair.enter_context(socket.socket(type=socket.SOCK_DGRAM))
                    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                        udp.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                    try:
                        udp.bind(sock.getsockname())
                    except OSError:
                        continue
                    self.udp[tag] = udp
                thread(pair, self.serve, sock, tag)
                stack.enter_context(pair.pop_all())
                return sock.getsockname()[1]
        raise AssertionError("no shared TCP/UDP receiver port")

    def serve(self, stop, sock, tag):
        while not stop.is_set():
            try:
                conn, peer = sock.accept()
            except socket.timeout:
                continue
            assert peer[0] == ("::1" if tag == "bypass-v6" else LOCAL)
            if tag != "cover":
                self.starts.append(tag)
            threading.Thread(target=self.request, args=(conn, tag), daemon=True).start()

    def request(self, conn, tag):
        try:
            with ExitStack() as stack:
                stack.enter_context(conn)
                conn.settimeout(30)
                tls = conn.recv(1, socket.MSG_PEEK) == b"\x16"
                if tls:
                    conn = stack.enter_context(self.server.wrap_socket(conn, server_side=True))
                if tag == "cover":
                    return
                while True:
                    data = b""
                    while not data.endswith(b"\n") or (
                        data.startswith(b"GET ") and not data.endswith(b"\r\n\r\n")
                    ):
                        chunk = conn.recv(4096)
                        if not chunk:
                            return
                        data += chunk
                        assert len(data) < 8192
                    if data.startswith(b"GET "):
                        marker = data.split()[1][1:].decode("ascii")
                        name = data.split(b"Host: ", 1)[1].split(b"\r\n")[0].decode("ascii")
                        assert name.endswith(".routes.test") and (not tls or name == conn.test_name)
                        reply = (
                            b"HTTP/1.1 200 OK\r\nContent-Length: "
                            + str(len(tag) + 1 + len(marker)).encode()
                            + b"\r\n\r\n"
                        )
                        reply += tag.encode() + b":" + marker.encode()
                    else:
                        marker = data.decode("ascii").strip()
                        reply = tag.encode() + b":" + data
                    assert marker.startswith("lab-")
                    self.records.append((marker, tag, getattr(conn, "test_name", None)))
                    conn.sendall(reply)
        except (OSError, ssl.SSLError):
            # Speculative forwards and negative controls close without an application ID.
            return
        except Exception as exc:
            self.failures.append(type(exc).__name__)

    def reserve_probe(self, stack):
        # 7.25.6 calls TestServerAvailability shortly after an ordinary profile loads.
        # Isolate precisely that numeric loopback IP:port from the receipt monitors.
        for name in ("local", "proxied"):
            sock = listener(stack)
            self.probes[name] = sock.getsockname()[1]
            thread(stack, self.unavailable, sock, name)
        return self.probes["local"]

    def unavailable(self, stop, sock, name):
        while not stop.is_set():
            try:
                conn, addr = sock.accept()
            except socket.timeout:
                continue
            with conn:
                conn.settimeout(1)
                try:
                    first = conn.recv(1)
                except OSError:
                    first = b""
                if addr[0] != LOCAL or first not in (b"", b"\x16"):
                    self.failures.append("unexpected status probe")
                self.probe_events.append((name, bool(first)))
                # Deliberately provide no HTTP success, so WPF cannot schedule a public IP lookup.

    def endpoints(self, stack, tags, kind):
        """Run one Xray server with separate sockets, auth, inbound tags and receiver per exit."""
        inbounds = []
        clients = {}
        self.relays = {}
        with ExitStack() as held:
            for label in tags:
                vless = kind == "VLESS"
                port = listener(held, socket.SOCK_STREAM if vless else socket.SOCK_DGRAM).getsockname()[1]
                user = dict(profile(1 if vless else 3), Port=port, Sni=HOST)
                incoming = dict(tag=label, listen=LOCAL, port=port)
                if vless:
                    pair = dict(x.split(": ", 1) for x in core_output("x25519").splitlines() if ": " in x)
                    user["PublicKey"] = pair["Password (PublicKey)"]
                    reality = dict(
                        target=f"{LOCAL}:{self.receivers['cover']}",
                        xver=0,
                        serverNames=[HOST],
                        privateKey=pair["PrivateKey"],
                        shortIds=[user["ShortId"]],
                    )
                    incoming.update(
                        protocol="vless",
                        settings=dict(
                            clients=[dict(id=user["Password"], flow="xtls-rprx-vision")], decryption="none"
                        ),
                        streamSettings=dict(network="raw", security="reality", realitySettings=reality),
                    )
                else:
                    user["CertSha"] = self.pin
                    incoming.update(
                        protocol="hysteria",
                        settings=dict(version=2, users=[dict(auth=user["Password"])]),
                        streamSettings=dict(
                            network="hysteria",
                            security="tls",
                            tlsSettings=dict(certificates=[self.certificate]),
                            hysteriaSettings=dict(version=2),
                        ),
                    )
                    if kind == "HY2-hop":
                        relay = self.relays[label] = Relay(stack, port)
                        user.update(
                            Port=int(relay.names[0]),
                            Finalmask=packed(
                                dict(
                                    quicParams=dict(congestion="bbr"),
                                    udp=[
                                        dict(
                                            type="udphop",
                                            settings=dict(
                                                mode="intervalLocal,intervalRemote",
                                                interval=5,
                                                remotePorts=",".join(relay.names),
                                            ),
                                        )
                                    ],
                                )
                            ),
                        )
                inbounds.append(incoming)
                outbound = nodes.from_profile(
                    user,
                    dict(CoreBasicItem=dict(DefFingerprint="chrome"), HysteriaItem=dict(UpMbps=0, DownMbps=0)),
                )
                assert nodes.inspect(outbound)[0] == kind and outbound["settings"]["address"] == LOCAL
                clients[label] = outbound
                self.profiles[kind, label] = user
        routes = [dict(type="field", inboundTag=[k], outboundTag="sink-" + k) for k in tags]
        observed = [redirect("sink-" + k, self.receivers[k]) for k in tags]
        if self.probes:
            routes.insert(
                0,
                dict(
                    type="field",
                    ip=[LOCAL],
                    port=str(self.probes["local"]),
                    network="tcp",
                    outboundTag="availability",
                ),
            )
            observed.append(redirect("availability", self.probes["proxied"]))
        server = dict(
            log=dict(loglevel="none"),
            inbounds=inbounds,
            outbounds=[dict(protocol="blackhole", tag="unexpected"), *observed],
            routing=dict(domainStrategy="AsIs", rules=routes),
        )
        # There is no arbitrary upstream. All operations end at the local monitors.
        assert all(i["listen"] == LOCAL and i["protocol"] in ("vless", "hysteria") for i in inbounds)
        self.server_process = stack.enter_context(process(server))
        return clients
