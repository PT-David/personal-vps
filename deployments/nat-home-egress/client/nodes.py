"""Explicit protocol adapters, stable source IDs and local review of trust changes."""

import base64
import ipaddress
import re
import ssl
import uuid
from copy import deepcopy
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

import sources
from common import decode, digest, one, packed, require, unique
from policy import EXITS


def fields(data, allowed, stage):
    require(
        isinstance(data, dict) and not set(data).difference(allowed.split()),
        stage + "存在未适配字段，无法无损转换，请保留原节点",
    )


def host(value):
    try:
        ipaddress.ip_address(value)
    except ValueError:
        require(
            re.fullmatch(r"(?=.{1,253}$)(?:[A-Za-z0-9-]+\.)+[A-Za-z0-9-]+", value),
            "入口必须是独立 IP 或 ASCII 主机名，不能含路径或端口",
        )
    return value


def mask_kind(fm, port):
    fields(fm, "udp quicParams", "Finalmask ")
    q = fm.get("quicParams", {})
    fields(
        q,
        "congestion bbrProfile brutalUp brutalDown brutalDisableLossCompensation "
        "initStreamReceiveWindow maxStreamReceiveWindow initConnectionReceiveWindow "
        "maxConnectionReceiveWindow maxIdleTimeout keepAlivePeriod disablePathMTUDiscovery",
        "QUIC ",
    )
    require(q.get("congestion", "bbr") in ("bbr", "brutal", "reno", "cubic"), "未适配的拥塞算法")
    if not fm.get("udp"):
        return "HY2"
    obj = one(fm["udp"], "目前只支持单个 udphop，不能叠加其他掩码")
    fields(obj, "type settings", "UDP 掩码")
    cfg = obj["settings"]
    fields(cfg, "mode interval remotePorts", "跳跃设置")
    require(
        obj["type"] == "udphop" and cfg["mode"] == "intervalLocal,intervalRemote",
        "跳跃模式缺少双向定时切换，拒绝当作有效跳跃",
    )
    require(re.fullmatch(r"\d{1,9}(-\d{1,9})?", str(cfg["interval"])), "跳跃间隔格式无效")
    span = list(map(int, str(cfg["interval"]).split("-")))
    require(5 <= span[0] <= span[-1], "跳跃间隔至少 5 秒")
    ports = cfg["remotePorts"]
    require(
        isinstance(ports, str) and re.fullmatch(r"\d{1,5}(,\d{1,5})+", ports),
        "仅支持逐一列明的跳跃端口，请核实 Finalmask",
    )
    ports = list(map(int, ports.split(",")))
    require(
        port in ports and len(set(ports)) == len(ports) and 0 < min(ports) <= max(ports) <= 65535,
        "跳跃入口、范围或重复值不符",
    )
    return "HY2-hop"


