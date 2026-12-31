"""7.25.6 native Xray entry and guard projection. No elevation or adapter mutations."""

import ctypes as ct
import hashlib
import ipaddress
import os
import socket
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

import inbounds
from common import Refused, require


# v2rayN-windows-64.zip, 7.25.6. Other builds need their own template check.
GUI = "49bd4774269b7e0b23229b54baab21db85c13b08740ec9beedec37e1357b5749"
XRAY = "accbc95197799903338d59796dff54f79e854cea6cfc87be9c9949211f9a96e6"
SING = "5c19bb3f8c12d4e85b3d47fe63123a7624b314b58dd7a8e32f51004f1c4d2faf"
GUARD_ERROR = "TUN 控制面结构不兼容，不移除任何防护"
FULL, PARTIAL, NONE, UNKNOWN = "完整默认路由", "局部覆盖", "未配置", "无法确认"


@dataclass(frozen=True)
class Families:
    ipv4: bool | None = None
    ipv6: bool | None = None
    global6: bool | None = None
    device: bool | None = None
    competing: bool = False

    def summary(self):
        def yes(value):
            return "是" if value else "否" if value is False else UNKNOWN

        return (
            f"在用接口启用 IPv4 {yes(self.ipv4)}，IPv6 {yes(self.ipv6)}，检测到全局 IPv6 {yes(self.global6)}"
        )


def families():
    """Read active non-loopback adapter flags and the 2000::/3 bit, never store addresses."""
    if os.name != "nt":
        return Families()
    try:
        return _windows_families()
    except (OSError, ValueError, AttributeError, OverflowError, ct.ArgumentError):
        return Families()


def devices(active):
    """Positive conflict hints only. The adapter table cannot prove ownership or absence of a VPN."""
    native = 0
    competing = False
    for name, description in active:
        name = name.casefold()
        if name == "xray_tun":
            native += 1
        elif name.startswith(("xray_tun", "singbox_tun", "sing-box", "sing_tun", "wintun")) or any(
            token in description.casefold() for token in ("wintun", "wireguard tunnel", "tap-windows")
        ):
            competing = True
    return native > 0, competing or native > 1


def _windows_families():
    # The prefixes through SOCKET_ADDRESS and OperStatus of the Windows SDK's
    # IP_ADAPTER_UNICAST_ADDRESS_LH / IP_ADAPTER_ADDRESSES_LH structures.
    class Address(ct.Structure):
        pass

    class Adapter(ct.Structure):
        pass

    ptr = ct.c_void_p
    u32 = ct.c_uint32
    Address._fields_ = [
        ("length", u32),
        ("flags", u32),
        ("next", ct.POINTER(Address)),
        ("sockaddr", ptr),
        ("size", ct.c_int),
    ]
    Adapter._fields_ = [
        ("length", u32),
        ("index", u32),
        ("next", ct.POINTER(Adapter)),
        ("id", ptr),
        ("unicast", ct.POINTER(Address)),
        ("anycast", ptr),
        ("multicast", ptr),
        ("dns", ptr),
        ("suffix", ptr),
        ("description", ct.c_wchar_p),
        ("friendly", ct.c_wchar_p),
        ("physical", ct.c_ubyte * 8),
        ("mac_length", u32),
        ("flags", u32),
        ("mtu", u32),
        ("kind", u32),
        ("status", u32),
    ]
    query = ct.WinDLL("iphlpapi", winmode=0x800).GetAdaptersAddresses
    query.argtypes = (u32, u32, ptr, ptr, ct.POINTER(u32))
    query.restype = u32
    size = u32(16384)
    for _ in range(4):
        if not 0 < size.value <= 16 * 1024 * 1024:
            return Families()
        buffer = ct.create_string_buffer(size.value)
        status = query(0, 2 | 4 | 8, None, buffer, ct.byref(size))
        if status != 111:  # ERROR_BUFFER_OVERFLOW
            break
    if status:
        return Families()
    cursor = ct.cast(buffer, ct.POINTER(Adapter))
    v4 = v6 = global6 = False
    active = []
    while cursor:
        item = cursor.contents
        if item.length < ct.sizeof(Adapter):
            return Families()
        cursor = item.next
        if item.kind == 24 or item.status != 1:  # IF_TYPE_SOFTWARE_LOOPBACK / IfOperStatusUp
            continue
        v4 |= bool(item.flags & 0x80)
        v6 |= bool(item.flags & 0x100)
        active.append((item.friendly or "", item.description or ""))
        addr = item.unicast
        while addr:
            entry = addr.contents
            if entry.length < ct.sizeof(Address) or not entry.sockaddr or entry.size < 2:
                return Families()
            if ct.c_ushort.from_address(entry.sockaddr).value == socket.AF_INET6:
                if entry.size < 24:
                    return Families()
                global6 |= ct.c_ubyte.from_address(entry.sockaddr + 8).value & 0xE0 == 0x20
            addr = entry.next
    return Families(v4, v6, global6, *devices(active))


