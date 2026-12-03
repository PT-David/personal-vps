"""Protocol labels describe the user's configuration, never a measured session."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Protocol:
    name: str
    aliases: tuple[str, ...]
    transports: tuple[str, ...]


TRANSPORTS = {
    "unknown": ("未知", None),
    "raw_tcp": ("RAW / TCP", "tcp"),
    "ws_tcp": ("WebSocket / TCP", "tcp"),
    "xhttp_tcp": ("XHTTP / TCP", "tcp"),
    "xhttp_quic": ("XHTTP（QUIC 基于 UDP）", "quic"),
    "quic_udp": ("QUIC（基于 UDP）", "quic"),
    "tcp_tls": ("TCP / TLS", "tcp"),
    "udp": ("UDP", "udp"),
}
PROTOCOLS = {
    "vless": Protocol("VLESS", ("vless",), ("unknown", "raw_tcp", "ws_tcp", "xhttp_tcp", "xhttp_quic")),
    "hysteria2": Protocol("Hysteria 2（HY2）", ("hy2", "hysteria2"), ("quic_udp",)),
    "anytls": Protocol("AnyTLS", ("anytls",), ("unknown", "tcp_tls", "raw_tcp")),
    "other": Protocol("其他或未知", ("other",), tuple(TRANSPORTS)),
}


def normalize_settings(settings):
    raw = settings.get("protocol_raw", settings.get("protocol")) or ""
    if not isinstance(raw, str):
        raw = ""
    alias = "".join(raw.split()).casefold()
    key = next((key for key, protocol in PROTOCOLS.items() if alias in protocol.aliases), "other")
    supported = PROTOCOLS[key].transports
    transport = settings.get("transport")
    if transport not in supported:
        transport = supported[0]
    return {**settings, "protocol": key, "protocol_raw": raw, "transport": transport,
            "entry_allowed": settings.get("entry_allowed", bool(settings.get("entry")))}


def entry_checks(settings):
    if not (settings["entry_allowed"] and settings.get("entry")):
        return ()
    capability = TRANSPORTS[settings["transport"]][1]
    if capability == "tcp":
        return ("icmp", "tcp" if settings.get("entry_port") else "tcp_port_unknown")
    if capability == "quic":
        return ("icmp", "quic_unmeasured")
    if capability == "udp":
        return ("icmp", "udp_unmeasured")
    return ("icmp", "transport_unknown")


def protocol_label(settings):
    protocol = PROTOCOLS[settings["protocol"]].name
    raw = settings["protocol_raw"]
    if settings["protocol"] == "other" and raw and raw.casefold() != "other":
        return f"{protocol}（原输入 {raw}）"
    return protocol