def inspect(ob):
    fields(ob, "protocol settings streamSettings tag mux", "出站")
    s, st = ob["settings"], ob["streamSettings"]
    host(s["address"])
    require(type(s["port"]) is int and 1 <= s["port"] <= 65535, "入口端口无效")
    mux = ob.get("mux", {})
    fields(mux, "enabled concurrency xudpConcurrency xudpProxyUDP443", "MUX ")
    if ob["protocol"] == "vless":
        fields(s, "address port id flow encryption email level", "VLESS ")
        fields(st, "network security realitySettings", "VLESS 传输")
        rs = st["realitySettings"]
        fields(
            rs, "serverName publicKey password shortId fingerprint spiderX mldsa65Verify show", "REALITY "
        )
        require(
            st["network"] in ("tcp", "raw")
            and st["security"] == "reality"
            and s["flow"] == "xtls-rprx-vision"
            and s["encryption"] == "none",
            "仅支持 VLESS RAW / REALITY / Vision",
        )
        require(str(uuid.UUID(s["id"])) == s["id"].lower(), "VLESS 身份无效")
        key = rs.get("publicKey") or rs.get("password")
        require(
            not (rs.get("publicKey") and rs.get("password"))
            and key
            and re.fullmatch(r"[A-Za-z0-9_-]{43}", key)
            and len(base64.urlsafe_b64decode(key + "=")) == 32
            and re.fullmatch(r"(?:[a-fA-F0-9]{2}){0,8}", rs["shortId"])
            and rs.get("serverName")
            and rs.get("fingerprint")
            and not rs.get("show"),
            "REALITY 公钥、短 ID、伪装域名或指纹缺失",
        )
        return "VLESS", [s["id"], st["security"], rs]
    require(
        ob["protocol"] == "hysteria" and st["security"] == "tls" and st["network"] == "hysteria",
        "仅支持 HY2 TLS 或 VLESS REALITY",
    )
    fields(s, "address port version", "HY2 ")
    fields(st, "network security tlsSettings hysteriaSettings finalmask", "HY2 传输")
    h, tls = st["hysteriaSettings"], st["tlsSettings"]
    fields(h, "auth version", "HY2 身份")
    require(
        h["auth"] and s["version"] == h["version"] == 2 and not mux.get("enabled"),
        "HY2 版本、认证或 MUX 无效",
    )
    fields(
        tls,
        "serverName pinnedPeerCertSha256 certificates disableSystemRoot alpn fingerprint "
        "verifyPeerCertByName allowInsecure",
        "TLS ",
    )
    require(not tls.get("allowInsecure") and tls.get("serverName"), "禁止跳过 TLS 或缺失 SNI")
    if tls.get("certificates"):
        cert = one(tls["certificates"], "仅支持唯一受限证书")
        fields(cert, "usage certificate", "证书")
        require(
            cert["usage"] == "verify"
            and tls.get("disableSystemRoot") is True
            and not tls.get("pinnedPeerCertSha256"),
            "证书信任范围不明确",
        )
        pem = "\n".join(cert["certificate"]).strip()
        require(pem.count("BEGIN CERTIFICATE") == 1 and ssl.PEM_cert_to_DER_cert(pem), "固定证书内容错误")
    else:
        require(
            re.fullmatch("[a-fA-F0-9]{64}", (tls.get("pinnedPeerCertSha256") or "").replace(":", "")),
            "缺少唯一有效的证书 SHA-256 固定值，禁止放宽验证",
        )
    return mask_kind(st.get("finalmask", {}), s["port"]), [h["auth"], tls]


