"""Explicit protocol adapters, stable source IDs and local review of trust changes."""

import base64
import hashlib
import ipaddress
import re
import ssl
import uuid
from copy import deepcopy
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

import sources
import hy2_core
from common import Refused, decode, digest, one, packed, require, unique
import egress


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


def _transport(row):
    raw = row.get("TransportExtra")
    if raw in (None, ""):
        return {}
    try:
        extra = decode(raw)
    except (TypeError, ValueError, RecursionError):
        raise Refused("TransportExtra 格式无效，请核对原节点的传输设置") from None
    require(isinstance(extra, dict), "TransportExtra 格式无效")
    return extra


def check_adapter(location, rows):
    """An inactive HY2 option is meaningful only in the pinned Xray adapter."""
    for row in rows:
        if row.get("ConfigType") != 7:
            continue
        extra = _transport(row)
        if row.get("CoreType") is None or any(
            k.lower() in ("grpcmode", "xhttpmode") and v not in (None, "") for k, v in extra.items()
        ):
            require(location, "请先定位 v2rayN，核对 HY2 适用的程序版本")
            sources.check_version(location)
            return True
    return False


def from_profile(p, app, *, evidence=None):
    """Adapt v2rayN 7.25.6 ProfileItem, including the final override after FillBoundStreamSettings."""
    require(type(p.get("ConfigType")) is int, "节点协议缺失或格式无效，请核对节点库")
    transport = _transport(p)
    if p["ConfigType"] == 7:
        decision = hy2_core.assess(p, app, transport)
        if evidence is not None:
            evidence.append(decision)
        decision.check()
    else:
        require(
            p.get("CoreType") in (None, 2) and p.get("ConfigVersion", 4) == 4,
            "需要 7.25.6 的 Xray 原生节点结构",
        )
    require(str(p.get("AllowInsecure") or "").lower() in ("", "false", "0"), "跳过证书验证的节点不可用")
    require(
        not (p.get("EchConfigList") or p.get("PreSocksPort") or p.get("Ports")),
        "暂未适配 ECH、前置代理或旧端口跳跃字段",
    )
    try:
        proto = decode(p.get("ProtoExtra") or "{}")
        require(isinstance(proto, dict), "节点附加设置格式异常")
        extra = unique((k.lower(), v) for k, v in proto.items())
    except (ValueError, TypeError, RecursionError):
        raise Refused("节点附加设置损坏或有重复字段，请核对原节点。详情　ProtoExtra") from None
    extra = {k: v for k, v in extra.items() if v not in (None, "")}
    if p["ConfigType"] == 7:
        hy2_core.remove_editor_defaults(extra, transport)
    require(
        p.get("Network") in (None, "", "raw", "tcp", "hysteria"), "Network 传输类型未适配，请在原节点核对"
    )
    # 7.25.6 V2rayOutboundService.FillBoundStreamSettings forces hysteria
    # before reading the transport switch. Only these string fields are inert.
    known = {
        "grpcmode": "GrpcMode",
        "xhttpmode": "XhttpMode",
        "rawheadertype": "RawHeaderType",
        "host": "Host",
        "path": "Path",
        "kcpmtu": "KcpMtu",
        "kcpheadertype": "KcpHeaderType",
        "xhttpextra": "XhttpExtra",
    }
    seen = set()
    for key, value in transport.items():
        field = key.lower()
        require(field not in seen, "TransportExtra 字段重复")
        seen.add(field)
        if value in (None, "") or (field == "rawheadertype" and value == "none"):
            continue
        if p["ConfigType"] == 7 and field in ("grpcmode", "xhttpmode"):
            require(
                isinstance(value, str),
                "HY2 传输选项类型异常，请核对原节点的传输设置。详情　TransportExtra."
                + known[field]
                + " 需要文本",
            )
            continue
        label = "TransportExtra." + known[field] if field in known else "TransportExtra 中的未知字段"
        raise Refused(label + " 未适配，已保留原节点。请核对传输设置")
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
            shortId=p.get("ShortId") or "",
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
                require(type(n) is int, "HY2 节点带宽值无效")
                if n < 0:
                    n = app["HysteriaItem"].get(key + "Mbps")
                    require(n is None or type(n) is int, "HY2 全局带宽值无效")
                if n and n > 0:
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


def checked_alias(value, ob):
    """Treat clipboard remarks as untrusted presentation text, never as a source identity."""
    if (
        not isinstance(value, str)
        or len(value) > 72
        or re.search(
            r"(?i)(://|[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]|[0-9a-f]{8}-[0-9a-f-]{27}|[0-9a-z_+=/-]{26,}|(?:\d{1,3}\.){3}\d{1,3})",
            value,
        )
    ):
        return ""
    secret = ob["settings"].get("id") or ob["streamSettings"].get("hysteriaSettings", {}).get("auth")
    if secret and secret in value:
        return ""
    return value.strip()


