"""Compile v2rayN GUI rules against a verified native Xray snapshot. No network I/O."""
from copy import deepcopy
import hashlib
import ipaddress
import json
import re
import sqlite3
import ssl
import uuid
from contextlib import closing


class Refused(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise Refused(reason)


def unique(pairs):
    result = {}
    for k, v in pairs:
        require(k not in result, "JSON 键重复")
        result[k] = v
    return result


def decode(data):
    if isinstance(data, bytes):
        data = data.decode("utf-8-sig")
    return json.loads(data, object_pairs_hook=unique)


def packed(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(obj):
    return hashlib.sha256(packed(obj).encode()).hexdigest()


ROLES = ("lc-hy", "home-hy", "lc-vl", "home-vl")
BUILTINS = {"proxy": "hysteria", "block": "blackhole", "direct": "freedom", "dns": "dns"}
ARRAYS = ("domain", "ip", "process", "inboundTag", "protocol")
KEYS = (*ARRAYS, "id", "type", "enabled", "remarks", "ruleType", "outboundTag", "port", "network")
SPELLINGS = {form: k for k in KEYS for form in (k, k[0].upper() + k[1:])}


def normalize(rows):
    require(isinstance(rows, list) and rows, "规则列表为空或格式不符")
    result = []
    for i, row in enumerate(rows, 1):
        msg = f"第 {i} 条规则"
        require(isinstance(row, dict) and set(row) <= SPELLINGS.keys(), msg + " 含未知字段")
        r = unique((SPELLINGS[k], v) for k, v in row.items() if v is not None)
        r.pop("id", None)
        require(type(r.get("enabled")) is bool, msg + " 缺少启用状态")
        require(r.get("type") in (None, "", "field"), msg + " 类型未知")
        require(type(r.get("ruleType", 0)) is int and r.get("ruleType", 0) in (0, 1, 2), msg + " 作用范围未知")
        require(all(isinstance(r.get(k, ""), str) for k in ("remarks", "port", "network")), msg + " 字段格式错误")
        for k in ARRAYS:
            vals = r.get(k, [])
            require(isinstance(vals, list) and all(isinstance(v, str) and v and v.strip() == v for v in vals),
                    msg + " 列表无效")
        result.append(r)
    return result


def compile_rules(rows, aliases, inbound_tags):
    """One GUI row becomes up to three ordered OR branches. Shared constraints stay AND."""
    result = []
    for i, row in enumerate(normalize(rows), 1):
        msg = f"第 {i} 条规则"
        name = row.get("outboundTag")
        require(isinstance(name, str) and name in aliases, msg + " 未知出站或节点已改名")
        tag = aliases[name]
        require(tag in ("proxy", "HOME", "direct", "block"), msg + " 非法映射")
        if not row["enabled"]:
            continue
        if row.get("ruleType") == 2:
            require(row.get("domain") and tag != "HOME", msg + " 不支持该 DNS 专用规则")
            continue
        shared = {k: row[k] for k in ("protocol", "network", "port", "inboundTag") if row.get(k)}
        require(set(shared.get("inboundTag", [])) <= inbound_tags, msg + " 入站不存在")
        require(shared.get("network", "tcp") in ("tcp", "udp", "tcp,udp", "udp,tcp"), msg + " 网络类型无效")
        r = dict(shared, type="field", outboundTag=tag)
        groups = []
        for field in ("domain", "ip", "process"):
            values = row.get(field)
            if not values:
                continue
            if field == "domain":
                values = [v.replace("<COMMA>", ",") for v in values if not v.startswith("#")]
                require(values, msg + " 域名只有注释")
            groups.append({**r, field: values})
        require(groups or shared, msg + " 没有匹配条件")
        result.extend(groups or [r])
    require(any(r["outboundTag"] == "HOME" for r in result), "无启用的家宽规则")
    return result


def one(items, message):
    items = list(items)
    require(len(items) == 1, message)
    return items[0]


def read_gui(db, rule_name, names, clipboard=None):
    """Only SELECT. Never invoke v2rayN's database initializers or edit its files."""
    require(db.is_file(), "未找到 guiNDB.db")
    require(set(names) == set(ROLES) and all(isinstance(v, str) and v.strip() == v and v for v in names.values()),
            "指定四个原始节点的完整备注")
    require(len(set(names.values()) | set(BUILTINS) | {"HOME"}) == len(ROLES) + len(BUILTINS) + 1, "节点备注冲突")
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as con:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA query_only=ON")
        con.execute("PRAGMA trusted_schema=OFF")
        con.execute("BEGIN")
        routing = one(con.execute("SELECT RuleSet, Enabled, RuleNum FROM RoutingItem WHERE Remarks=?",
                                  (rule_name,)), "规则集不存在或同名")
        require(routing["Enabled"] == 1, "规则集未启用")
        rows = decode(routing["RuleSet"])
        require(len(rows) == routing["RuleNum"], "规则数量与 GUI 不符，请保存后重试")
        if clipboard is not None:
            require(normalize(rows) == normalize(clipboard), "导出与已保存的 GUI 规则不一致，请全选并核对顺序")
        profiles = {}
        for role, name in names.items():
            profiles[role] = dict(one(con.execute(
                "SELECT IndexId,Remarks,ConfigType,Address,Port,Password,Sni,AllowInsecure,CertSha,"
                "PublicKey,ShortId,ProtoExtra,Finalmask FROM ProfileItem WHERE Remarks=?", (name,)),
                role + " 节点缺失或重名"))
    return rows, profiles


def pin(tls):
    value = tls.get("pinnedPeerCertSha256", "").replace(":", "").lower()
    require(not tls.get("allowInsecure"), "禁止跳过 TLS 校验")
    if not value:
        cert = one(tls.get("certificates", []), "未找到唯一固定证书")
        require(cert.get("usage") == "verify" and tls.get("disableSystemRoot") is True, "证书信任范围不符")
        value = hashlib.sha256(ssl.PEM_cert_to_DER_cert("\n".join(cert["certificate"]))).hexdigest()
    require(re.fullmatch("[a-f0-9]{64}", value), "证书摘要无效")
    return value


def validate_node(ob, profile, role):
    st = ob["streamSettings"]
    s = ob["settings"]
    msg = role + " 备份与 GUI 节点身份或协议不符"
    require(profile["Address"] == s["address"] and profile["Port"] == s["port"], msg)
    require(type(s["port"]) is int and 0 < s["port"] <= 65535 and ipaddress.ip_address(s["address"]).version == 4, msg)
    require(not ob.get("proxySettings") and not st.get("sockopt", {}).get("dialerProxy"), "存在额外链式代理")
    require(not profile.get("Finalmask") and not st.get("finalmask", {}).get("udp")
            and "udphop" not in packed(ob).lower(), "固定节点已有掩码或跳跃")
    extra = decode(profile.get("ProtoExtra") or "{}")
    require(not (extra.get("Ports") or extra.get("ports")), "固定节点含跳跃端口")
    if role.endswith("hy"):
        require(profile["ConfigType"] == 7 and ob["protocol"] == st["network"] == "hysteria"
                and st["security"] == "tls" and s["version"] == 2, msg)
        tls = st["tlsSettings"]
        auth = st["hysteriaSettings"]["auth"]
        require(auth and profile["Password"] == auth and profile["Sni"] == tls["serverName"]
                and profile["Sni"] and str(profile["AllowInsecure"] or "").lower() in ("", "false", "0"), msg)
        value = pin(tls)
        if profile["CertSha"]:
            require(value == profile["CertSha"].lower().replace(":", ""), msg)
        return auth
    require(profile["ConfigType"] == 5 and ob["protocol"] == "vless" and st["security"] == "reality"
            and st.get("network") in ("raw", "tcp") and s["flow"] == "xtls-rprx-vision", msg)
    rs = st["realitySettings"]
    require(str(uuid.UUID(s["id"])) == profile["Password"].lower() and rs["serverName"] == profile["Sni"]
            and rs.get("password", rs.get("publicKey")) == profile["PublicKey"] and profile["PublicKey"]
            and rs["shortId"] == profile["ShortId"], msg)
    return s["id"]


def hopping(ob, ports):
    require(len(ports) in (3, 4, 5) and all(type(p) is int and 1024 <= p <= 65535 for p in ports)
            and len(set(ports)) == len(ports), "跳跃端口列表无效")
    out = deepcopy(ob)
    out["settings"]["port"] = ports[0]
    fm = out["streamSettings"].setdefault("finalmask", {})
    require(not fm.get("udp") and "udpHop" not in fm.get("quicParams", {}), "已有 UDP 掩码")
    fm["udp"] = [{"type": "udphop", "settings": {
        "mode": "intervalLocal,intervalRemote", "interval": 5,
        "remotePorts": ",".join(map(str, ports))}}]
    return out


def clean_rule(r):
    return {k: v for k, v in r.items() if v not in (None, "", [])}


def generate(base, donors, rows, profiles, hops=None):
    require(set(profiles) == set(ROLES) == set(donors), "缺少固定节点")
    ids = [validate_node(donors[k], profiles[k], k) for k in ROLES]
    require(len(set(ids)) == 4 and len({p["Address"] for p in profiles.values()}) == 1, "身份复用或入口不一致")
    require(len({p["Remarks"] for p in profiles.values()}) == 4, "节点名称重复")
    aliases = {k: k for k in ("proxy", "block", "direct")}
    dynamic = {}
    for k, p in profiles.items():
        require(p["Remarks"] not in aliases and p["Remarks"] not in ("HOME", "dns"), "节点名冲突")
        target = "HOME" if k.startswith("home") else "proxy"
        aliases[p["Remarks"]] = target
        dynamic[str(p["IndexId"]) + "-proxy-" + p["Remarks"]] = (target, k)
    source = base["outbounds"]
    require(source[0]["tag"] == "proxy" and source[0] == donors["lc-hy"], "基准应为普通 HY2")
    require(not (base.get("observatory") or base.get("burstObservatory") or base["routing"].get("balancers")),
            "不支持自动探测或均衡器")
    require(len({o["tag"] for o in source}) == len(source), "运行出站重名")
    static = []
    mapped = {}
    for ob in source:
        t = ob["tag"]
        if t in dynamic:
            target, k = dynamic[t]
            validate_node(ob, profiles[k], k)
            mapped[t] = target
        else:
            require(t in BUILTINS and ob["protocol"] == BUILTINS[t], "未知出站或节点已改名")
            if t != "proxy":
                static.append(ob)
    require({"direct", "block"} <= {o["tag"] for o in static}, "缺少直连或阻断出站")
    ins = {i.get("tag") for i in base["inbounds"] if i.get("tag")}
    ins |= {x.get("tag") for x in base.get("dns", {}).get("servers", []) if isinstance(x, dict)}
    ins.add(base.get("dns", {}).get("tag"))
    compiled = compile_rules(rows, aliases, ins)
    rules = []
    for orig in base["routing"]["rules"]:
        r = clean_rule(orig)
        tag = r["outboundTag"]
        require(tag in mapped or tag in BUILTINS, "原路由有未知标签")
        r["outboundTag"] = mapped.get(tag, tag)
        rules.append(r)
    size = len(compiled)
    start = one((i for i in range(len(rules)) if rules[i:i + size] == compiled),
                "GUI 规则和基准配置不匹配。请核实导出顺序、活动节点、DNS 与另存时间")
    valid = {o["tag"] for o in static} | {"proxy", "HOME"}
    require(all(r["outboundTag"] in valid for r in rules), "出站不存在")
    for r in rules[:start] + rules[start + size:]:
        tag = r["outboundTag"]
        from_dns = r.get("inboundTag") and all(t == "dns-module" or t.startswith("direct-dns") for t in r["inboundTag"])
        require(tag in ("dns", "block") or (tag != "HOME" and from_dns)
                or (tag == "direct" and r.get("process") and not r.get("domain") and not r.get("ip")),
                "发现无法确认的额外路由，请核对原生配置")
    outputs = {}
    modes = {"HY2": "hy", "VLESS": "vl"}
    if hops is not None:
        require(set(hops) == {"lc", "home"} and not set(hops["lc"]) & set(hops["home"]), "跳跃组有重叠")
        require(not {p["Port"] for p in profiles.values()} & set(hops["lc"] + hops["home"]), "与固定入口冲突")
        modes["HY2-hop"] = "hy"
    for mode, proto in modes.items():
        config = deepcopy(base)
        config["routing"]["rules"] = deepcopy(base["routing"]["rules"][:start] + compiled
                                                + base["routing"]["rules"][start + size:])
        pair = []
        for group, tag in (("lc", "proxy"), ("home", "HOME")):
            node = deepcopy(donors[group + "-" + proto])
            node["tag"] = tag
            pair.append(hopping(node, hops[group]) if mode == "HY2-hop" else node)
        config["outbounds"] = pair + deepcopy(static)
        text = packed(config)
        require(not any(tag in text for tag in mapped), "其他配置仍引用动态标签")
        require(not any(ids[i] in text for i, k in enumerate(ROLES) if not k.endswith(proto)), "控制面引用其他协议")
        outputs[mode] = config
    return outputs
