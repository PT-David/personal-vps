"""One full HTTP/3 GET over a numeric loopback path. qh3 manages TLS, QUIC and H3 framing."""

from contextlib import ExitStack
import select
import socket
import ssl
import os
from pathlib import Path
import subprocess
import time

from qh3.h3.connection import H3Connection
from qh3.h3.events import HeadersReceived, DataReceived
from qh3.quic.configuration import QuicConfiguration
from qh3.quic.connection import QuicConnection
from qh3.quic.events import ConnectionTerminated, HandshakeCompleted
from qh3.quic.packet import Buffer, pull_quic_header

from stage2 import LOCAL, address, read
from sniff23 import decode


def temporary_ca(directory):
    # Trust scoped to this single QUIC client. Nothing is installed into the OS.
    if os.name == "nt":
        binary = next(
            (
                Path(os.environ["ProgramFiles"]) / x
                for x in (
                    "Git/usr/bin/openssl.exe",
                    "Git/mingw64/bin/openssl.exe",
                    "OpenSSL-Win64/bin/openssl.exe",
                )
                if (Path(os.environ["ProgramFiles"]) / x).is_file()
            ),
            None,
        )
    else:
        binary = Path("/usr/bin/openssl")
    assert binary and binary.is_file()

    def issue(*args):
        subprocess.run(
            [str(binary), *args],
            check=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            cwd=directory,
            timeout=10,
        )

    pem = directory / "http3-root.pem"
    if not pem.exists():
        params = ["req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-sha256"]
        issue(
            *params,
            "-x509",
            "-subj",
            "/CN=Ephemeral HTTP3 lab",
            "-days",
            "1",
            "-addext",
            "basicConstraints=critical,CA:TRUE,pathlen:0",
            "-addext",
            "keyUsage=critical,keyCertSign,cRLSign",
            "-keyout",
            "http3-root.key",
            "-out",
            pem.name,
        )
        issue(*params, "-subj", "/CN=b.routes.test", "-keyout", "http3.key", "-out", "http3.csr")
        (directory / "extensions.cnf").write_text(
            "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
            "extendedKeyUsage=serverAuth\nsubjectAltName=DNS:b.routes.test\n",
            encoding="ascii",
        )
        issue(
            "x509",
            "-req",
            "-sha256",
            "-in",
            "http3.csr",
            "-CA",
            pem.name,
            "-CAkey",
            "http3-root.key",
            "-set_serial",
            "2",
            "-days",
            "1",
            "-extfile",
            "extensions.cnf",
            "-out",
            "http3.pem",
        )
    return pem