def coverage(routes):
    """Classify the two address families independently. Partial prefixes never stand for /0."""
    try:
        if not isinstance(routes, list) or len(routes) > 4096:
            return UNKNOWN, UNKNOWN
        nets = {4: [], 6: []}
        for text in routes:
            if not isinstance(text, str) or "/" not in text or "%" in text:
                return UNKNOWN, UNKNOWN
            net = ipaddress.ip_network(text)
            nets[net.version].append(net)

        def status(group):
            if not group:
                return NONE
            return FULL if any(n.prefixlen == 0 for n in ipaddress.collapse_addresses(group)) else PARTIAL

        return status(nets[4]), status(nets[6])
    except ValueError:
        return UNKNOWN, UNKNOWN


def check_routes(tun, settings, system):
    route4, route6 = coverage(settings.get("autoSystemRoutingTable"))
    require(route4 == FULL, f"原生 IPv4 路由{route4}，请核对完整默认路由")
    explicit = inbounds.flag(tun.get("EnableIPv6Address", False))
    needed = explicit or system.global6 or (os.name == "nt" and system.global6 is None)
    if needed or route6 != NONE:
        require(route6 == FULL, f"原生 IPv6 路由{route6}，不能确认完整覆盖")


def guard_rules(companion=""):
    processes = ["xray/", *([companion] if companion else []), "self/"]
    return [
        dict(network="udp", port="135,137-139,5353", outboundTag="block"),
        dict(ip=["224.0.0.0/3", "ff00::/8"], outboundTag="block"),
        dict(process=processes.copy(), port="53", outboundTag="dns"),
        dict(process=processes.copy(), outboundTag="direct"),
        dict(inboundTag=["tun"], port="53", outboundTag="dns"),
    ]


def validate_guards(guards, data):
    require(len(guards) == 5, GUARD_ERROR)
    expected = guard_rules()
    installed = [
        data / "bin/sing_box" / name
        for name in ("sing-box.exe", "sing-box-client.exe")
        if os.path.lexists(data / "bin/sing_box" / name)
    ]
    require(len(installed) <= 1, GUARD_ERROR)
    for n, actual in enumerate(guards):
        require(isinstance(actual, dict) and actual.get("type", "field") == "field", GUARD_ERROR)
        clean = {k: v for k, v in actual.items() if k != "type"}
        if n in (2, 3):
            proc = clean.get("process")
            require(
                isinstance(proc, list)
                and proc == guards[2]["process"]
                and all(isinstance(v, str) and v and "\0" not in v for v in proc),
                GUARD_ERROR,
            )
            extras = [s for s in proc if s not in ("self/", "xray/")]
            require(len(proc) == len(extras) + 2 and len(extras) <= 1, GUARD_ERROR)
            require([Path(path) for path in extras] == installed, GUARD_ERROR)
            if extras and n == 2:
                checked_file(installed[0], SING, "sing-box")
            require(sorted(proc) == sorted([*expected[n]["process"], *extras]), GUARD_ERROR)
            clean["process"] = expected[n]["process"]
        require(clean == expected[n], GUARD_ERROR)


def checked_file(path, expected, label):
    error = f"未核实官方 {label} 文件，请使用配套的 v2rayN 7.25.6 Windows x64 与 Xray 26.10.10"
    require(path.is_file() and path.resolve() == path and not path.is_symlink(), error)
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    require(h.hexdigest() == expected, error)


def verify_build(loc):
    require(os.name == "nt", "仅支持核对过的 Windows x64 发行包，已停止")
    root, data, core = (Path(loc[k]) for k in ("root", "data", "core"))
    checked_file(root / "v2rayN.exe", GUI, "v2rayN")
    require(core == data / "bin/xray/xray.exe", "实际核心与数据目录不配套，未生成 TUN 版")
    checked_file(core, XRAY, "Xray")
    folder = data / "bin/sing_box"
    file = folder / "sing-box.exe"
    require(not (folder / "sing-box-client.exe").exists(), "存在未核对的另一前置核心，请保留原配置")
    if file.exists():
        checked_file(file, SING, "sing-box")
        return str(file)
    return ""


def for_kind(app, native):
    mode = dict(app["TunModeItem"], EnableTun=native)
    return dict(app, TunModeItem=mode)


