"""Editable logical exits. Never resolve a protocol from a node remark."""

import re
import uuid
from collections import Counter
from copy import deepcopy

import egress
import probes
from common import Refused, require, unique

EXITS = ("LC", "HOME")
KINDS = {"HY2": "固定 HY2", "HY2-hop": "跳跃 HY2", "VLESS": "VLESS"}
TARGETS = probes.LEGACY
STRATEGIES = ("AsIs", "IPIfNonMatch", "IPOnDemand")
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
        require(isinstance(r.get("id", ""), str), msg + " 标识格式不符")
        require(type(r.get("enabled")) is bool, msg + " 缺少启用状态")
        require(r.get("type") in (None, "", "field"), msg + " 类型未知")
        require(
            type(r.get("ruleType", 0)) is int and r.get("ruleType", 0) in (0, 1, 2), msg + " 作用范围未知"
        )
        require(
            all(isinstance(r.get(k, ""), str) for k in ("remarks", "port", "network")), msg + " 字段格式错误"
        )
        for k in ARRAYS:
            vals = r.get(k, [])
            require(
                isinstance(vals, list) and all(isinstance(v, str) and v and v.strip() == v for v in vals),
                msg + " 列表无效",
            )
        result.append(r)
    return result


def indexed_rules(rows, aliases, inbound_tags):
    """One GUI row becomes up to three ordered OR branches. Shared constraints stay AND."""
    result = []
    for i, row in enumerate(normalize(rows), 1):
        msg = f"第 {i} 条规则"
        name = row.get("outboundTag")
        require(isinstance(name, str) and name in aliases, msg + " 未知出站或节点已改名")
        tag = aliases[name]

        if not row["enabled"]:
            continue
        if row.get("ruleType") == 2:
            require(row.get("domain") and tag in ("direct", "LC"), msg + " 不支持该 DNS 专用规则")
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
        result.extend((i, branch) for branch in groups or [r])
    require(result, "缺少有效业务规则。请先导入已有正常规则集或创建规则")
    return result


def compile_rules(rows, aliases, inbound_tags):
    return [branch for _, branch in indexed_rules(rows, aliases, inbound_tags)]


def project():
    return dict(schema=3, default="LC", domainStrategy="AsIs", rules=[], nodes={}, modes={}, trust={})


def old_helper(rule, names):
    """Match exact 2.0 rows, including the previously selected remark. Ignore auto-assigned IDs."""
    row = {k: v for k, v in rule.items() if k != "id" and v not in (None, "", [])}
    if row.get("type") == "field":
        row.pop("type")
    for k, label in {
        "home-hy": "家宽固定 HY2",
        "lc-vl": "普通固定 VLESS",
        "home-vl": "家宽固定 VLESS",
        "lc-hop": "普通跳跃 HY2",
        "home-hop": "家宽跳跃 HY2",
    }.items():
        if names.get(k) and row == dict(
            enabled=True,
            remarks="P3 取参 · " + label,
            ruleType=1,
            domain=["full:p3-" + k + ".invalid"],
            outboundTag=names[k],
        ):
            return True
    for g, target in TARGETS.items():
        tag = "proxy" if g == "LC" else names.get("home-hy")
        if tag and row == dict(
            enabled=True, remarks="P3 核对 " + g, ruleType=1, domain=["full:" + target], outboundTag=tag
        ):
            return True
    return False


def import_plan(data, legacy=None):
    require(isinstance(data, (list, dict)), "需要规则数组或本工具导出的规则对象")
    if isinstance(data, dict):
        require(
            set(data) - {"exits"} == {"schema", "default", "domainStrategy", "rules"}
            and data["schema"] == 3,
            "规则文件版本或字段未知",
        )
        mapping = data.get("exits", {})
        require(
            isinstance(mapping, dict) and not set(mapping).intersection(EXITS),
            "导入的出口编号与保留标签冲突，请核对来源",
        )
        egress.check(mapping)
        require(isinstance(data["default"], str), "请核对导入的默认出口")
    rows = normalize(data if isinstance(data, list) else data["rules"])
    removed, kept = [], []
    for r in rows:
        if old_helper(r, legacy or {}):
            removed.append(r["remarks"])
        else:
            kept.append(r)
    require(kept, "没有业务规则，旧取参或核对规则不能独立使用。请选择原正常规则集")
    return kept, removed


