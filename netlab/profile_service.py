"""Shared validation and snapshot mutations for both user interfaces."""
import ipaddress
from math import isfinite
from uuid import uuid4

from profiles import PROTOCOLS, TRANSPORTS, normalize_settings
from run_context import INGRESS


DEVICE = ("device_id", "device_name", "device_region", "device_role")
PACKAGE = ("nominal_down_mbps", "nominal_up_mbps", "shared_capacity_mbps", "shared_quota_gb")
BANDWIDTH = {"hy2_up_mbps", "hy2_down_mbps"}
NUMERIC = {*BANDWIDTH, *PACKAGE}
INGRESS_CHOICES = {"default": "采用程序默认", **INGRESS}
PROXY_MODES = {"unknown": "未知", "mixed": "Mixed", "socks5": "SOCKS5", "http": "HTTP"}
EDITABLE = {
    "name", "protocol", "port", "proxy_mode", "ingress", "transport", "entry", "entry_port", "entry_allowed",
    "device_name", "device_region", "device_role", "node_name", "variant_note", "transport_tag",
    "hy2_congestion", *NUMERIC,
}


def validate_field(field, raw, settings):
    if field not in EDITABLE:
        raise ValueError("档案字段无效。")
    if field == "entry_allowed":
        if type(raw) is not bool or raw and not settings.get("entry"):
            raise ValueError("请先填写入口 IP，再确认探测授权。")
        return raw
    if raw is not None and (isinstance(raw, bool) or not isinstance(raw, (str, int, float))):
        raise ValueError("字段值格式无效。")
    text = str(raw).strip() if raw is not None else ""
    if len(text) > 160 or any(ord(char) < 32 for char in text):
        raise ValueError("请填写不超过 160 字符的一行内容。")
    if field in {"name", "port"} and text in {"", "-"}:
        raise ValueError("这个字段为必填项。")
    if field in {"port", "entry_port"} and text not in {"", "-"}:
        try:
            port = int(text)
        except ValueError:
            port = 0
        if not 1 <= port <= 65535:
            raise ValueError("请输入 1–65535 之间的端口。")
        return port
    if field == "protocol":
        if text not in PROTOCOLS:
            raise ValueError("请选择支持的协议，或选择其他／未知。")
        return text
    if field == "ingress":
        if text not in INGRESS_CHOICES:
            raise ValueError("请选择默认入口、SOCKS5 或 HTTP CONNECT。")
        return text
    if field == "proxy_mode":
        if text not in PROXY_MODES:
            raise ValueError("本地入口类型无效。")
        return text
    if field == "transport":
        if text not in PROTOCOLS[settings["protocol"]].transports:
            raise ValueError("当前协议不支持此传输方式。")
        return text
    if text in {"", "-"}:
        return "" if field == "entry" else None
    if field == "entry":
        try:
            return str(ipaddress.ip_address(text))
        except ValueError:
            raise ValueError("请输入 IPv4 或 IPv6 地址。") from None
    if field in BANDWIDTH:
        if text.lower() in {"auto", "自动"}:
            return "auto"
        if text in {"?", "unknown", "未知"}:
            return "unknown"
    if field in NUMERIC:
        try:
            result = float(text)
        except ValueError:
            result = -1
        if not isfinite(result) or result < 0:
            raise ValueError("请输入非负数，或用 - 清空。")
        return result
    return text


def fresh_settings():
    node = uuid4().hex
    return normalize_settings({
        "name": "当前线路", "port": 10808, "protocol": "other", "entry": "", "entry_allowed": False,
        "device_id": uuid4().hex, "line_id": uuid4().hex, "node_id": node, "hops": [node],
    })


def apply_fields(config, updates):
    if not isinstance(updates, dict) or updates.keys() - EDITABLE:
        raise ValueError("包含不支持的档案字段。")
    result = dict(config)
    if "protocol" in updates:
        protocol = validate_field("protocol", updates["protocol"], result)
        if protocol != config["protocol"]:
            result.update(protocol=protocol, protocol_raw=protocol, transport=PROTOCOLS[protocol].transports[0])
    for field, raw in updates.items():
        if field not in {"protocol", "entry_allowed"}:
            result[field] = validate_field(field, raw, result)
    if any(result.get(key) != config.get(key) for key in ("protocol", "entry", "entry_port")):
        result["entry_allowed"] = False
    if "entry_allowed" in updates:
        result["entry_allowed"] = validate_field("entry_allowed", updates["entry_allowed"], result)
    return normalize_settings(result)


def change_vps(config, source=None):
    node = uuid4().hex
    return {**config, **{key: (source or {}).get(key) for key in (*DEVICE, *PACKAGE)},
            "device_id": source.get("device_id") if source else uuid4().hex,
            "line_id": uuid4().hex, "node_id": node, "hops": [node], "node_name": None,
            "entry": "", "entry_port": None, "entry_allowed": False}


def node_snapshot(settings, original):
    if settings.get("node_id") == original.get("node_id") and any(
            settings.get(key) != original.get(key) for key in ("protocol", "entry", "entry_port")):
        node = uuid4().hex
        settings = {**settings, "node_id": node, "hops": [node]}
    return settings


def choices_for(field):
    return {
        "protocol": {key: value.name for key, value in PROTOCOLS.items()},
        "transport": {key: value[0] for key, value in TRANSPORTS.items()},
        "proxy_mode": PROXY_MODES,
        "ingress": INGRESS_CHOICES,
        "entry_allowed": {"false": "未授权", "true": "已授权"},
    }.get(field)
