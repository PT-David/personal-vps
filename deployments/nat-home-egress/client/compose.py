"""Build independent Xray modes. Never copy an active profile or its web routes."""

import ipaddress
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit

import egress
import books
import nodes
import policy
import sources
from common import file_json, one, require


def mixed(app, live):
    port = app["Inbound"][0]["LocalPort"]
    require(type(port) is int and 0 < port < 65536, "GUI 主 mixed 端口格式错误")
    inbound = one(
        (
            i
            for i in live.get("inbounds", [])
            if i.get("tag") == "socks" and i.get("protocol") in ("socks", "mixed")
        ),
        "期望主 mixed，未找到唯一 socks 入站。请核对实际核心",
    )
    require(inbound["port"] == port, "GUI 与运行文件的主 mixed 端口不同，等待 v2rayN 加载后再诊断")
    return port


def baseline(root, app):
    """Read global protections only. No IndexId or active routing selection is involved."""
    live = file_json(sources.live_path(root))
    core, tun = app["CoreBasicItem"], app["TunModeItem"]
    require(
        not any(core.get(k) for k in ("EnableFragment", "EnableFinalFragment")),
        "当前有额外分片处理，未适配，保留原配置",
    )
    require(
        not (tun["EnableTun"] and tun.get("EnableLegacyProtect", True)),
        "检测到单独的前置 TUN 核心，无法证明完整继承。请保留原配置与防护",
    )
    port = mixed(app, live)
    item = app["Inbound"][0]
    allowed = {"socks": port}
    if item.get("SecondLocalPortEnabled"):
        allowed["socks2"] = port + 1
    if item.get("AllowLANConn") and item.get("NewPort4LAN"):
        allowed["socks3"] = port + 2
    ins = live["inbounds"]
    expected = set(allowed) | ({"tun"} if tun["EnableTun"] else set())
    require(
        {i["tag"] for i in ins} == expected and len(ins) == len(expected),
        "运行入站与 GUI 的 mixed、局域网或 TUN 设置不一致。未复制未知入站",
    )
    for i in ins:
        tag = i["tag"]
        if tag == "tun":
            continue
        lan = tag == "socks3" or (
            tag == "socks" and item.get("AllowLANConn") and not item.get("NewPort4LAN")
        )
        require(
            i["port"] == allowed[tag]
            and i["protocol"] in ("socks", "mixed")
            and i.get("listen") in (("0.0.0.0", "::") if lan else ("127.0.0.1", "::1")),
            "入站监听范围与原 GUI 设置不一致",
        )
        if "UdpEnabled" in item:
            require(
                i.get("settings", {}).get("udp") == item["UdpEnabled"],
                "入站 UDP 与 GUI 设置不符，请等待重载",
            )
        if "SniffingEnabled" in item:
            sniff = i.get("sniffing", {})
            expected_dest = set(item.get("DestOverride") or [])
            if app["SimpleDNSItem"].get("FakeIP"):
                expected_dest.add("fakedns")
            require(
                sniff.get("enabled") == item["SniffingEnabled"]
                and (
                    not item["SniffingEnabled"]
                    or (
                        set(sniff.get("destOverride") or []) == expected_dest
                        and bool(sniff.get("routeOnly")) == (bool(item.get("RouteOnly")) or tun["EnableTun"])
                    )
                ),
                "入站嗅探与 GUI 的 DNS 或路由设置不一致，请检查重载状态",
            )
        if tag == "socks3" and item.get("User") and item.get("Pass"):
            require(
                i["settings"].get("auth") == "password"
                and i["settings"].get("accounts") == [{"user": item["User"], "pass": item["Pass"]}],
                "局域网认证不一致，保留原版",
            )
    guards = []
    if tun["EnableTun"]:
        entry = one(
            (i for i in ins if i.get("protocol") == "tun" and i["tag"] == "tun"), "原生 TUN 入站缺失"
        )
        settings = entry["settings"]
        require(
            settings.get("autoSystemRoutingTable") and settings.get("MTU") == tun["Mtu"],
            "TUN 路由或 MTU 不匹配",
        )
        require(not tun.get("RouteExcludeAddress"), "暂不能独立核验 TUN 路由排除项，保留原配置")
        require(
            "0.0.0.0/0" in settings["autoSystemRoutingTable"]
            and entry.get("sniffing", {}).get("routeOnly") is True,
            "原生 TUN 路由基线不完整",
        )
        if tun.get("StrictRoute", True):
            require(
                {"dns", "misconfigtun"} <= set(settings.get("autoSystemWfpBlockLeak", [])),
                "原生严格防漏缺失",
            )
        if tun.get("EnableIPv6Address"):
            require(any(":" in net for net in settings["autoSystemRoutingTable"]), "原生 IPv6 路由缺失")
        rules = live["routing"]["rules"]
        end = one(
            (
                j
                for j, r in enumerate(rules)
                if r.get("inboundTag") == ["tun"] and r.get("port") == "53" and r.get("outboundTag") == "dns"
            ),
            "TUN 控制面 DNS 规则不唯一",
        )
        guards = rules[: end + 1]
        require(
            len(guards) == 5
            and [r["outboundTag"] for r in guards] == ["block", "block", "dns", "direct", "dns"]
            and guards[0].get("network") == "udp"
            and guards[0].get("port") == "135,137-139,5353"
            and set(guards[1].get("ip", [])) == {"224.0.0.0/3", "ff00::/8"}
            and guards[2].get("port") == "53"
            and guards[2].get("process") == guards[3].get("process")
            and {"self/", "xray/"} <= set(guards[3].get("process", []))
            and set(guards[3]) <= {"type", "process", "outboundTag"},
            "TUN 控制面结构不兼容，不移除任何防护",
        )
    base = {k: deepcopy(live[k]) for k in ("inbounds", "log", "metrics", "policy", "stats") if k in live}
    if "metrics" in base:
        require(base["metrics"]["listen"].startswith("127.0.0.1:"), "统计监听不属于回环")
    return base, guards, live.get("dns", {}).get("hosts", {})