def fixed_tags(p, logical=False, data=None):
    tags = {"proxy": "LC", "direct": "direct", "block": "block"}
    if logical:
        tags.update(LC="LC", HOME="HOME")
        if data:
            labels = egress.labels(p)
            tags.update({k: k for k in data.get("exits", {}) if k in labels and k not in tags})
    return tags


def import_rules(rows, mapping, logical=False, p=None, data=None):
    tags = fixed_tags(p or {}, logical, data)
    options = egress.labels(p or {}, True)
    require(set(mapping).isdisjoint(tags), "内置映射不可覆盖")
    tags.update(mapping)
    result = []
    for i, r in enumerate(normalize(rows), 1):
        tag = r.get("outboundTag")
        require(
            isinstance(tag, str) and tag in tags and tags[tag] in options,
            f"第 {i} 条出站未明确映射。锁定协议的规则不支持",
        )
        result.append(dict(r, outboundTag=tags[tag]))
    return result


def export_rules(p):
    result = deepcopy({k: p[k] for k in ("schema", "default", "domainStrategy", "rules")})
    used = {p["default"], *(r["outboundTag"] for r in p["rules"])}
    custom = {key: name for key, name in p.get("exits", {}).items() if key in used and key not in EXITS}
    if custom:
        result["exits"] = custom
    return result


def summary(p):
    counts = Counter(r["outboundTag"] for r in p["rules"] if r["enabled"])
    return "  ·  ".join(f"{p.get('exits', {}).get(k, k)} {counts[k]}" for k in egress.labels(p, True))


def validate(p, inbounds):
    require(
        p["schema"] == 3 and p["default"] in egress.labels(p, True) and p["domainStrategy"] in STRATEGIES,
        "默认出口或域名策略未知",
    )
    rows = normalize(p["rules"])
    egress.check(p.get("exits", {}))
    indexed = indexed_rules(rows, {k: k for k in egress.labels(p, True)}, inbounds)
    # An optional new station can be an existing business destination. Only
    # reserve the two legacy hosts and the new dedicated helpers we created.
    legacy = {"full:" + domain for domain in TARGETS.values()}
    optional = {"full:" + domain for domain in probes.EXTRA}
    helpers = {
        n
        for n, rid in enumerate(p.get("rule_ids", ()), 1)
        if p.get("origins", {}).get(rid, {}).get("kind") == "手动添加的出口检测"
    }
    require(
        any(
            not r.get("domain")
            or any(
                v not in legacy
                and not (n in helpers and v in optional)
                and not re.fullmatch(r"full:p3-[a-z-]+\.invalid", v)
                for v in r["domain"]
            )
            for n, r in indexed
        ),
        "当前只有测试或取参规则，缺少原安全与直连策略。请重新导入正常规则集",
    )
    return [r for _, r in indexed]


def generation_issue(p):
    """Check only the rule-level prerequisites. Never resolve live inputs for a preview."""
    try:
        # Assume referenced inbounds exist. Only failures independent of the
        # installation are conclusive, and success is not a publishability check.
        rows = normalize(p["rules"])
        validate(p, {tag for row in rows for tag in row.get("inboundTag", [])})
    except Refused as exc:
        return "未通过生成检查。" + str(exc)
    return ""


def direct_dns_fallback(last):
    """The simple DNS profile uses the last source row to choose its fallback."""
    return (
        last["enabled"]
        and last["outboundTag"] == "direct"
        and not any(last.get(k) for k in ("domain", "process", "protocol", "inboundTag"))
        and (not last.get("ip") or "0.0.0.0/0" in last["ip"])
        and (last.get("network") or "tcp,udp") == "tcp,udp"
        and (last.get("port") or "0-65535") == "0-65535"
    )


def target_positions(p, inbounds, targets=None):
    """Return a position only when every preceding branch provably misses that station."""
    validate(p, inbounds)
    indexed = indexed_rules(p["rules"], {k: k for k in egress.labels(p, True)}, inbounds)
    return probes.proof(indexed, TARGETS if targets is None else targets)[0]