def inner_profile(url):
    require(
        url.netloc in ("vless", "hysteria2")
        and not url.query
        and not url.fragment
        and re.fullmatch("/[a-zA-Z0-9_-]+", url.path),
        "仅支持单个 VLESS 或 HY2 的 v2rayN 内部分享，不接受自定义文件或节点组",
    )
    data = url.path[1:]
    item = decode(base64.b64decode(data + "=" * (-len(data) % 4), altchars=b"-_", validate=True))
    fields(
        item,
        "IndexId ConfigType CoreType ConfigVersion PreSocksPort DisplayLog Remarks Address Port Password "
        "Network StreamSecurity AllowInsecure Sni Alpn Fingerprint PublicKey ShortId SpiderX Mldsa65Verify "
        "MuxEnabled Cert CertSha EchConfigList VerifyPeerCertByName Finalmask ProtoExtraObj TransportExtraObj "
        "AlterId",
        "内部分享",
    )
    require(
        item.get("ConfigVersion") == 4
        and item.get("ConfigType") == (5 if url.netloc == "vless" else 7)
        and not item.get("AlterId"),
        "内部分享的版本或协议不匹配",
    )
    for k in ("ProtoExtra", "TransportExtra"):
        extra = item.pop(k + "Obj", {})
        require(isinstance(extra, dict), "内部分享附加设置格式不符")
        item[k] = packed(extra)
    # InnerFmt.ToUriSingle omits nullable properties. Only a validated internal
    # share may turn an omitted property into inheritance, never a database row.
    item.setdefault("CoreType", None)
    # Never use an exported index as a local database key.
    item.pop("IndexId", None)
    return item


def pin_of(tls):
    if tls.get("certificates"):
        certificate = tls["certificates"][0]["certificate"]
        return hashlib.sha256(ssl.PEM_cert_to_DER_cert("\n".join(certificate))).hexdigest()
    return tls["pinnedPeerCertSha256"].replace(":", "").lower()


def standard(url, app, data, *, location=None):
    """7.25.6 standard HY2 omits Finalmask even for hopping. Never infer a fixed profile."""
    require(
        url.scheme in ("hy2", "hysteria2", "vless"),
        "无法识别分享格式。请在 v2rayN 选择一个原节点复制，或直接从节点库添加",
    )
    hy = url.scheme != "vless"
    require(
        url.username
        and url.password is None
        and url.hostname
        and url.path in ("", "/")
        and not url.netloc.endswith(":")
        and (url.port is not None or hy),
        "分享地址缺少认证、入口或必需端口，请重新复制",
    )
    # Hysteria2Fmt.Resolve uses the standard HTTPS service port only when absent.
    from http.client import HTTPS_PORT

    port = HTTPS_PORT if url.port is None else url.port
    require(port > 0, "分享端口无效")
    q = unique(parse_qsl(url.query, strict_parsing=True, keep_blank_values=True, errors="strict"))
    require(
        q.get("allowInsecure", "0") in ("0", "false") and q.get("insecure", "0") in ("0", "false"),
        "链接跳过 TLS 校验。请先核对证书，不能降低验证要求",
    )
    raw = dict(
        Address=url.hostname,
        Port=port,
        Password=unquote(url.username, errors="strict"),
        StreamSecurity=q.get("security"),
        Sni=q.get("sni"),
        Fingerprint=q.get("fp"),
    )
    if hy:
        fields(q, "security sni pcs pinSHA256 fm allowInsecure insecure alpn fp vcn", "HY2 链接")
        require(
            q.get("pcs") == q.get("pinSHA256") or not (q.get("pcs") and q.get("pinSHA256")),
            "链接含不同的证书固定值，请独立核实",
        )
        raw.update(
            ConfigType=7,
            ConfigVersion=4,
            # The link conveys no database core. This temporary Xray projection
            # checks identity only. A local match must pass its own core checks.
            CoreType=None if q.get("fm") else 2,
            StreamSecurity=q.get("security", "tls"),
            CertSha=q.get("pcs") or q.get("pinSHA256"),
            Alpn=q.get("alpn"),
            Finalmask=q.get("fm"),
            VerifyPeerCertByName=q.get("vcn"),
        )
    else:
        fields(
            q, "sni security fp pbk sid spx pqv type headerType encryption flow allowInsecure", "VLESS 链接"
        )
        require(q.get("headerType", "none") == "none", "不支持附加伪装")
        raw.update(
            ConfigType=5,
            Network=q.get("type"),
            PublicKey=q.get("pbk"),
            ShortId=q.get("sid"),
            SpiderX=q.get("spx"),
            Mldsa65Verify=q.get("pqv"),
            ProtoExtra=packed(dict(Flow=q.get("flow"), VlessEncryption=q.get("encryption", "none"))),
        )
    link = from_profile(raw, app)
    if hy and q.get("fm"):
        return link, "已读取链接中的完整掩码"
    # Local rows are looked up by endpoint, then checked using all identity fields in memory.
    matches = []
    if data is not None:
        with sources.reader(Path(data)) as db:
            profiles = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM ProfileItem WHERE ConfigType=? AND Port=? AND Address=? COLLATE NOCASE",
                    (raw["ConfigType"], port, url.hostname),
                )
            ]
        for row in profiles:
            if row.get("Password") != raw["Password"] or row.get("Sni") != raw["Sni"]:
                continue
            check_adapter(location, [row])
            full = from_profile(row, app)
            stream = full["streamSettings"]
            incoming = link["streamSettings"]
            if hy:
                a, b = stream["tlsSettings"], incoming["tlsSettings"]
                if (
                    pin_of(a) != pin_of(b)
                    or a.get("alpn") != b.get("alpn")
                    or any(
                        q.get(k) and a.get(field) != b.get(field)
                        for k, field in (("fp", "fingerprint"), ("vcn", "verifyPeerCertByName"))
                    )
                ):
                    continue
            elif (
                stream["realitySettings"] != incoming["realitySettings"]
                or full["settings"]["flow"] != link["settings"]["flow"]
            ):
                continue
            matches.append(full)
    if matches:
        return one(
            matches, "有多个原节点符合链接，无法判断跳跃或复用设置。请改选节点库中的原节点或复制内部分享"
        ), ("已核对本地唯一原节点并保留其跳跃、拥塞和复用设置。导入的是独立快照")
    require(
        not hy,
        "标准 HY2 分享未携带完整跳跃设置，也未匹配本地身份和证书。请在 v2rayN 右键导出内部分享，或从节点库选择原节点",
    )
    return link, "未匹配本地原节点。VLESS 标准链接不携带复用设置，按链接关闭复用。需保留原设置时请用内部分享"


