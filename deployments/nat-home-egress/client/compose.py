"""Build independent Xray modes. Never copy an active profile or its web routes."""

import ipaddress
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit

import egress
import books
import inbounds as inbound_policy
import native_tun
import nodes
import policy
import sources
from common import Refused, digest, file_json, one, require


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
    return validate_baseline(root, app, file_json(sources.live_path(root)), native_tun.families())


def validate_baseline(root, app, live, system):
    core, tun = app["CoreBasicItem"], app["TunModeItem"]
    require(
        not any(core.get(k) for k in ("EnableFragment", "EnableFinalFragment")),
        "当前有额外分片处理，未适配，保留原配置",
    )
    require(
        inbound_policy.tun_mode(app) != "前置核心",
        "GUI 选择前置 TUN 核心，工作台暂不支持继承。请保留原配置与防护",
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
        all(isinstance(i.get("tag"), str) for i in ins)
        and {i["tag"] for i in ins} == expected and len(ins) == len(expected),
        "运行入站与 GUI 的 mixed、局域网或 TUN 设置不一致。未复制未知入站",
    )
    inbound_policy.validate(app, live)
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
            entry.get("sniffing", {}).get("routeOnly") is True,
            "原生 TUN 路由基线不完整",
        )
        leaks = settings.get("autoSystemWfpBlockLeak", [])
        require(isinstance(leaks, list) and all(isinstance(v, str) for v in leaks), "原生防漏设置异常")
        if inbound_policy.strict_route(app):
            require({"dns", "misconfigtun"} <= set(leaks), "原生严格防漏缺失")
        if any(v.lower() == "dns" for v in leaks):
            # Xray 26.10.10 only enforces this dependency in a Windows build.
            servers = settings.get("dns")
            try:
                valid = isinstance(servers, list) and servers and all(
                    isinstance(s, str) and ipaddress.ip_address(s) for s in servers
                )
            except ValueError:
                valid = False
            require(valid, "原生 TUN 的 DNS 防漏需要有效的入口 DNS 地址列表，请核对原配置并保留防护")
        native_tun.check_routes(tun, settings, system)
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
        native_tun.validate_guards(guards, root)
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
        selected = list(buckets) if sd.get("GlobalFakeIp") is not False else ["proxy", "pgeo"]
        domains = [v for k in selected for v in buckets[k]]
        if domains:
            fake = inbound_policy.fake_pool(sd)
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


class _ChangedEntry(Refused):
    def __init__(self, code):
        self.code = code
        super().__init__("原生入口、地址族或保护来源已改变，未改动旧版。请先返回普通版核对")


def _projection(p, mid, app, current, anchors, system, companion, *, rebuild=False):
    """An entry belongs to its own saved file. A GUI switch never migrates the rest."""
    root = Path(p["location"]["data"])
    base, guards, hosts = current
    old = anchors.get(mid)
    parent = p["modes"][mid].get("tun_of")
    if parent:
        require(parent in anchors and not native_tun.kind(anchors[parent]), "缺少普通版来源，停止生成 TUN 版")
        require(not old or native_tun.kind(old), "TUN 版方向与生成记录不一致")
        source = anchors[parent]
        plain = native_tun.for_kind(app, False)
        validate_baseline(root, plain, source, system)
        native_tun.compatible_mixed(plain, source["inbounds"])
        requested = native_tun.for_kind(app, True)
        native_tun.compatible(requested, system)
        entries, prefix = native_tun.project(requested, source["inbounds"], system.global6, companion)
        target = dict(source, inbounds=entries, routing=dict(rules=prefix))
        if old and not rebuild:
            before = one((i["settings"] for i in old["inbounds"] if i["tag"] == "tun"), "原生入口不唯一")
            after = entries[-1]["settings"]
            if before.get("autoSystemRoutingTable") != after["autoSystemRoutingTable"]:
                raise _ChangedEntry("ipv6")
            if before.get("MTU") != after["MTU"]:
                raise _ChangedEntry("mtu")
            if old["inbounds"] != entries or old["routing"]["rules"][:5] != prefix:
                raise _ChangedEntry("entry")
        return requested, *validate_baseline(root, requested, target, system)
    if old:
        native = native_tun.kind(old)
        # A legacy native file may use its own gateway/DNS. Never replace it with a template.
        if native or native != bool(guards):
            own = native_tun.for_kind(app, native)
            return own, *validate_baseline(root, own, old, system)
    elif guards and anchors and not all(native_tun.kind(c) for c in anchors.values()):
        require(False, "新增普通组合前请先加载普通版，避免把原生入口带给其他组合")
    return app, base, guards, hosts