def _proposal(entries, base, limit):
    """Bound only generated suggestions. Keep disambiguation visible on the left."""
    used = {entry["name"].casefold() for entry in entries.values()}
    candidate = base[:limit].rstrip()
    number = 2
    while candidate.casefold() in used:
        candidate = (f"({number}) " + base)[:limit].rstrip()
        number += 1
    return candidate


def copy_name(entries, original, limit=64):
    return _proposal(entries, "副本 " + original, limit)


def suggest_mode_name(p, rule_name, selected):
    kinds = list(
        dict.fromkeys(
            KINDS[p["nodes"][selected[tag]]["kind"]] for tag in egress.labels(p) if tag in selected
        )
    )
    protocols = "智能" if not kinds else "智能 " + kinds[0] if len(kinds) == 1 else " + ".join(kinds)
    return _proposal(p["modes"], f"{protocols} {rule_name}", 64)


def put_mode(p, name, selected, mid=None, *, rule_set=None):
    name = name.strip()
    require(0 < len(name) <= 64 and not any(c in name for c in "\r\n\t"), "请输入简短组合名称")
    require(
        all(k == mid or item["name"].casefold() != name.casefold() for k, item in p["modes"].items()),
        "已有同名组合，改名或选择原组合编辑",
    )
    require(isinstance(selected, dict) and selected.keys() <= egress.labels(p).keys(), "请选择项目内的出口")
    for tag, node in selected.items():
        require(p["nodes"].get(node, {}).get("exit") == tag, "节点缺失或出口分组错误")
    mid = mid or uuid.uuid4().hex
    require(re.fullmatch("[0-9a-f]{32}", mid), "组合 ID 无效")
    if rule_set is None:
        rule_set = p["modes"].get(mid, {}).get("rule_set")
    if p["schema"] == 4:
        require(rule_set in p["rule_sets"], "请为组合选择明确的规则集")
    old = p["modes"].get(mid, {})
    if "tun_of" in old:
        require(selected == old["selected"] and rule_set == old["rule_set"] and name.startswith("TUN · "),
                "请从普通版编辑共用的规则集和线路")
    p["modes"][mid] = dict(name=name, selected=dict(selected))
    if "tun_of" in old:
        p["modes"][mid]["tun_of"] = old["tun_of"]
    for other in p["modes"].values():
        if other.get("tun_of") == mid:
            other.update(rule_set=rule_set, selected=dict(selected))
    if rule_set is not None:
        p["modes"][mid]["rule_set"] = rule_set
    return mid


def presets(p):
    added = []
    present = {node["exit"] for node in p["nodes"].values()}
    needed = egress.required(p)
    groups = EXITS if not p.get("exits") and (not p["rules"] or set(EXITS) <= present) else needed
    if not groups:
        return []
    for kind in ("HY2", "VLESS", "HY2-hop"):
        name = "智能 " + kind
        if any(m["name"] == name for m in p["modes"].values()):
            continue
        options = {
            tag: [nid for nid, n in p["nodes"].items() if n["kind"] == kind and n["exit"] == tag]
            for tag in groups
        }
        if all(len(v) == 1 for v in options.values()):
            added.append(put_mode(p, name, {k: v[0] for k, v in options.items()}))
    return added


def drop_node(p, nid):
    require(
        all(nid not in m["selected"].values() for m in p["modes"].values()),
        "组合仍在使用此节点，请先改选或删除相关组合",
    )
    del p["nodes"][nid]
    p["trust"].pop(nid, None)


def rule_changes(old, new):
    a, b = old["rules"], new["rules"]
    return dict(
        before=len(a),
        after=len(b),
        same_positions=sum(x == y for x, y in zip(a, b)),
        default_changed=old["default"] != new["default"],
        strategy_changed=old["domainStrategy"] != new["domainStrategy"],
        removed_protection=[
            k
            for k in ("block", "direct")
            if any(r["enabled"] and r["outboundTag"] == k for r in a)
            and not any(r["enabled"] and r["outboundTag"] == k for r in b)
        ],
    )
