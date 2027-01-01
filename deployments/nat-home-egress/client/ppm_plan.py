"""Public, credential-free intersection for #33. No I/O and no import into local state."""

import re
from copy import deepcopy

import egress
import policy
from common import Refused, decode, require

LIMIT = 2 * 1024 * 1024
MAX_BOOKS, MAX_MODES = 64, 128
KINDS = ("VLESS", "HY2", "HY2-hop")
BAD = "交换文件字段不完整、类型不正确或引用不一致"
CATALOG = "请选择无凭据的 PPM 线路清单 v1，不要选择客户端配置、订阅或数据库"
FIELDS = {"enabled", "domain", "outboundTag", "ruleType"}
DIMENSIONS = {
    "port": "端口",
    "network": "网络",
    "ip": "IP / IPv6",
    "inboundTag": "入口",
    "process": "进程",
    "protocol": "协议识别",
}


def identifier(value):
    return isinstance(value, str) and bool(re.fullmatch("[a-f0-9]{32}", value))


def revision(value):
    return type(value) is int and 1 <= value <= 2147483647


def public_name(value, limit=64):
    # Labels cross the app boundary. Reject path/address syntax, links, UUIDs and token-like strings.
    return (
        isinstance(value, str)
        and 0 < len(value) <= limit
        and value == value.strip()
        and bool(re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9 _|｜·（）()【】+，、\-→]+", value))
        and not re.search(r"[A-Za-z0-9_-]{24,}|[0-9a-fA-F]{16,}", value)
    )


def domain(value):
    if not isinstance(value, str):
        return False
    prefix, _, name = value.partition(":")
    labels = name.split(".")
    return (
        prefix in ("full", "domain")
        and len(name) <= 253
        and len(labels) > 1
        and not labels[-1].isdigit()
        and all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", v) for v in labels)
    )


def document(blob):
    require(
        isinstance(blob, bytes) and 0 < len(blob) <= LIMIT, "交换文件须为 1 字节至 2 MiB 的 UTF-8 JSON"
    )
    try:
        result = decode(blob)
    except Refused:
        raise
    except (ValueError, RecursionError, OverflowError):
        raise Refused("交换文件 JSON 格式有误，请使用原始导出文件") from None
    require(isinstance(result, dict), BAD)
    return result


def exact(obj, keys):
    require(isinstance(obj, dict) and set(obj) == set(keys.split()), BAD)


def catalog(blob):
    doc = document(blob)
    require(
        doc.get("format") == "ppm-node-catalog"
        and type(doc.get("version")) is int
        and doc["version"] == 1,
        CATALOG,
    )
    exact(doc, "format version catalogId revision nodes")
    require(identifier(doc["catalogId"]) and revision(doc["revision"]), CATALOG)
    rows = doc["nodes"]
    require(isinstance(rows, list) and 0 < len(rows) <= 4096, CATALOG)
    ids, identities = set(), set()
    for row in rows:
        exact(row, "nodeId kind name identityId")
        key, identity = row["nodeId"], row["identityId"]
        require(
            identifier(key)
            and identifier(identity)
            and key != identity
            and public_name(row["name"])
            and row["kind"] in KINDS,
            CATALOG,
        )
        require(
            key not in ids and identity not in identities,
            "线路清单有重复编号或重复身份，请由 PPM 重新核对",
        )
        ids.add(key)
        identities.add(identity)
    require(ids.isdisjoint(identities), CATALOG)
    return doc


def _issues(row):
    reasons = []
    if type(row.get("enabled")) is not bool:
        reasons.append("未明确启用状态")
    if row.get("ruleType") != 1 or type(row.get("ruleType")) is not int:
        reasons.append("含 DNS 作用范围或未明确仅路由")
    limits = [name for key, name in DIMENSIONS.items() if key in row]
    if limits:
        reasons.append("不能保留" + "、".join(limits) + "条件")
    values = row.get("domain")
    if not (isinstance(values, list) and values and all(domain(v) for v in values)):
        reasons.append("仅接受 full 精确域名或 domain 后缀")
    if row.get("outboundTag") == "direct":
        reasons.append("不能等价执行直连")
    elif row.get("outboundTag") != "block" and not egress.valid(row.get("outboundTag")):
        reasons.append("未知出口")
    if row.get("type") not in (None, "", "field") or set(row) - FIELDS - DIMENSIONS.keys() - {
        "id",
        "type",
        "remarks",
    }:
        reasons.append("含未知条件")
    return "，".join(reasons)