def generate(p, *, mid=None, snapshot=False, anchors=None, deferred=None, rebuild=None):
    """Validate the live source, each saved direction and the final generated file."""
    root = Path(p["location"]["data"])
    return _render(p, sources.app_settings(root), file_json(sources.live_path(root)), native_tun.families(),
                   mid=mid, snapshot=snapshot, anchors=anchors, deferred=deferred, rebuild=rebuild)


def check_transition(p, pair, app, live, saved, system):
    """Read-only cross-check of two existing files. Never supply an output to publication or traffic."""
    error = "切换中的文件或来源不一致"
    require(inbound_policy.tun_mode(app) == "原生" and not native_tun.kind(live), error)
    require(digest(live) == digest(saved[pair[0]]), error)
    # Only the switch differs during the middle step. Recheck the ordinary bytes against
    # the ordinary expectations. _projection independently restores all native requirements.
    plain = native_tun.for_kind(app, False)
    for mid in pair:
        generated = _render(p, plain, live, system, anchors=saved, mid=mid)
        require(digest(generated[mid]) == digest(saved[mid]), error)


def _render(p, app, live, system, *, mid=None, snapshot=False, anchors=None, deferred=None, rebuild=None):
    if p["schema"] == 4:
        books.check(p)
    if mid is not None:
        require(mid in p["modes"], "组合不存在，请重新核对")
    modes = p["modes"] if mid is None else {mid: p["modes"][mid]}
    require(modes, "请先添加至少一个组合")
    root = Path(p["location"]["data"])
    current = validate_baseline(root, app, live, system)
    raw = sources.extras(root)
    anchors = anchors or {}
    # Only a publication plan may carry an existing derivative unchanged. Diagnostics,
    # initial creation, restore, and an explicitly reviewed rebuild always fail closed.
    pending = deferred if deferred is not None else {}
    native = {k for k, m in modes.items() if "tun_of" in m}
    require(pending.keys() <= native and (rebuild is None or rebuild in native), "待核对范围已改变")
    may_hold = native.intersection(anchors) - {rebuild} if deferred is not None else set()
    companion = ""
    if native - pending.keys():
        try:
            require(not raw, "存在自定义 DNS 模板，无法核实两版解析路径。保留原件")
            companion = native_tun.verify_build(p["location"])
        except (Refused, OSError):
            if not native - pending.keys() <= may_hold:
                raise
            for key in native - pending.keys():
                pending[key] = "dns" if raw else "build"
    problems = [egress.problem(books.for_mode(p, mid), item) for mid, item in modes.items()]
    require(not any(problems), "；".join(filter(None, problems)) + "。请编辑组合补齐，或只保存其他规则集。")
    originals = nodes.resolve(
        p, {i for mode in modes.values() for i in mode["selected"].values()}, snapshot=snapshot
    )
    outputs = {}
    for mid, item in modes.items():
        if mid in may_hold:
            parent = item["tun_of"]
            require(parent in anchors and not native_tun.kind(anchors[parent])
                    and native_tun.kind(anchors[mid]), "入口来源不明确，停止保存")
            if mid in pending:
                outputs[mid] = anchors[mid]
                continue
        try:
            own, base, guards, hosts = _projection(
                p, mid, app, current, anchors, system, companion, rebuild=mid == rebuild
            )
        except Refused as error:
            if mid not in may_hold:
                raise
            pending[mid] = error.code if isinstance(error, _ChangedEntry) else "settings"
            outputs[mid] = anchors[mid]
            continue
        inbounds = {i["tag"] for i in base["inbounds"]} | {"dns-module"}
        selected = books.for_mode(p, mid)
        policy.put_mode(deepcopy(selected), item["name"], item["selected"], mid)
        rules = policy.validate(selected, inbounds)
        cfg = deepcopy(base)
        exits = {g: dict(deepcopy(originals[nid]), tag=g) for g, nid in sorted(item["selected"].items())}
        dns, local_tags, fake = dns_for(
            selected, own, hosts, [x["settings"]["address"] for x in exits.values()], raw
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
            network(exits[tag], own, raw)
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
        if guards:
            # Leave a byte-equivalent old native file intact on no-op. Newly created
            # and changed native files route internal DNS before catch-all rules.
            if item.get("tun_of") or cfg != anchors.get(mid):
                require(not any("dns-module" in r.get("inboundTag", []) for r in rules),
                        "业务规则引用内部 DNS 标签，无法确认 TUN 版优先顺序")
                cfg["routing"]["rules"] = deepcopy(guards + controls + rules)
            validate_baseline(root, own, cfg, system)
        outputs[mid] = cfg
    return outputs