def from_profile(p, app):
    """Adapt v2rayN 7.25.6 ProfileItem, including the final override after FillBoundStreamSettings."""
    require(
        p.get("CoreType") in (None, 2) and p.get("ConfigVersion", 4) == 4, "需要 7.25.6 的 Xray 原生节点结构"
    )
    require(str(p.get("AllowInsecure") or "").lower() in ("", "false", "0"), "跳过证书验证的节点不可用")
    require(
        not (p.get("EchConfigList") or p.get("PreSocksPort") or p.get("Ports")),
        "暂未适配 ECH、前置代理或旧端口跳跃字段",
    )
    extra = {k.lower(): v for k, v in decode(p.get("ProtoExtra") or "{}").items() if v not in (None, "")}
    tx = {
        k.lower(): v
        for k, v in decode(p.get("TransportExtra") or "{}").items()
        if v not in (None, "", "none")
    }
    require(not tx and p.get("Network") in (None, "", "raw", "tcp", "hysteria"), "传输层附加字段不受支持")
    s = dict(address=p["Address"], port=p["Port"])
    fp = p.get("Fingerprint") or app["CoreBasicItem"].get("DefFingerprint")
    if p["ConfigType"] == 5:
        fields(extra, "flow vlessencryption", "VLESS 参数")
        require(
            p["StreamSecurity"] == "reality" and not p.get("Finalmask") and p.get("Network") != "hysteria",
            "VLESS 仅支持无掩码 REALITY",
        )
        rs = dict(
            serverName=p["Sni"],
            fingerprint=fp,
            publicKey=p["PublicKey"],
            shortId=p["ShortId"] or "",
            show=False,
        )
        for key in ("SpiderX", "Mldsa65Verify"):
            if p.get(key):
                rs[key[0].lower() + key[1:]] = p[key]
        s.update(
            id=p["Password"], flow=extra.get("flow"), encryption=extra.get("vlessencryption"), email="t@t.tt"
        )
        mux = dict(enabled=False, concurrency=-1)
        if p.get("MuxEnabled"):
            defaults = app["Mux4RayItem"]
            mux.update(
                enabled=True,
                xudpConcurrency=defaults["XudpConcurrency"],
                xudpProxyUDP443=defaults["XudpProxyUDP443"],
            )
        result = dict(
            protocol="vless",
            settings=s,
            streamSettings=dict(network="raw", security="reality", realitySettings=rs),
            mux=mux,
        )
    else:
        require(
            p["ConfigType"] == 7 and p["StreamSecurity"] == "tls" and not p.get("MuxEnabled"),
            "HY2 需要 TLS 且不能启用流复用",
        )
        fields(extra, "upmbps downmbps hopinterval", "HY2 参数（端口范围请使用 Finalmask）")
        tls = dict(serverName=p["Sni"])
        if fp:
            tls["fingerprint"] = fp
        if p.get("Alpn"):
            tls["alpn"] = [v.strip() for v in p["Alpn"].split(",")]
        if p.get("VerifyPeerCertByName"):
            tls["verifyPeerCertByName"] = p["VerifyPeerCertByName"]
        if p.get("Cert"):
            require(not p.get("CertSha"), "同时存在 PEM 和 pin，请先独立核对有效信任材料")
            tls.update(
                disableSystemRoot=True,
                certificates=[dict(usage="verify", certificate=p["Cert"].strip().splitlines())],
            )
        else:
            tls["pinnedPeerCertSha256"] = p.get("CertSha") or ""
        if p.get("Finalmask"):
            fm = decode(p["Finalmask"])
        else:
            q = {}
            for key in ("Up", "Down"):
                n = extra.get(key.lower() + "mbps", -1)
                if n < 0:
                    n = app["HysteriaItem"][key + "Mbps"]
                if n > 0:
                    q["brutal" + key] = str(n) + "mbps"
            q["congestion"] = "brutal" if q else "bbr"
            fm = dict(quicParams=q, udp=[])
        s.update(version=2)
        result = dict(
            protocol="hysteria",
            settings=s,
            mux=dict(enabled=False),
            streamSettings=dict(
                network="hysteria",
                security="tls",
                tlsSettings=tls,
                hysteriaSettings=dict(version=2, auth=p["Password"]),
                finalmask=fm,
            ),
        )
    inspect(result)
    return result


def from_text(text, app):
    text = text.strip()
    if text.startswith("{"):
        data = decode(text)
        if "outbounds" in data:
            data = one(
                (o for o in data["outbounds"] if o.get("tag") == "proxy"), "请提供单个出站或唯一 proxy 出站"
            )
        inspect(data)
        data.pop("tag", None)
        return data
    url = urlsplit(text)
    require(
        url.scheme in ("hy2", "hysteria2", "vless")
        and url.username
        and not url.password
        and url.hostname
        and url.port
        and url.path in ("", "/"),
        "仅支持一条有完整入口的 HY2/VLESS 链接",
    )
    q = unique(parse_qsl(url.query, strict_parsing=True, keep_blank_values=True))
    require(
        q.get("allowInsecure", "0") in ("0", "false") and q.get("insecure", "0") == "0", "链接跳过 TLS 校验"
    )
    common = dict(
        Address=url.hostname,
        Port=url.port,
        Password=unquote(url.username),
        StreamSecurity=q.get("security"),
        Sni=q.get("sni"),
        Fingerprint=q.get("fp"),
    )
    if url.scheme == "vless":
        fields(
            q, "sni security fp pbk sid spx pqv type headerType encryption flow allowInsecure", "VLESS 链接"
        )
        require(q.get("headerType", "none") == "none", "不支持附加伪装")
        common.update(
            ConfigType=5,
            Network=q.get("type"),
            PublicKey=q.get("pbk"),
            ShortId=q.get("sid"),
            SpiderX=q.get("spx"),
            Mldsa65Verify=q.get("pqv"),
            ProtoExtra=packed(dict(Flow=q.get("flow"), VlessEncryption=q.get("encryption"))),
        )
    else:
        fields(q, "security sni pcs pinSHA256 fm allowInsecure insecure alpn fp", "HY2 链接")
        require(
            q.get("pcs") == q.get("pinSHA256") or not (q.get("pcs") and q.get("pinSHA256")),
            "链接包含不同的 pin",
        )
        common.update(
            ConfigType=7,
            StreamSecurity=q.get("security", "tls"),
            CertSha=q.get("pcs") or q.get("pinSHA256"),
            Alpn=q.get("alpn"),
            Finalmask=q.get("fm"),
        )
    return from_profile(common, app)