def project_policy(view):
    """Start at the existing schema-3 exporter. A rejected row leaves no usable partial policy."""
    # The editor stores lower camel case. Legacy rows may use v2rayN's initial capitals.
    normalized = dict(view, rules=policy.normalize(view["rules"]))
    single = policy.export_rules(normalized)
    issues = []
    if single["domainStrategy"] != "AsIs":
        issues.append((0, "目前仅支持 AsIs，不替换 DNS 策略"))
    if not egress.valid(single["default"]):
        issues.append((0, "默认出口必须为已映射的代理线路，不能改成直连或阻断"))
    if any(not public_name(name, 32) for name in single.get("exits", {}).values()):
        issues.append((0, "自定义出口显示名可能含链接、地址或不支持的字符"))
    for i, row in enumerate(single["rules"], 1):
        problem = _issues(row)
        if problem:
            issues.append((i, problem))
    if issues:
        return None, issues
    single["rules"] = [{k: deepcopy(row[k]) for k in FIELDS} for row in single["rules"]]
    _policy(single)
    return single, []


def _policy(data):
    require(isinstance(data, dict), BAD)
    exact(data, "schema default domainStrategy rules" + (" exits" if "exits" in data else ""))
    require(
        type(data["schema"]) is int
        and data["schema"] == 3
        and data["domainStrategy"] == "AsIs"
        and egress.valid(data["default"]),
        BAD,
    )
    exits = data.get("exits", {})
    require(
        isinstance(exits, dict)
        and all(egress.CUSTOM.fullmatch(t) and public_name(v, 32) for t, v in exits.items()),
        BAD,
    )
    egress.check(exits)
    rows = data["rules"]
    require(isinstance(rows, list) and rows, BAD)
    used = {data["default"]}
    active = set(used)
    for row in rows:
        exact(row, "enabled domain outboundTag ruleType")
        require(not _issues(row), BAD)
        if row["outboundTag"] != "block":
            used.add(row["outboundTag"])
            if row["enabled"]:
                active.add(row["outboundTag"])
    require(used - egress.BUILTIN.keys() == set(exits), BAD)
    return active


def validate(blob):
    """Check our own bytes against the candidate wire contract. This is not a PPM acceptance test."""
    doc = document(blob)
    exact(doc, "format version projectId ruleSets combinations")
    require(
        doc["format"] == "ppm-offline-plan"
        and type(doc["version"]) is int
        and doc["version"] == 1
        and identifier(doc["projectId"]),
        BAD,
    )
    sets, combos = doc["ruleSets"], doc["combinations"]
    require(
        isinstance(sets, list)
        and 0 < len(sets) <= MAX_BOOKS
        and isinstance(combos, list)
        and 0 < len(combos) <= MAX_MODES,
        "请选择 1 至 128 个组合，最多 64 套规则",
    )
    ids = {doc["projectId"]}
    needed = {}
    kinds = {}
    refs = set()
    labels = {}
    for item in sets + combos:
        require(
            isinstance(item, dict)
            and identifier(item.get("id"))
            and item["id"] not in ids
            and public_name(item.get("name"))
            and revision(item.get("revision")),
            BAD,
        )
        ids.add(item["id"])
    for item in sets:
        exact(item, "id name revision policy")
        needed[item["id"]] = (item["revision"], _policy(item["policy"]))
        for tag, label in item["policy"].get("exits", {}).items():
            require(labels.setdefault(tag, label) == label, BAD)
    egress.check(labels)
    for obj in combos:
        exact(obj, "id name revision ruleSetId ruleSetRevision bindings")
        sid = obj["ruleSetId"]
        require(
            identifier(sid)
            and sid in needed
            and revision(obj["ruleSetRevision"])
            and needed[sid][0] == obj["ruleSetRevision"],
            BAD,
        )
        refs.add(sid)
        bindings = obj["bindings"]
        require(
            isinstance(bindings, dict) and set(bindings) == needed[sid][1],
            "默认或生效出口映射不完整，不能交付",
        )
        for tag, binding in bindings.items():
            exact(binding, "nodeId kind")
            key, kind = binding["nodeId"], binding["kind"]
            require(
                identifier(key)
                and key not in ids
                and kind in KINDS
                and kinds.setdefault(key, (tag, kind)) == (tag, kind),
                BAD,
            )
    require(refs == needed.keys(), BAD)
    return doc
