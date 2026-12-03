"""Common HTTPS timing over an explicit, unauthenticated loopback SOCKS5 listener."""
from contextlib import closing
import http.client
import io
import ipaddress
import re
import socket
import ssl
import time
from urllib.parse import urlsplit

from probes import skipped


# The bounded HTTP reader may prefetch at most one block of socket data.
READ_BLOCK = 8192


class Cancelled(Exception):
    pass


class SocksError(OSError):
    pass


class Deadline:
    def __init__(self, processes, seconds):
        self.cancelled = processes.cancelled
        self.end = time.monotonic() + seconds
        if processes.deadline is not None:
            self.end = min(self.end, processes.deadline)

    def remaining(self):
        if self.cancelled.is_set():
            raise Cancelled
        remaining = self.end - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        return remaining

    def io(self, stream, operation, *arguments):
        while True:
            stream.settimeout(min(0.25, self.remaining()))
            try:
                return operation(*arguments)
            except TimeoutError:
                continue


def receive(stream, size, deadline):
    data = bytearray()
    while len(data) < size:
        segment = deadline.io(stream, stream.recv, size - len(data))
        if not segment:
            raise SocksError("SOCKS closed before sending its reply")
        data.extend(segment)
    return data


def send(stream, data, deadline):
    pending = memoryview(data)
    while pending:
        sent = deadline.io(stream, stream.send, pending)
        if not sent:
            raise ConnectionError("Connection closed while sending")
        pending = pending[sent:]


def connect_socks(stream, host, port, deadline):
    send(stream, b"\x05\x01\x00", deadline)
    if receive(stream, 2, deadline) != b"\x05\x00":
        raise SocksError("SOCKS listener rejected unauthenticated SOCKS5")
    encoded = host.encode("idna")
    send(stream, b"\x05\x01\x00\x03" + bytes([len(encoded)]) + encoded + port.to_bytes(2, "big"), deadline)
    version, status, _, kind = receive(stream, 4, deadline)
    if version != 5 or status != 0 or kind not in (1, 3, 4):
        raise SocksError("SOCKS CONNECT was rejected")
    size = receive(stream, 1, deadline)[0] if kind == 3 else {1: 4, 4: 16}[kind]
    receive(stream, size + 2, deadline)


class ResponseSocket(io.RawIOBase):
    def __init__(self, tls, deadline):
        super().__init__()
        self.tls = tls
        self.deadline = deadline
        self.first_byte = None

    def readable(self):
        return True

    def readinto(self, buffer):
        count = self.deadline.io(self.tls, self.tls.recv_into, buffer)
        if count and self.first_byte is None:
            self.first_byte = time.monotonic()
        return count

    def makefile(self, mode):
        return io.BufferedReader(self, buffer_size=READ_BLOCK)


def transfer(socks_port, target, processes, *, context=None):
    url = urlsplit(target.url)
    if url.scheme != "https" or url.hostname is None:
        raise ValueError("HTTPS is required for NetLab targets")
    context = context or ssl.create_default_context()
    host = url.hostname
    port = url.port or 443
    authority = host if port == 443 else f"{host}:{port}"
    path = (url.path or "/") + ("?" + url.query if url.query else "")
    request = (f"GET {path} HTTP/1.1\r\nHost: {authority}\r\nAccept-Encoding: identity\r\n"
               "User-Agent: VPS-NetLab\r\nConnection: close\r\n\r\n").encode("ascii")
    started = time.monotonic()
    deadline = Deadline(processes, target.seconds)
    sample = skipped(target, "not_measured")
    received = 0
    http_status = None
    edge = None
    reader = None
    trace = bytearray()
    reason = None
    valid = False
    try:
        with socket.create_connection(("127.0.0.1", socks_port), timeout=min(2, deadline.remaining())) as proxy:
            connect_socks(proxy, host, port, deadline)
            sample["socks_handshake"] = "ok"
            with context.wrap_socket(proxy, server_hostname=host, do_handshake_on_connect=False) as tls:
                deadline.io(tls, tls.do_handshake)
                send(tls, request, deadline)
                reader = ResponseSocket(tls, deadline)
                with closing(http.client.HTTPResponse(reader)) as response:
                    response.begin()
                    http_status = response.status
                    edge_match = re.search(r"-([A-Za-z]{3})$", response.getheader("CF-RAY", ""))
                    edge = edge_match[1].upper() if edge_match else None
                    content_type = response.getheader("Content-Type", "").partition(";")[0].strip().lower()
                    valid = (http_status == 200 and response.getheader("Content-Encoding", "identity").lower() == "identity"
                             and content_type not in {"text/html", "application/xhtml+xml"})
                    while received < target.limit:
                        chunk = response.read1(min(READ_BLOCK, target.limit - received))
                        if not chunk:
                            break
                        received += len(chunk)
                        if target.key == "exit_trace":
                            trace.extend(chunk)
                    complete = response.length in (0, None)
        if received == target.limit:
            status = "budget_limit"
        elif not valid:
            status = "invalid_response"
        elif complete and (target.expected is None and bool(received) or target.expected == received):
            status = "ok"
        else:
            status = "partial" if received else "failed"
    except Cancelled:
        status = "cancelled"
    except TimeoutError:
        status = "timeout_partial" if received else "timeout"
    except SocksError:
        status = "socks_handshake_failed"
    except ssl.SSLCertVerificationError:
        status = "tls_verify_failed"
    except (OSError, http.client.HTTPException) as error:
        status = "partial" if received else "failed"
        reason = type(error).__name__

    elapsed = time.monotonic() - started
    sample.update(status=status, actual_bytes=received, http=http_status, curl_exit=None,
                  ttfb_s=(reader.first_byte - started if reader is not None and reader.first_byte is not None else None),
                  total_s=elapsed, wall_s=elapsed, edge=edge, direction="download", family=None,
                  country=None, error=reason, method="HTTPS / SOCKS5h / stdlib")
    if valid and status in {"ok", "partial", "timeout_partial", "cancelled"} and received and elapsed > 0:
        sample["mbps"] = received * 8 / elapsed / 1_000_000
    if status == "ok" and target.key == "exit_trace":
        fields = dict(line.split("=", 1) for line in trace.decode("utf-8", errors="replace").splitlines() if "=" in line)
        try:
            address = ipaddress.ip_address(fields.get("ip", ""))
        except ValueError:
            sample["status"] = "invalid_response"
            sample.pop("mbps", None)
        else:
            mapped = address.ipv4_mapped if address.version == 6 else None
            sample["family"] = f"IPv{(mapped or address).version}"
            for field, key, pattern in (("loc", "country", "[A-Z]{2}"), ("colo", "edge", "[A-Z]{3}")):
                if re.fullmatch(pattern, fields.get(field, "")):
                    sample[key] = fields[field]
    return sample