def read_text(text, app, data=None, *, location=None):
    """Parse once before prompting. Only alias, protocol, source class and notes belong in the UI."""
    text = text.strip().lstrip("\ufeff").strip()
    require(text, "剪贴板为空。请在 v2rayN 选中一条普通节点，复制后再试")
    require(len(text) <= 262144, "剪贴板内容过长，请只复制一个节点")
    try:
        alias = ""
        if text.startswith("{"):
            ob = decode(text)
            if "outbounds" in ob:
                ob = one(
                    (o for o in ob["outbounds"] if o.get("tag") == "proxy"),
                    "请提供单个出站或唯一 proxy 出站",
                )
            inspect(ob)
            ob.pop("tag", None)
            form, note = "Xray 出站 JSON", "只导入一个出站，不读取其他入站和路由"
        else:
            require(len(text.splitlines()) == 1, "剪贴板包含多行。请只复制一个节点，批量添加请从节点库选择")
            require(
                not re.search(r"[\x00-\x20\x7f]|%(?![a-fA-F0-9]{2})", text),
                "链接含未编码字符，请重新复制分享链接",
            )
            url = urlsplit(text)
            require(
                url.scheme not in ("http", "https"),
                "这是网页或订阅地址。本工具不会下载，请在 v2rayN 更新订阅后从节点库选择",
            )
            if url.scheme == "v2rayn":
                raw = inner_profile(url)
                check_adapter(location, [raw])
                ob = from_profile(raw, app)
                form, note = "v2rayN 内部分享", "以链接中的节点字段为准，不沿用分享中的原始编号"
                alias = raw.get("Remarks", "")
            else:
                ob, note = standard(url, app, data, location=location)
                form = "标准分享"
                alias = unquote(url.fragment, errors="strict")
        kind, _ = inspect(ob)
        return dict(outbound=ob, kind=kind, alias=checked_alias(alias, ob), form=form, note=note)
    except Refused:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, UnicodeError, RecursionError):
        raise Refused("分享内容不完整或编码无效。请复制单节点内部分享，或从 v2rayN 本地节点库选择") from None


def from_text(text, app, data=None, *, location=None):
    return read_text(text, app, data, location=location)["outbound"]


def candidate(ob, group, alias, source=None):
    kind, identity = inspect(ob)
    require(egress.valid(group) and alias.strip(), "请选择出口并填写本地别名")
    return dict(
        alias=alias.strip(),
        kind=kind,
        exit=group,
        source=source,
        outbound=deepcopy(ob),
        identity=digest(identity),
    )