def request(lab, port, identifier):
    """Receive the client packet on a physical monitor socket; bind the reply to that monitor."""
    name = "b.routes.test"
    url = ("/" + identifier).encode("ascii")
    server_config = QuicConfiguration(is_client=False, alpn_protocols=["h3"], max_datagram_frame_size=65536)
    ca = temporary_ca(lab.folder)
    server_config.load_cert_chain(lab.folder / "http3.pem", lab.folder / "http3.key")
    config = QuicConfiguration(
        is_client=True,
        server_name=name,
        alpn_protocols=["h3"],
        max_datagram_frame_size=65536,
        verify_mode=ssl.CERT_REQUIRED,
        verify_hostname=True,
    )
    config.load_verify_locations(cafile=str(ca))
    client = QuicConnection(configuration=config)
    response = bytearray()
    peer = None
    completed = set()
    saw_request = saw_status = False
    client_h3 = server = server_h3 = delivery = stream = origin = None
    datagrams = [0, 0]
    assert not select.select(list(lab.udp.values()), [], [], 0)[0]
    with ExitStack() as stack:
        udp = stack.enter_context(socket.socket(type=socket.SOCK_DGRAM))
        udp.bind((LOCAL, 0))
        remote = (LOCAL, 8443 if port else lab.receivers["bypass"])
        prefix = b""
        endpoint = remote
        if port:
            control = stack.enter_context(socket.create_connection((LOCAL, port), timeout=4))
            control.sendall(b"\x05\x01\x00")
            assert read(control, 2) == b"\x05\x00"
            control.sendall(b"\x05\x03\x00" + address(*udp.getsockname()))
            assert read(control, 3) == b"\x05\x00\x00"
            _, host, bind = decode(lambda n: read(control, n))
            assert host == LOCAL
            endpoint = host, bind
            prefix = b"\x00\x00\x00" + address(*remote)
        client.connect(remote, now=time.monotonic())
        end = time.monotonic() + 10
        while time.monotonic() < end:
            for role, channel in enumerate((client, server)):
                if channel is None:
                    continue
                tick = channel.get_timer()
                if tick is not None and tick <= time.monotonic():
                    channel.handle_timer(now=time.monotonic())
                while (event := channel.next_event()) is not None:
                    if isinstance(event, ConnectionTerminated):
                        raise AssertionError(("H3 connection terminated", role, event.error_code))
                    if isinstance(event, HandshakeCompleted):
                        assert (
                            event.alpn_protocol == "h3"
                            and not event.early_data_accepted
                            and not event.session_resumed
                        )
                        completed.add(role)
                        if role == 0:
                            client_h3 = H3Connection(client)
                            stream = client.get_next_available_stream_id()
                            client_h3.send_headers(
                                stream,
                                [
                                    (b":method", b"GET"),
                                    (b":scheme", b"https"),
                                    (b":authority", name.encode()),
                                    (b":path", url),
                                ],
                                end_stream=True,
                            )
                        else:
                            server_h3 = H3Connection(server)
                    h3 = server_h3 if role else client_h3
                    if h3 is None:
                        continue
                    for message in h3.handle_event(event):
                        if isinstance(message, HeadersReceived):
                            assert message.stream_id == stream
                            headers = dict(message.headers)
                            if role:
                                assert not saw_request and message.stream_ended
                                assert headers == {
                                    b":method": b"GET",
                                    b":scheme": b"https",
                                    b":authority": name.encode(),
                                    b":path": url,
                                }
                                saw_request = True
                                payload = delivery.encode() + b":" + url[1:]
                                server_h3.send_headers(
                                    stream,
                                    [(b":status", b"200"), (b"content-length", str(len(payload)).encode())],
                                )
                                server_h3.send_data(stream, payload, end_stream=True)
                            else:
                                assert headers[b":status"] == b"200" and not saw_status
                                saw_status = True
                        elif isinstance(message, DataReceived):
                            assert role == 0 and message.stream_id == stream and saw_status
                            response.extend(message.data)
                            if message.stream_ended:
                                assert completed == {0, 1} and saw_request
                                assert response == delivery.encode() + b":" + identifier.encode()
                                assert min(datagrams) > 0
                                # Consume any final, already queued ACKs on this path only.
                                until = time.monotonic() + 1
                                while time.monotonic() < until:
                                    tail = select.select([udp, *lab.udp.values()], [], [], 0.18)[0]
                                    if not tail:
                                        return delivery, datagrams
                                    for extra in tail:
                                        assert extra in (udp, peer)
                                        _, src = extra.recvfrom(65535)
                                        assert src == (endpoint if extra is udp else origin)
                                raise AssertionError("ongoing traffic after response")
                for payload, addr in channel.datagrams_to_send(now=time.monotonic()):
                    if role:
                        assert addr == origin and origin[0] == LOCAL
                        peer.sendto(payload, origin)
                    else:
                        assert addr == remote
                        udp.sendto(prefix + payload, endpoint)
                    datagrams[role] += 1
            ready = select.select([udp, *lab.udp.values()], [], [], 0.007)[0]
            for sock in ready:
                packet, source = sock.recvfrom(65535)
                assert source[0] == LOCAL
                if sock is udp:
                    assert source == endpoint and packet.startswith(prefix)
                    client.receive_datagram(packet[len(prefix) :], remote, now=time.monotonic())
                else:
                    if peer is None:
                        peer, origin = sock, source
                        delivery = next(k for k, v in lab.udp.items() if sock is v)
                        header = pull_quic_header(Buffer(data=packet))
                        assert header.version == 1
                        server = QuicConnection(
                            configuration=server_config,
                            original_destination_connection_id=header.destination_cid,
                        )
                    assert peer is sock and source == origin
                    server.receive_datagram(packet, origin, now=time.monotonic())
    raise AssertionError("no complete HTTP/3 response")