def candidate(ob, group, alias, source=None):
    kind, identity = inspect(ob)
    require(group in EXITS and alias.strip(), "请选择出口并填写本地别名")
    return dict(
        alias=alias.strip(),
        kind=kind,
        exit=group,
        source=source,
        outbound=deepcopy(ob),
        identity=digest(identity),
    )


def changes(a, b):
    if not a:
        return ["首次信任", "出口归属"]
    diff = []
    if a["exit"] != b["exit"]:
        diff.append("出口归属")
    if a["identity"] != b["identity"]:
        diff.append("认证或证书 / REALITY")
    if a["source"] != b["source"]:
        diff.append("来源标识")
    if a["kind"] != b["kind"]:
        diff.append("协议或跳跃")
    if a["outbound"]["settings"]["address"] != b["outbound"]["settings"]["address"]:
        diff.append("入口地址")
    if a["outbound"] != b["outbound"]:
        diff.append("端口或出站参数")
    return diff


def put(p, entry, nid=None, confirmed=False):
    old = p["nodes"].get(nid)
    require(not nid or old, "节点已删除")
    if old and old["exit"] != entry["exit"]:
        require(
            all(nid not in m["selected"].values() for m in p["modes"].values()),
            "切换节点分组前先解除组合引用",
        )
    for k, n in p["nodes"].items():
        if k != nid:
            require(not entry["source"] or n["source"] != entry["source"], "源节点已导入，请选择刷新或替换")
            require(n["alias"].casefold() != entry["alias"].casefold(), "本地别名重复，请指定不同别名")
            require(
                n["exit"] == entry["exit"] or n["identity"] != entry["identity"],
                "两个出口使用相同身份，请核对分组",
            )
    require(not changes(old, entry) or confirmed, "需在本地确认变更，来源自报值不能证明真实身份")
    nid = nid or uuid.uuid4().hex
    p["nodes"][nid] = entry
    p["trust"][nid] = digest([entry["identity"], entry["exit"], entry["source"], entry["outbound"]])
    return nid


def resolve(p, ids):
    root = Path(p["location"]["data"])
    app = sources.app_settings(root)
    entries = {i: p["nodes"].get(i) for i in ids}
    require(all(entries.values()), "组合引用缺失，请重新选择节点")
    raw = sources.profiles(root, {n["source"] for n in entries.values() if n["source"]})
    for i, n in entries.items():
        ob = from_profile(raw[n["source"]], app) if n["source"] else n["outbound"]
        fresh = candidate(ob, n["exit"], n["alias"], n["source"])
        diff = changes(n, fresh)
        require(not diff, "源节点已变化（" + "、".join(diff) + "），请刷新并核对")
        require(
            p["trust"].get(i) == digest([fresh["identity"], n["exit"], n["source"], ob]),
            "节点未确认，请在本地重新核实身份和归属",
        )
    return {i: deepcopy(n["outbound"]) for i, n in entries.items()}