def changes(a, b, row=None):
    """Compare effective output, never echo endpoint, secrets or untrusted field values."""
    if not a:
        return ["首次信任", "出口归属"]
    diff = []
    for key, category in (
        ("exit", "出口归属"),
        ("identity", "认证或证书 / REALITY"),
        ("source", "来源标识"),
        ("kind", "协议或跳跃"),
    ):
        if a[key] != b[key]:
            diff.append(category)
    before, after = a["outbound"], b["outbound"]
    if before == after:
        return diff
    for field, label in (("address", "入口地址"), ("port", "入口端口")):
        if before["settings"].get(field) != after["settings"].get(field):
            diff.append(label)
    masks = [v["streamSettings"].get("finalmask", {}) for v in (before, after)]
    hops = [(m.get("udp") or [{}])[0].get("settings", {}) for m in masks]
    for field, label in (("interval", "跳跃间隔"), ("remotePorts", "跳跃端口列表")):
        if hops[0].get(field) != hops[1].get(field):
            diff.append(label)
    qa, qb = (m.get("quicParams", {}) for m in masks)
    extra = {k.lower(): v for k, v in decode(row.get("ProtoExtra") or "{}").items()} if row else {}
    for key, label in (("Up", "上行带宽"), ("Down", "下行带宽")):
        if qa.get("brutal" + key) != qb.get("brutal" + key):
            cap = extra.get(key.lower() + "mbps")
            if row and row.get("Finalmask"):
                label += "（Finalmask）"
            elif row and (cap in (None, "") or cap < 0):
                label += "（继承全局）"
            elif row:
                label += "（节点指定）"
            diff.append(label)
    if qa.get("congestion") != qb.get("congestion"):
        diff.append("拥塞控制")
    if before.get("mux") != after.get("mux"):
        diff.append("多路复用")
    known = {"brutalUp", "brutalDown", "congestion"}
    if not diff or {k: v for k, v in qa.items() if k not in known} != {
        k: v for k, v in qb.items() if k not in known
    }:
        diff.append("其他出站参数")
    return diff


def audit(p, *, evidence=None):
    """Read every source separately. Missing or unsupported rows must not hide other changes."""
    root = Path(p["location"]["data"])
    app = sources.app_settings(root)
    found = []
    for key, old in p["nodes"].items():
        src = old["source"]
        if not src:
            continue
        try:
            row = sources.profiles(root, [src])[src]
        except Exception:
            categories = ["来源缺失或无法读取"]
        else:
            try:
                entry = candidate(from_profile(row, app, evidence=evidence), old["exit"], old["alias"], src)
                categories = changes(old, entry, row)
            except Exception as exc:
                msg = str(exc) if isinstance(exc, Refused) else ""
                if isinstance(exc, hy2_core.Blocked):
                    categories = [exc.result.problem, "无法转换"]
                elif "证书" in msg or "认证" in msg or "REALITY" in msg:
                    categories = ["认证或证书 / REALITY", "无法转换"]
                elif "TransportExtra" in msg or "Network" in msg:
                    categories = ["传输字段未适配", "Network" if "Network" in msg else "TransportExtra"]
                else:
                    categories = ["节点参数无法转换"]
        if categories:
            found.append(
                dict(
                    node=key,
                    categories=categories,
                    modes=[mid for mid, m in p["modes"].items() if key in m["selected"].values()],
                )
            )
    return found


def put(p, entry, nid=None, confirmed=False):
    require(entry["exit"] in egress.labels(p), "所选出口不存在，请重新选择")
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


def resolve(p, ids, *, snapshot=False):
    root = Path(p["location"]["data"])
    app = sources.app_settings(root)
    entries = {i: p["nodes"].get(i) for i in ids}
    require(all(entries.values()), "组合引用缺失，请重新选择节点")
    raw = {} if snapshot else sources.profiles(root, {n["source"] for n in entries.values() if n["source"]})
    for i, n in entries.items():
        row = raw.get(n["source"])
        ob = from_profile(row, app) if row is not None else n["outbound"]
        fresh = candidate(ob, n["exit"], n["alias"], n["source"])
        diff = changes(n, fresh, row)
        require(not diff, "源节点已变化（" + "、".join(diff) + "），请刷新并核对")
        require(
            p["trust"].get(i) == digest([fresh["identity"], n["exit"], n["source"], ob]),
            "节点未确认，请在本地重新核实身份和归属",
        )
    return {i: deepcopy(n["outbound"]) for i, n in entries.items()}
