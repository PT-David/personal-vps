"""Per-run client declarations and the identity of effective test parameters."""
from hashlib import sha256
import json

TUN = {"on": "已开启", "off": "已关闭", "unknown": "未知"}
ENTRY_METHOD = "SOCKS5"
INGRESS = {"socks5": "显式 SOCKS5", "http_connect": "HTTP CONNECT"}
INGRESS_MODES = {"socks5": "explicit_socks", "http_connect": "explicit_http_connect"}
TECHNICAL_FIELDS = (
    "device_id", "line_id", "node_id", "protocol", "transport", "hops", "port",
    "entry", "entry_port", "hy2_up_mbps", "hy2_down_mbps", "hy2_congestion", "transport_tag",
)


def resolve_ingress(settings, requested=None, default="socks5"):
    if requested is not None:
        if not isinstance(requested, str) or requested not in INGRESS:
            raise ValueError("请选择 SOCKS5 或 HTTP CONNECT。")
        return requested
    configured = settings.get("ingress")
    return configured if isinstance(configured, str) and configured in INGRESS else default


def ingress_mode(method):
    return INGRESS_MODES[method]


def ingress_label(method):
    return INGRESS.get(method, "未记录")


def recorded_ingress(details):
    method = details.get("entry_method")
    if isinstance(method, str) and method in INGRESS:
        return method
    # Previous releases always used SOCKS5, even for profiles declared as Mixed or HTTP.
    return "http_connect" if details.get("mode") == "explicit_http_connect" else "socks5"


def parameter_id(settings):
    fields = [settings.get(field, "unknown" if field in {"hy2_up_mbps", "hy2_down_mbps"} else None)
              for field in TECHNICAL_FIELDS if settings.get("protocol") == "hysteria2" or not field.startswith("hy2_")]
    fields = [float(value) if type(value) is int else value for value in fields]
    return sha256(json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def effective_environment(run):
    if "environment" in run.get("details", {}):
        return run["details"]["environment"]
    settings = run["settings"]
    return {"network_id": settings.get("network_id"), "network_name": settings.get("network_name"),
            "tun": settings.get("tun"), "source": "旧档案快照"}


def tun_label(value):
    return TUN.get(value, "未知")
