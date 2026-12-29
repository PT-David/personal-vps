"""v2rayN 7.25.6 Xray inbound inheritance, shared by generation and the local inspector."""

import ipaddress
from dataclasses import dataclass, replace

from common import Refused, require

NAMES = {"socks": "主入口", "socks2": "第二入口", "socks3": "独立 LAN", "tun": "原生 TUN"}
PROTOCOLS = {"http": "HTTP", "tls": "TLS", "quic": "QUIC", "fakedns": "FakeDNS"}
KEYS = {"enabled", "destOverride", "metadataOnly", "routeOnly", "domainsExcluded", "ipsExcluded"}
UNKNOWN = "未核实"
ABSENT = "无"


def flag(value):
    require(type(value) is bool, "入口开关类型异常，未更改配置")
    return value


def protocols(value):
    if value is None:
        return ()
    require(
        isinstance(value, list)
        and all(isinstance(k, str) and k in PROTOCOLS for k in value)
        and len(value) == len(set(value)),
        "入口嗅探协议异常，请核对原配置",
    )
    return tuple(key for key in PROTOCOLS if key in value)


def excluded(value):
    if value is None:
        return False
    require(isinstance(value, list) and all(isinstance(k, str) for k in value), "入口嗅探排除项异常")
    return bool(value)


@dataclass(frozen=True)
class Sniff:
    enabled: bool
    dest: tuple
    route: bool
    metadata: bool = False
    domains: bool = False
    ips: bool = False

    def difference(self, actual):
        for key, label in (
            ("enabled", "开关"),
            ("metadata", "仅元数据"),
            ("domains", "域名排除项"),
            ("ips", "IP 排除项"),
            ("route", "仅路由"),
            ("dest", "协议列表"),
        ):
            if getattr(self, key) != getattr(actual, key):
                return label
        return ""

    def safe(self):
        # Never include an unknown token, source address, raw exclusion or authenticated LAN account.
        return dict(
            enabled=self.enabled,
            protocols=[PROTOCOLS[k] for k in self.dest],
            routeOnly=self.route,
            metadataOnly=self.metadata,
            exclusions="、".join(x for x, show in (("域名排除", self.domains), ("IP 排除", self.ips)) if show)
            or ABSENT,
        )


def read(entry):
    s = entry.get("sniffing", {})
    require(isinstance(s, dict) and s.keys() <= KEYS, "入口嗅探字段不受支持")
    return Sniff(
        flag(s.get("enabled", False)),
        protocols(s.get("destOverride")),
        flag(s.get("routeOnly", False)),
        flag(s.get("metadataOnly", False)),
        excluded(s.get("domainsExcluded")),
        excluded(s.get("ipsExcluded")),
    )


def tun_mode(app):
    settings = app["TunModeItem"]
    if not flag(settings["EnableTun"]):
        return "未启用"
    return "前置核心" if flag(settings.get("EnableLegacyProtect", True)) else "原生"


def strict_route(app):
    strict = app["TunModeItem"].get("StrictRoute", True)
    require(type(strict) is bool, "原生 TUN 严格防漏开关格式异常，请核对 GUI 设置")
    return strict


def fake_enabled(app):
    sd = app["SimpleDNSItem"]
    enabled = sd.get("FakeIP")
    if enabled is None or not flag(enabled):
        return False
    scope, pool = sd.get("GlobalFakeIp"), sd.get("FakeIPRange")
    require(scope is None or type(scope) is bool, "FakeDNS 全局开关格式异常，请核对 DNS 设置")
    require(pool is None or isinstance(pool, str), "FakeDNS 地址池格式异常，请核对 DNS 设置")
    return True


def expectation(app):
    item = app["Inbound"][0]
    dest = protocols(item.get("DestOverride", ["http", "tls"]))
    if fake_enabled(app) and "fakedns" not in dest:
        dest += ("fakedns",)
    requested = Sniff(flag(item.get("SniffingEnabled", True)), dest, flag(item.get("RouteOnly", False)))
    expected = {"socks": requested}
    if flag(item.get("SecondLocalPortEnabled", False)):
        expected["socks2"] = requested
    if flag(item.get("AllowLANConn", False)) and flag(item.get("NewPort4LAN", False)):
        expected["socks3"] = requested
    if tun_mode(app) == "原生":
        # GenInbounds shares the primary sniffing object with native TUN *after*
        # creating fresh BuildInbound objects for socks2 and socks3.
        expected["socks"] = expected["tun"] = replace(requested, route=True)
    return expected


def fake_pool(sd):
    # ConfigHandler and GenFakeDns both use the first built-in range when unset.
    pool = sd.get("FakeIPRange") or "198.18.0.0/15"
    try:
        require(isinstance(pool, str), "FakeDNS 地址池格式异常")
        total = ipaddress.ip_network(pool).num_addresses - 1
    except ValueError:
        raise Refused("FakeDNS 地址池格式异常，请核对 DNS 设置") from None
    return dict(ipPool=pool, poolSize=min(total, 2**63 - 1) if total > 0 else 65535)


def fake_state(app, cfg):
    servers = (cfg.get("dns") or {}).get("servers") or []
    present = any((s.get("address") if isinstance(s, dict) else s) == "fakedns" for s in servers)
    pool = cfg.get("fakedns")
    if pool is None and not present:
        # Official generator doesn't emit a pool without an eligible DNS domain.
        return "未见地址池" if fake_enabled(app) else "关闭"
    if (
        not fake_enabled(app)
        or not present
        or not isinstance(pool, dict)
        or type(pool.get("poolSize")) is not int
        or pool != fake_pool(app["SimpleDNSItem"])
    ):
        raise Refused("FakeDNS 地址池、解析器与 GUI 不一致，请保留原配置并核对 DNS")
    return "解析器和地址池一致"


def unspecified(app, entries):
    # Older minimal profiles may have no sniffing declaration on either side.
    # Preserve those files verbatim, without claiming a capability. Any explicit
    # field (including an isolated disabled TUN) opts into the full check.
    return not ({"SniffingEnabled", "RouteOnly", "DestOverride"} & app["Inbound"][0].keys()) and all(
        isinstance(i.get("sniffing", {}), dict)
        and not set(i.get("sniffing", {})) - ({"routeOnly"} if i.get("tag") == "tun" else set())
        for i in entries
    )


def validate(app, live):
    expected = expectation(app)
    entries = live["inbounds"]
    fake_state(app, live)
    minimal = unspecified(app, entries)
    for item in entries:
        key = item["tag"]
        actual = read(item)
        if minimal:
            continue
        difference = expected[key].difference(actual)
        require(not difference, f"{NAMES[key]}嗅探的{difference}与 GUI 不一致，请核对已保存配置和重载状态")
