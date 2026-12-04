"""Common HTTPS timing over an explicit loopback SOCKS5 or HTTP CONNECT listener."""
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
CONNECT_HEADER_LIMIT = 16 * 1024
CONNECT_HEAD_END = b"\r\n\r\n"
CONNECT_STATUS = re.compile(rb"HTTP/1\.[01] ([1-5][0-9]{2}) [\t -~\x80-\xff]*")
CONNECT_FIELD = re.compile(rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+:[\t -~\x80-\xff]*")
LOCAL_TCP_STAGE = {"local_tcp": "本地 TCP 连接"}
HTTPS_STAGES = {
    "tls": "TLS 握手", "request": "发送 HTTPS 请求", "first_byte": "等待首字节",
    "headers": "读取 HTTP 响应头", "payload": "接收响应载荷", "finish": "检查响应完整性",
}
STAGE_LABELS = {**LOCAL_TCP_STAGE, "socks_handshake": "SOCKS5 握手", "socks_connect": "SOCKS5 CONNECT", **HTTPS_STAGES}
HTTP_CONNECT_STAGES = {**LOCAL_TCP_STAGE, "http_connect": "HTTP CONNECT", **HTTPS_STAGES}
ALL_STAGE_LABELS = {**STAGE_LABELS, **HTTP_CONNECT_STAGES}
METHOD_LABELS = {"socks5": "HTTPS / SOCKS5h / stdlib", "http_connect": "HTTPS / HTTP CONNECT / stdlib"}


def stage_label(key):
    return ALL_STAGE_LABELS.get(key, "阶段未记录")


class Stages:
    def __init__(self, started, ingress):
        labels = HTTP_CONNECT_STAGES if ingress == "http_connect" else STAGE_LABELS
        self.rows = {key: {"key": key, "label": label, "status": "not_measured", "elapsed_ms": None}
                     for key, label in labels.items()}
        self.key = "local_tcp"
        self.started = started

    def finish(self, status="ok", *, code=None, error=None, now=None):
        elapsed = (time.perf_counter() if now is None else now) - self.started
        self.rows[self.key].update(status=status, elapsed_ms=round(max(0, elapsed) * 1000, 3))
        if code is not None:
            self.rows[self.key]["code"] = code
        if error:
            self.rows[self.key]["error"] = error

    def advance(self, key, status="ok", *, code=None, error=None, now=None):
        moment = time.perf_counter() if now is None else now
        self.finish(status, code=code, error=error, now=moment)
        self.key, self.started = key, moment


def error_code(error):
    for field in ("verify_code", "winerror", "errno"):
        if type(number := getattr(error, field, None)) is int:
            return number
    return None


class Cancelled(Exception):
    pass


class ProxyError(OSError):
    def __init__(self, reason, code=None):
        super().__init__(reason)
        self.reason = reason
        self.reply_code = code


class SocksError(ProxyError):
    status = "socks_handshake_failed"


class HttpConnectError(ProxyError):
    status = "http_connect_failed"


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
            raise SocksError("socks_reply_eof")
        data.extend(segment)
    return data


def send(stream, data, deadline):
    pending = memoryview(data)
    while pending:
        sent = deadline.io(stream, stream.send, pending)
        if not sent:
            raise ConnectionError("Connection closed while sending")
        pending = pending[sent:]


def connect_socks(stream, host, port, deadline, stages):
    send(stream, b"\x05\x01\x00", deadline)
    version, method = receive(stream, 2, deadline)
    if version != 5 or method != 0:
        raise SocksError("socks_method_rejected" if version == 5 else "socks_invalid_version",
                         method if version == 5 else version)
    stages.advance("socks_connect", code=method)
    encoded = host.encode("idna")
    send(stream, b"\x05\x01\x00\x03" + bytes([len(encoded)]) + encoded + port.to_bytes(2, "big"), deadline)
    version, status, _, kind = receive(stream, 4, deadline)
    if version != 5 or kind not in (1, 3, 4):
        raise SocksError("socks_invalid_connect_reply", status)
    if status:
        raise SocksError("socks_connect_rejected", status)
    stages.rows["socks_connect"]["code"] = status
    size = receive(stream, 1, deadline)[0] if kind == 3 else {1: 4, 4: 16}[kind]
    receive(stream, size + 2, deadline)
    stages.advance("tls", code=status)


def read_connect_head(stream, deadline, limit):
    head = bytearray()
    while len(head) < limit:
        # Peek before consuming so bytes past the header stay in the socket for TLS.
        preview = deadline.io(stream, stream.recv, min(READ_BLOCK, limit - len(head)), socket.MSG_PEEK)
        if not preview:
            raise HttpConnectError("http_connect_reply_eof")
        tail = head[-(len(CONNECT_HEAD_END) - 1):]
        end = (tail + preview).find(CONNECT_HEAD_END)
        count = len(preview) if end == -1 else end + len(CONNECT_HEAD_END) - len(tail)
        chunk = deadline.io(stream, stream.recv, count)
        if not chunk:
            raise HttpConnectError("http_connect_reply_eof")
        head.extend(chunk)
        if head.endswith(CONNECT_HEAD_END):
            return head
    raise HttpConnectError("http_connect_headers_too_large")


def connect_http(stream, authority, deadline, stages):
    send(stream, f"CONNECT {authority} HTTP/1.1\r\nHost: {authority}\r\n\r\n".encode("ascii"), deadline)
    remaining = CONNECT_HEADER_LIMIT
    while remaining:
        head = read_connect_head(stream, deadline, remaining)
        remaining -= len(head)
        status_line, *fields = head[:-len(CONNECT_HEAD_END)].split(b"\r\n")
        match = CONNECT_STATUS.fullmatch(status_line)
        if not match or any(CONNECT_FIELD.fullmatch(line) is None for line in fields):
            raise HttpConnectError("http_connect_invalid_response")
        status = int(match[1])
        if 200 <= status < 300:
            # RFC 9110 9.3.6 switches to the tunnel here, regardless of framing fields.
            stages.advance("tls", code=status)
            return
        if status >= 300 or status == 101:
            reason = "http_connect_authentication_required" if status == 407 else "http_connect_rejected"
            raise HttpConnectError(reason, status)
    raise HttpConnectError("http_connect_headers_too_large")


class ResponseSocket(io.RawIOBase):
    def __init__(self, tls, deadline, stages):
        super().__init__()
        self.tls = tls
        self.deadline = deadline
        self.stages = stages
        self.first_byte = None

    def readable(self):
        return True

    def readinto(self, buffer):
        count = self.deadline.io(self.tls, self.tls.recv_into, buffer)
        if count and self.first_byte is None:
            self.first_byte = time.perf_counter()
            self.stages.advance("headers", now=self.first_byte)
        return count

    def makefile(self, mode):
        return io.BufferedReader(self, buffer_size=READ_BLOCK)


def transfer(socks_port, target, processes, *, context=None, ingress="socks5"):
    if ingress not in METHOD_LABELS:
        raise ValueError("unsupported HTTPS proxy ingress")
    url = urlsplit(target.url)
    if url.scheme != "https" or url.hostname is None:
        raise ValueError("HTTPS is required for NetLab targets")
    context = context or ssl.create_default_context()
    host = url.hostname.encode("idna").decode("ascii")
    port = url.port or 443
    authority_host = f"[{host}]" if ":" in host else host
    authority = authority_host if port == 443 else f"{authority_host}:{port}"
    path = (url.path or "/") + ("?" + url.query if url.query else "")
    request = (f"GET {path} HTTP/1.1\r\nHost: {authority}\r\nAccept-Encoding: identity\r\n"
               "User-Agent: VPS-NetLab\r\nConnection: close\r\n\r\n").encode("ascii")
    # Python 3.10 on Windows can return the same monotonic tick for a short response.
    # Keep the shared absolute cutoff on monotonic(), and use the performance clock for deltas.
    started = time.perf_counter()
    deadline = Deadline(processes, target.seconds)
    stages = Stages(started, ingress)
    sample = skipped(target, "not_measured")
    received = 0
    http_status = None
    edge = None
    reader = None
    trace = bytearray()
    reason = None
    failure_stage = None
    valid = False
    try:
        with socket.create_connection(("127.0.0.1", socks_port), timeout=min(2, deadline.remaining())) as proxy:
            if ingress == "http_connect":
                stages.advance("http_connect")
                connect_http(proxy, f"{authority_host}:{port}", deadline, stages)
            else:
                stages.advance("socks_handshake")
                connect_socks(proxy, host, port, deadline, stages)
                sample["socks_handshake"] = "ok"
            with context.wrap_socket(proxy, server_hostname=host, do_handshake_on_connect=False) as tls:
                deadline.io(tls, tls.do_handshake)
                stages.advance("request")
                send(tls, request, deadline)
                stages.advance("first_byte")
                reader = ResponseSocket(tls, deadline, stages)
                with closing(http.client.HTTPResponse(reader)) as response:
                    response.begin()
                    http_status = response.status
                    edge_match = re.search(r"-([A-Za-z]{3})$", response.getheader("CF-RAY", ""))
                    edge = edge_match[1].upper() if edge_match else None
                    content_type = response.getheader("Content-Type", "").partition(";")[0].strip().lower()
                    valid = (http_status == 200 and response.getheader("Content-Encoding", "identity").lower() == "identity"
                             and content_type not in {"text/html", "application/xhtml+xml"})
                    stages.advance("payload", "ok" if valid else "invalid_response", code=http_status,
                                   error=None if valid else "http_response_unexpected")
                    while received < target.limit:
                        chunk = response.read1(min(READ_BLOCK, target.limit - received))
                        if not chunk:
                            break
                        received += len(chunk)
                        if target.key == "exit_trace":
                            trace.extend(chunk)
                    complete = response.length in (0, None)
        if received == target.limit:
            status, reason = "budget_limit", "response_limit_reached"
        elif not valid:
            status, reason, failure_stage = "invalid_response", "http_response_unexpected", "headers"
        elif complete and (target.expected is None and bool(received) or target.expected == received):
            status = "ok"
        else:
            status, reason = ("partial" if received else "failed"), "response_incomplete"
        stages.advance("finish", status if status in {"partial", "failed", "budget_limit"} else "ok",
                       error=reason if status in {"partial", "failed", "budget_limit"} else None)
        stages.finish("ok" if status == "ok" else status, error=reason)
        if status in {"partial", "failed", "budget_limit"}:
            failure_stage = "payload"
    except Cancelled:
        status, reason = "cancelled", "user_cancelled"
        failure_stage = stages.key
        stages.finish("cancelled", error=reason)
    except TimeoutError:
        status, reason = ("timeout_partial" if received else "timeout"), "deadline"
        failure_stage = stages.key
        stages.finish("timeout", error=reason)
    except ProxyError as error:
        status, reason = error.status, error.reason
        failure_stage = stages.key
        stages.finish("failed", code=error.reply_code, error=reason)
    except ssl.SSLCertVerificationError as error:
        status, reason = "tls_verify_failed", "certificate_verification"
        failure_stage = stages.key
        stages.finish("failed", code=error_code(error), error=reason)
    except (OSError, http.client.HTTPException) as error:
        status, reason = ("partial" if received else "failed"), type(error).__name__
        ssl_reason = getattr(error, "reason", None)
        if isinstance(error, ssl.SSLError) and isinstance(ssl_reason, str) and re.fullmatch(r"[A-Z0-9_]+", ssl_reason):
            reason = ssl_reason
        failure_stage = stages.key
        stages.finish("failed", code=error_code(error), error=reason)

    elapsed = time.perf_counter() - started
    sample.update(status=status, actual_bytes=received, http=http_status, curl_exit=None,
                  ttfb_s=(reader.first_byte - started if reader is not None and reader.first_byte is not None else None),
                  total_s=elapsed, wall_s=elapsed, edge=edge, direction="download", family=None,
                  country=None, error=reason, method=METHOD_LABELS[ingress], entry_method=ingress)
    if valid and status in {"ok", "partial", "timeout_partial", "cancelled"} and received and elapsed > 0:
        sample["mbps"] = received * 8 / elapsed / 1_000_000
    if status == "ok" and target.key == "exit_trace":
        fields = dict(line.split("=", 1) for line in trace.decode("utf-8", errors="replace").splitlines() if "=" in line)
        try:
            address = ipaddress.ip_address(fields.get("ip", ""))
        except ValueError:
            sample["status"] = "invalid_response"
            sample["error"] = "trace_response_invalid"
            failure_stage = "finish"
            stages.finish("invalid_response", error=sample["error"])
            sample.pop("mbps", None)
        else:
            mapped = address.ipv4_mapped if address.version == 6 else None
            sample["family"] = f"IPv{(mapped or address).version}"
            for field, key, pattern in (("loc", "country", "[A-Z]{2}"), ("colo", "edge", "[A-Z]{3}")):
                if re.fullmatch(pattern, fields.get(field, "")):
                    sample[key] = fields[field]
    # A stage timeline is local diagnostic evidence, independent of route verification.
    sample["stages"] = list(stages.rows.values())
    if failure_stage:
        sample.update(failure_stage=failure_stage, failure_stage_label=stage_label(failure_stage))
    return sample
