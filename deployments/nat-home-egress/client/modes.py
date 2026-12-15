"""Compile v2rayN GUI rules against a verified native Xray snapshot. No network I/O."""
import base64
from copy import deepcopy
import hashlib
import hmac
import ipaddress
import json
import re
import ssl
import uuid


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


ROLES = ("lc-hy", "home-hy", "lc-vl", "home-vl", "lc-hop", "home-hop")
LABEL = dict(zip(ROLES, ("普通固定 HY2", "家宽固定 HY2", "普通固定 VLESS", "家宽固定 VLESS",
                         "普通跳跃 HY2", "家宽跳跃 HY2")))
MODES = {"HY2": "hy", "VLESS": "vl", "HY2-hop": "hop"}
TARGETS = {"LC": "ipv4.icanhazip.com", "HOME": "api.ipify.org"}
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


def pem_digest(pem):
    require(pem.count("BEGIN CERTIFICATE") == 1, "只支持单张已核实的服务端证书")
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem.strip())).hexdigest()


def pin(tls):
    require(not tls.get("allowInsecure"), "禁止跳过 TLS 校验")
    value = (tls.get("pinnedPeerCertSha256") or "").replace(":", "").lower()
    if not value:
        cert = one(tls.get("certificates", []), "缺少固定证书，请检查原节点")
        require(cert.get("usage") == "verify" and tls.get("disableSystemRoot") is True, "证书信任范围不符")
        return pem_digest("\n".join(cert["certificate"]))
    require(re.fullmatch("[a-f0-9]{64}", value) and not tls.get("certificates"), "证书固定方式不唯一或格式错误")
    return value


def dynamic(profile):
    return f"{profile['IndexId']}-proxy-{profile['Remarks']}"


def anchor(role):
    return "full:p3-" + role + ".invalid"


def role_rules(rows, profiles):
    aliases = {k: k for k in ("proxy", "block", "direct")}
    for role, p in profiles.items():
        aliases[p["Remarks"]] = "HOME" if role.startswith("home") else "proxy"
    reserved = {anchor(role): profiles[role]["Remarks"] for role in ROLES[1:]}
    jumps = {profiles[r]["Remarks"] for r in ROLES[-2:]}
    real_home = False
    for i, r in enumerate(normalize(rows), 1):
        tag = r.get("outboundTag")
        domains = r.get("domain", [])
        if set(domains) & reserved.keys():
            require(len(domains) == 1 and reserved.get(domains[0]) == tag and r.get("ruleType") == 1
                    and not any(r.get(k) for k in ("ip", "process", "protocol", "inboundTag", "network", "port")),
                    f"第 {i} 条取参规则已改变，请恢复向导生成的规则")
        else:
            require(tag not in jumps, f"第 {i} 条点名了跳跃节点。只支持用固定节点表示出口")
            if r["enabled"] and aliases.get(tag) == "HOME" and r.get("ruleType") != 2:
                real_home = True
    require(real_home, "主本需要至少一条实际的家宽分流规则，取参规则不计入")
    return aliases


def hop_ports(fm):
    require(set(fm) <= {"quicParams", "udp"}, "跳跃节点含额外掩码")
    mask = one(fm.get("udp", []), "必须有一个生效的 UDP 跳跃掩码")
    require(set(mask) == {"type", "settings"} and mask["type"] == "udphop", "跳跃掩码类型错误")
    cfg = mask["settings"]
    require(set(cfg) == {"mode", "interval", "remotePorts"}
            and cfg["mode"] == "intervalLocal,intervalRemote", "跳跃模式或地址范围已改变")
    value = cfg["interval"]
    require(type(value) in (int, str) and re.fullmatch(r"[0-9]+(?:-[0-9]+)?", str(value)), "跳跃间隔格式错误")
    bounds = list(map(int, str(value).split("-")))
    require(5 <= bounds[0] <= bounds[-1] <= 2147483647, "跳跃间隔至少 5 秒，范围须递增")
    require(re.fullmatch(r"\d{1,5}(,\d{1,5}){3}", cfg["remotePorts"]), "保留每组四个独立的原跳跃端口")
    ports = sorted(map(int, cfg["remotePorts"].split(",")))
    require(len(set(ports)) == 4 and 1024 <= ports[0] and ports[-1] <= 65535, "跳跃端口重复或无效")
    return ports