def is_domain(s):
    try:
        ipaddress.ip_address(s)
        return False
    except ValueError:
        return bool(s and "." in s)


def dns_for(p, app, hosts, servers, raw):
    """Use the saved DNS profile with the local policy, not the selected GUI rule set."""
    sd, tun = app["SimpleDNSItem"], app["TunModeItem"]["EnableTun"]
    protected = list(dict.fromkeys(s for s in servers if is_domain(s)))
    tags = []
    if raw:
        require(
            not any(r.get("ruleType") == 2 and r["enabled"] for r in p["rules"]),
            "自定义 DNS 模板不能应用 DNS 专用行",
        )
        from common import decode

        dns = decode(raw["TunDNS" if tun else "NormalDNS"])
        require(isinstance(dns, dict) and isinstance(dns.get("servers"), list), "自定义 DNS 需要完整 JSON")
        if raw.get("UseSystemHosts"):
            require(hosts, "未找到自定义 DNS 的系统 hosts 基线")
            dns["hosts"] = hosts
        if protected:
            require(raw.get("DomainDNSAddress"), "自定义 DNS 未提供入口域名解析服务器")
            dns["servers"].append(
                dict(address=raw["DomainDNSAddress"], skipFallback=True, domains=protected)
            )
        if p["domainStrategy"] == "IPIfNonMatch":
            dns["tag"] = "dns-module"
        return dns, tags, None

    def addresses(key):
        values = [s.strip() for s in (sd.get(key) or "").split(",") if s.strip()]
        require(values, "缺少已保存的 DNS 设置 " + key)
        return list(dict.fromkeys("localhost" if s.startswith("dhcp") else s for s in values))

    direct, remote = addresses("DirectDNS"), addresses("RemoteDNS")
    result = []
    dns = dict(tag="dns-module", servers=result)
    if hosts:
        dns["hosts"] = hosts
    require(
        not (sd.get("AddCommonHosts") or sd.get("Hosts")) or hosts,
        "缺少 hosts 基线，请核实当前 Xray 全局配置",
    )
    if sd.get("ServeStale"):
        dns["serveStale"] = True
    if sd.get("ParallelQuery"):
        dns["enableParallelQuery"] = True
    if sd.get("BlockAAAAQuery"):
        dns["queryStrategy"] = "UseIPv4"

    def split(addr):
        if "://" not in addr and addr.count(":") >= 2 and not addr.startswith("["):
            addr = "[" + str(ipaddress.IPv6Address(addr)) + "]"
        return urlsplit(addr if "://" in addr else "//" + addr)

    def append(group, domains, local=False, expected=None, fallback=False):
        if not domains and not fallback:
            return
        for addr in group:
            parts = split(addr)
            obj = dict(address=addr, skipFallback=not fallback)
            require(not parts.username and parts.hostname, "DNS 地址类型未适配")
            if not parts.scheme or parts.scheme in ("udp", "tcp"):
                obj["address"] = ("tcp://" if parts.scheme == "tcp" else "") + parts.hostname
                if parts.port:
                    obj["port"] = parts.port
            if domains:
                obj["domains"] = list(dict.fromkeys(domains))
            if local:
                tags.append("direct-dns-" + str(len(tags) + 1))
                obj["tag"] = tags[-1]
            if expected:
                obj["expectedIPs"] = expected
            result.append(obj)

    bootstrap = [split(a).hostname for a in direct + remote if is_domain(split(a).hostname)]
    if bootstrap:
        append(addresses("BootstrapDNS"), ["full:" + d for d in bootstrap])
    append(direct, protected, True)
    buckets = {k: [] for k in ("proxy", "local", "pgeo", "lgeo", "expected")}
    expected = [x.strip() for x in (sd.get("DirectExpectedIPs") or "").split(",") if x.strip()]
    regions = [s.split(":")[-1] for s in expected if s.startswith("geoip:")]
    region = regions[-1] if regions else ""
    for rule in p["rules"]:
        if not rule["enabled"] or rule.get("ruleType") == 1 or rule["outboundTag"] == "block":
            continue
        local = rule["outboundTag"] == "direct"
        for v in rule.get("domain", []):
            if v.startswith("#"):
                continue
            v = v.replace("<COMMA>", ",")
            key = "local" if local else "proxy"
            if v.startswith(("geosite:", "ext:")):
                key = "lgeo" if local else "pgeo"
                if (
                    local
                    and region
                    and (v.endswith(("-" + region, "@" + region)) or v == "geosite:" + region)
                ):
                    key = "expected"
            buckets[key].append(v)
    fake = None
    if sd.get("FakeIP"):
        selected = list(buckets) if sd.get("GlobalFakeIp") else ["proxy", "pgeo"]
        domains = [v for k in selected for v in buckets[k]]
        if domains:
            pool = sd["FakeIPRange"]
            total = ipaddress.ip_network(pool).num_addresses - 1
            fake = dict(ipPool=pool, poolSize=total if 0 < total < 2**63 - 1 else 65535)
            append(["fakedns"], domains)
    for key in ("proxy", "local", "pgeo", "lgeo", "expected"):
        local = key in ("local", "lgeo", "expected")
        append(direct if local else remote, buckets[key], local, expected if key == "expected" else None)
    if policy.direct_dns_fallback(p["rules"][-1]):
        append(direct, [], True, fallback=True)
    else:
        result.extend(remote)
    return dns, tags, fake