def mixed_entries(app):
    """7.25.6 BuildInbound, used to verify the ordinary source before appending a TUN entry."""
    item = app["Inbound"][0]
    require(item.get("Protocol", "socks") == "socks" and len(app["Inbound"]) == 1, "主入口来源不明确")
    entries = []
    for key, sniff in inbounds.expectation(for_kind(app, False)).items():
        dest = list(item.get("DestOverride", ["http", "tls"]))
        if "fakedns" in sniff.dest and "fakedns" not in dest:
            dest.append("fakedns")
        settings = dict(auth="noauth", udp=inbounds.flag(item["UdpEnabled"]), allowTransparent=False)
        if key == "socks3" and item.get("User") and item.get("Pass"):
            settings.update(auth="password", accounts=[dict(user=item["User"], **{"pass": item["Pass"]})])
        lan = key == "socks3" or (key == "socks" and item.get("AllowLANConn") and not item.get("NewPort4LAN"))
        entries.append(
            dict(
                tag=key,
                protocol="mixed",
                port=item["LocalPort"] + {"socks": 0, "socks2": 1, "socks3": 2}[key],
                listen="0.0.0.0" if lan else "127.0.0.1",
                settings=settings,
                sniffing=dict(enabled=sniff.enabled, destOverride=dest, routeOnly=sniff.route),
            )
        )
    return entries


def project(app, ordinary, global6, companion):
    """Equivalent of ServiceLib GenInbounds / GenRouting on the supported Windows branch."""
    tun = app["TunModeItem"]
    settings = dict(
        name="xray_tun",
        MTU=tun["Mtu"],
        gateway=[tun.get("IPv4Address") or "172.18.0.1/30"],
        dns=["1.1.1.1", "8.8.8.8"],
        autoSystemRoutingTable=["0.0.0.0/0"],
        autoOutboundsInterface=(app["CoreBasicItem"].get("BindInterface") or "").strip() or "auto",
    )
    if inbounds.flag(tun.get("EnableIPv6Address", False)):
        settings["gateway"].append(tun.get("IPv6Address") or "fc00::172:18:0:1/126")
    if len(settings["gateway"]) == 2 or global6:
        settings["autoSystemRoutingTable"].append("::/0")
    if inbounds.strict_route(app):
        settings["autoSystemWfpBlockLeak"] = ["dns", "misconfigtun"]
    entries = deepcopy(ordinary)
    entries[0]["sniffing"]["routeOnly"] = True
    entries.append(
        dict(tag="tun", protocol="tun", settings=settings, sniffing=deepcopy(entries[0]["sniffing"]))
    )
    return entries, guard_rules(companion)


def kind(cfg):
    entries = cfg["inbounds"]
    native = [i for i in entries if i.get("tag") == "tun" or i.get("protocol") == "tun"]
    require(
        len(native) <= 1 and all(i["tag"] == i["protocol"] == "tun" for i in native),
        "入口方向不明确，保留原文件",
    )
    return bool(native)


def compatible(app, system):
    tun, core = app["TunModeItem"], app["CoreBasicItem"]
    require(inbounds.tun_mode(app) == "原生", "设置中选择了前置核心，不能生成原生 TUN 版。请保留普通版")
    require(inbounds.strict_route(app), "未确认严格路由防护，保留普通版。不要关闭防护")
    require(
        tun.get("AutoRoute", True) is True and not tun.get("RouteExcludeAddress"),
        "自动路由关闭或有排除范围，不能确认全覆盖。已保留普通版",
    )
    require(
        not core.get("BindInterface") and not core.get("SendThrough"),
        "已指定出口网卡或发送地址，无法独立核对原生接管。请保留普通版",
    )
    require(type(tun.get("Mtu")) is int and 1280 <= tun["Mtu"] <= 65535, "请在 v2rayN 核对 TUN 的 MTU")
    require(
        system.ipv4 is True and system.ipv6 is not None and system.global6 is not None,
        "未确认主机地址族或在用 IPv4，保留普通版",
    )
    require(
        not inbounds.flag(tun.get("EnableIPv6Address", False)) or system.ipv6,
        "未见在用接口启用 IPv6，请核对后再生成",
    )
    for family, value in ((4, tun.get("IPv4Address")), (6, tun.get("IPv6Address"))):
        if not value:
            continue
        try:
            require(isinstance(value, str) and "%" not in value, "TUN 网关格式异常")
            addr = ipaddress.ip_interface(value)
            private = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16") if family == 4 else ("fc00::/7",)
            require(
                addr.version == family
                and any(addr.network.subnet_of(ipaddress.ip_network(block)) for block in private)
                and addr.network.prefixlen <= addr.max_prefixlen - 2
                and addr.ip not in (addr.network.network_address, addr.network.broadcast_address)
                and addr.ip.is_private
                and not addr.ip.is_loopback
                and not addr.ip.is_link_local
                and not addr.ip.is_unspecified
                and not addr.ip.is_multicast,
                "TUN 网关地址或前缀不受支持，保留原文件",
            )
        except ValueError:
            raise Refused("TUN 网关地址或前缀不受支持，保留原文件") from None


def compatible_mixed(app, ordinary):
    """Keep actual input order and values, including LAN accounts. No new local listeners."""
    expected = mixed_entries(app)
    test = deepcopy(ordinary)
    for entry in test:
        settings = entry.get("settings", {})
        settings.setdefault("auth", "noauth")
        settings.setdefault("allowTransparent", False)
    require(test == expected, "普通版入口与 7.25.6 原生模板不一致，请先在 v2rayN 核对重载")