def validate_node(ob, profile, role, defaults=None):
    st, s = ob["streamSettings"], ob["settings"]
    msg = LABEL[role] + " 与原生配置不符。请保存节点并等待 v2rayN 重新生成配置"
    require(profile["Address"] == s["address"] and profile["Port"] == s["port"], msg)
    require(type(s["port"]) is int and 0 < s["port"] <= 65535 and ipaddress.ip_address(s["address"]).version == 4, msg)
    require(not ob.get("proxySettings") and not st.get("sockopt", {}).get("dialerProxy"), "存在额外链式代理")
    extra = {k.lower(): v for k, v in decode(profile.get("ProtoExtra") or "{}").items()}
    require(not extra.get("ports") and not extra.get("hy2realmurl") and not extra.get("salamanderpass"),
            LABEL[role] + " 有额外跳跃端口或掩码。请核对原节点")
    fm = st.get("finalmask") or {}
    require("udphop" not in {k.lower() for k in fm.get("quicParams", {})}, "旧式跳跃字段不支持，请核对 Finalmask")
    require(profile.get("StreamSecurity") == st["security"] and profile.get("CoreType") in (None, 2), msg)
    if profile.get("Fingerprint"):
        require(st.get(st["security"] + "Settings", {}).get("fingerprint") == profile["Fingerprint"], msg)
    if role.endswith("vl"):
        require(not fm and not profile["Finalmask"] and profile["ConfigType"] == 5
                and ob["protocol"] == "vless" and st["security"] == "reality"
                and st.get("network") in ("raw", "tcp") and profile["Network"] in (None, "", "raw", "tcp")
                and s["flow"] == extra.get("flow") == "xtls-rprx-vision"
                and s["encryption"] == extra.get("vlessencryption") == "none", msg)
        rs = st["realitySettings"]
        require(str(uuid.UUID(s["id"])) == profile["Password"].lower() and rs["serverName"] == profile["Sni"]
                and rs.get("password", rs.get("publicKey")) == profile["PublicKey"] and profile["PublicKey"]
                and rs["shortId"] == profile["ShortId"] and (rs.get("spiderX") or "") == (profile["SpiderX"] or "")
                and bool(ob.get("mux", {}).get("enabled")) == bool(profile["MuxEnabled"]), msg)
        return s["id"].lower()
    require(profile["ConfigType"] == 7 and ob["protocol"] == st["network"] == "hysteria"
            and st["security"] == "tls" and s["version"] == st["hysteriaSettings"]["version"] == 2, msg)
    tls = st["tlsSettings"]
    auth = st["hysteriaSettings"]["auth"]
    require(auth and profile["Password"] == auth and profile["Sni"] == tls["serverName"]
            and profile["Sni"] and str(profile["AllowInsecure"] or "").lower() in ("", "false", "0"), msg)
    value = pin(tls)
    if profile["Cert"]:
        require(tls.get("certificates") and value == pem_digest(profile["Cert"]), msg)
    if profile["CertSha"] or not profile["Cert"]:
        require(value == (profile["CertSha"] or "").lower().replace(":", ""), msg)
    for key, attr in (("EchConfigList", "echConfigList"), ("VerifyPeerCertByName", "verifyPeerCertByName")):
        require((tls.get(attr) or "") == (profile[key] or ""), msg)
    require((tls.get("alpn") or []) == [a.strip() for a in (profile["Alpn"] or "").split(",") if a.strip()], msg)
    if profile["Finalmask"]:
        require(packed(fm) == packed(decode(profile["Finalmask"])), LABEL[role] + " 的 Finalmask 尚未同步到原生配置")
    else:
        require(not role.endswith("hop"), "跳跃节点必须有原始 Finalmask")
        q = {}
        for key in ("up", "down"):
            n = extra.get(key + "mbps")
            if n is None or n < 0:
                n = (defaults or {}).get(key + "mbps", 0)
            if n > 0:
                q["brutal" + key.title()] = str(n) + "mbps"
        q["congestion"] = "brutal" if q else "bbr"
        require(fm.get("quicParams") == q, LABEL[role] + " 的带宽或拥塞参数与原生配置不符")
    if role.endswith("hop"):
        require(s["port"] in hop_ports(fm), "主端口不属于该跳跃组")
    else:
        require(not fm.get("udp") and set(fm) <= {"quicParams", "udp"}
                and "udphop" not in packed(ob).lower(), "固定节点含跳跃或额外掩码")
    return auth


def binding(donors):
    """Private deployment commitment. The GUI only compares it with an independent user input."""
    material, taken = [], {node["settings"]["port"] for k, node in donors.items() if not k.endswith("hop")}
    for group in ("lc", "home"):
        fixed, hop = (donors[group + s] for s in ("-hy", "-hop"))
        st = fixed["streamSettings"]
        tls = st["tlsSettings"]
        jumped = hop["streamSettings"]
        ports = hop_ports(jumped["finalmask"])
        require(taken.isdisjoint(ports), "跳跃组与另一组或固定端口冲突")
        taken.update(ports)
        require(fixed["settings"]["address"] == hop["settings"]["address"]
                and tls["serverName"] == jumped["tlsSettings"]["serverName"]
                and pin(tls) == pin(jumped["tlsSettings"])
                and st["hysteriaSettings"]["auth"] == jumped["hysteriaSettings"]["auth"],
                "跳跃节点与同组固定节点的身份、地址或证书不一致")
        vl = donors[group + "-vl"]
        rs = vl["streamSettings"]["realitySettings"]
        material.append([group, fixed["settings"]["address"], fixed["settings"]["port"],
                         tls["serverName"], st["hysteriaSettings"]["auth"], pin(tls), ports, hop["settings"]["port"],
                         vl["settings"]["address"], vl["settings"]["port"], vl["settings"]["id"].lower(),
                         rs["serverName"], rs.get("password", rs.get("publicKey")), rs["shortId"]])
    return base64.urlsafe_b64encode(hashlib.sha256(packed(material).encode()).digest()).decode().rstrip("=")