def network(ob, app, raw):
    core = app["CoreBasicItem"]
    dns = app["SimpleDNSItem"]
    direct = ob["protocol"] == "freedom"
    sock = {}
    if not direct:
        for key, dest in (("BindInterface", "interface"), ("SendThrough", "sendThrough")):
            if core.get(key):
                (sock if dest == "interface" else ob)[dest] = core[key].strip()
        if not raw and dns.get("Strategy4Proxy") not in (None, "", "AsIs"):
            ob["targetStrategy"] = dns["Strategy4Proxy"]
    strategy = (
        (raw.get("DomainStrategy4Freedom") if direct else None)
        if raw
        else dns.get("Strategy4Freedom" if direct else "Strategy4ProxyDial")
    )
    if strategy not in (None, "", "AsIs"):
        sock["domainStrategy"] = strategy
        if not raw and dns.get("EnableHappyEyeballs"):
            sock["happyEyeballs"] = {
                k[0].lower() + k[1:]: v for k, v in app["HappyEyeballs4RayItem"].items()
            }
    if sock:
        ob.setdefault("streamSettings", {})["sockopt"] = sock


def generate(p, *, mid=None, snapshot=False):
    """Diagnostic projection may use a trusted snapshot. All publications resolve live sources."""
    if mid is not None:
        require(mid in p["modes"], "组合不存在，请重新核对")
        p = dict(p, modes={mid: p["modes"][mid]})
    require(p["modes"], "请先添加至少一个组合")
    root = Path(p["location"]["data"])
    app = sources.app_settings(root)
    base, guards, hosts = baseline(root, app)
    raw = sources.extras(root)
    if p["schema"] == 4:
        books.check(p)
    inbounds = {i["tag"] for i in base["inbounds"]} | {"dns-module"}
    problems = [egress.problem(books.for_mode(p, mid), item) for mid, item in p["modes"].items()]
    require(not any(problems), "；".join(filter(None, problems)) + "。请编辑组合补齐，或只保存其他规则集。")
    originals = nodes.resolve(
        p, {i for mode in p["modes"].values() for i in mode["selected"].values()}, snapshot=snapshot
    )
    outputs = {}
    for mid, item in p["modes"].items():
        selected = books.for_mode(p, mid)
        policy.put_mode(deepcopy(selected), item["name"], item["selected"], mid)
        rules = policy.validate(selected, inbounds)
        cfg = deepcopy(base)
        exits = {g: dict(deepcopy(originals[nid]), tag=g) for g, nid in sorted(item["selected"].items())}
        dns, local_tags, fake = dns_for(
            selected, app, hosts, [x["settings"]["address"] for x in exits.values()], raw
        )
        cfg["dns"] = dns
        if fake:
            cfg["fakedns"] = fake
        exits.update(
            direct=dict(protocol="freedom", tag="direct"), block=dict(protocol="blackhole", tag="block")
        )
        if guards:
            exits["dns"] = dict(protocol="dns", tag="dns")
        for tag in (*item["selected"], "direct"):
            network(exits[tag], app, raw)
        cfg["outbounds"] = [exits.pop(selected["default"]), *exits.values()]
        controls = []
        if local_tags:
            controls.append(dict(type="field", inboundTag=local_tags, outboundTag="direct"))
        if dns.get("tag") == "dns-module":
            controls.append(
                dict(type="field", inboundTag=["dns-module"], outboundTag=egress.dns_path(selected, item))
            )
        cfg["routing"] = dict(
            domainStrategy=selected["domainStrategy"], rules=deepcopy(guards + rules + controls)
        )
        outputs[mid] = cfg
    return outputs