def clean_rule(r):
    return {k: v for k, v in r.items() if v not in (None, "", [])}


def generate(base, rows, profiles, code, defaults=None):
    require(set(profiles) == set(ROLES), "需要六个独立原生节点")
    require(len({p["Address"] for p in profiles.values()}) == 1, "六条线路入口地址不一致")
    require(len({p["Remarks"] for p in profiles.values()} | set(BUILTINS) | {"HOME"}) == len(ROLES) + len(BUILTINS) + 1,
            "节点备注重复或与保留标签冲突")
    aliases = role_rules(rows, profiles)
    names = {dynamic(p): role for role, p in profiles.items()}
    source = base["outbounds"]
    require(source[0]["tag"] == "proxy" and source[0]["protocol"] == "hysteria",
            "请先在 v2rayN 选择普通固定 HY2 和主本，等待启动完成")
    require(not (base.get("observatory") or base.get("burstObservatory") or base["routing"].get("balancers")),
            "不支持自动探测或均衡器")
    require(len({o["tag"] for o in source}) == len(source), "运行出站重名")
    donors, static = {"lc-hy": source[0]}, []
    for ob in source[1:]:
        tag = ob["tag"]
        if tag in names:
            role = names[tag]
            if role in donors:
                require(dict(ob, tag="proxy") == donors[role], "普通固定节点有两个不同的有效配置")
            donors[role] = ob
        else:
            require(tag in BUILTINS and ob["protocol"] == BUILTINS[tag], "未知出站或节点已改名")
            static.append(ob)
    missing = [LABEL[k] for k in ROLES if k not in donors]
    require(not missing, "缺少原生出站 " + "、".join(missing) + "。请从向导追加取参规则并重新加载主本")
    ids = {k: validate_node(donors[k], profiles[k], k, defaults) for k in ROLES}
    require(len(set(ids.values())) == 4, "固定节点身份复用或分组有误")
    require(re.fullmatch(r"[A-Za-z0-9_-]{43}", code) and hmac.compare_digest(binding(donors), code),
            "部署校验码不符，请核对六个节点的角色、身份、证书与端口范围。换证后需新校验码")
    require({"direct", "block"} <= {o["tag"] for o in static}, "缺少直连或阻断出站")
    ins = {i.get("tag") for i in base["inbounds"] if i.get("tag")}
    ins |= {x.get("tag") for x in base.get("dns", {}).get("servers", []) if isinstance(x, dict)}
    ins.add(base.get("dns", {}).get("tag"))
    # Match the exact native target before mapping, including references that would collapse to proxy.
    native = {p["Remarks"]: dynamic(p) for p in profiles.values()}
    compiled = compile_rules(rows, aliases, ins)
    native_tags = []
    for r in normalize(rows):
        if r["enabled"] and r.get("ruleType") != 2:
            tag = r["outboundTag"]
            native_tags.extend([native.get(tag, tag)] * max(1, sum(bool(r.get(k)) for k in ("domain", "ip", "process"))))
    expected = [dict(r, outboundTag=t) for r, t in zip(compiled, native_tags, strict=True)]
    rules = [clean_rule(r) for r in base["routing"]["rules"]]
    size = len(expected)
    start = one((i for i in range(len(rules)) if rules[i:i + size] == expected),
                "主本和原生配置规则不符。请核对顺序、具名出站、DNS，等待 v2rayN 更新")
    valid = {o["tag"] for o in static} | {"proxy"}
    for r in rules[:start] + rules[start + size:]:
        tag = r["outboundTag"]
        from_dns = r.get("inboundTag") and all(t == "dns-module" or t.startswith("direct-dns") for t in r["inboundTag"])
        require(tag in valid and (tag in ("dns", "block") or from_dns
                or (tag == "direct" and r.get("process") and not r.get("domain") and not r.get("ip"))),
                "发现无法确认的额外路由，请核对原生配置")
    outputs = {}
    for mode, proto in MODES.items():
        config = deepcopy(base)
        config["routing"]["rules"][start:start + size] = deepcopy(compiled)
        pair = [dict(deepcopy(donors[group + "-" + proto]), tag=tag)
                for group, tag in (("lc", "proxy"), ("home", "HOME"))]
        config["outbounds"] = pair + deepcopy(static)
        text = packed(config)
        require(not any(tag in text for tag in names), "其他配置仍引用动态标签")
        unused = {v for k, v in ids.items() if k.endswith("vl") != (proto == "vl")}
        require(not any(v in text.lower() if proto != "vl" else v in text for v in unused), "控制面引用其他协议")
        require(mode == "HY2-hop" or "udphop" not in text.lower(), "固定配置仍引用跳跃")
        outputs[mode] = config
    return outputs
