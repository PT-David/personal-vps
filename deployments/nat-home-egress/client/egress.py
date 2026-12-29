"""Stable proxy exit identities. The two original IDs remain implicit in legacy projects."""

import re
import unicodedata
import uuid

from common import require

BUILTIN = {"LC": "莱卡云出口", "HOME": "家宽出口"}
ACTIONS = {"direct": "本机直连", "block": "阻断"}
CUSTOM = re.compile(r"x_[a-f0-9]{32}")
RESERVED = {
    "lc",
    "home",
    "proxy",
    "direct",
    "block",
    "dns",
    "dns-module",
    "本机直连",
    "直连",
    "阻断",
    "全部出口",
    "需留意",
    "批量改出口",
    "请选择出口",
    "不添加",
    "未指定",
    "默认出口",
}


def valid(tag):
    return isinstance(tag, str) and (tag in BUILTIN or bool(CUSTOM.fullmatch(tag)))


def labels(p, actions=False):
    result = {**BUILTIN, **p.get("exits", {})}
    if actions:
        result.update(ACTIONS)
    return result


def check(mapping):
    require(isinstance(mapping, dict), "出口清单格式错误")
    values = dict(BUILTIN)
    for key, name in mapping.items():
        require(valid(key), "出口编号无效或与保留标签冲突，请先核对映射")
        require(
            isinstance(name, str) and 0 < len(name) <= 32 and name.strip() == name and name.isprintable(),
            "出口名称请用 1 到 32 个可见字符",
        )
        values[key] = name
    seen = set(RESERVED)
    for key, name in values.items():
        normalized = unicodedata.normalize("NFKC", name).strip().casefold()
        fixed = {"家宽": "HOME", "莱卡云": "LC", "家宽出口": "HOME", "莱卡云出口": "LC"}
        require(
            normalized not in seen
            and not CUSTOM.fullmatch(normalized)
            and fixed.get(normalized, key) == key,
            "出口名重复或与保留名称冲突，请加上地区或用途区分",
        )
        seen.add(normalized)


def _set(p, tag, name):
    mapping = {**p.get("exits", {}), tag: name.strip()}
    check(mapping)
    if BUILTIN.get(tag) == mapping[tag]:
        del mapping[tag]
    if mapping:
        p["exits"] = mapping
    else:
        p.pop("exits", None)


def add(p, name):
    tag = "x_" + uuid.uuid4().hex
    _set(p, tag, name)
    return tag


def rename(p, tag, name):
    require(tag in labels(p), "请重新选择出口")
    _set(p, tag, name)


def refs(p, tag):
    found = []
    for node in p["nodes"].values():
        if node["exit"] == tag:
            found.append("节点　" + node["alias"])
    for m in p["modes"].values():
        if tag in m["selected"]:
            found.append("组合　" + m["name"])
    for book in p.get("rule_sets", {"current": p}).values():
        rows = [str(i) for i, r in enumerate(book["rules"], 1) if r["outboundTag"] == tag]
        parts = ["默认出口"] if book["default"] == tag else []
        if rows:
            parts.append("第 " + "、".join(rows) + " 条")
        if parts:
            found.append("规则集　" + book.get("name", "当前") + "　" + "，".join(parts))
    return found


def remove(p, tag):
    require(tag not in BUILTIN, "原有出口可改名，保留编号以兼容旧项目")
    require(tag in labels(p), "请重新选择出口")
    require(not refs(p, tag), "请先解除节点、组合、规则和默认出口的引用")
    del p["exits"][tag]
    if not p["exits"]:
        del p["exits"]


def uses(view):
    result = {}
    if view["default"] not in ACTIONS:
        result[view["default"]] = ["默认出口"]
    for i, row in enumerate(view["rules"], 1):
        if row["enabled"] and row.get("ruleType") != 2 and row["outboundTag"] not in ACTIONS:
            result.setdefault(row["outboundTag"], []).append(f"第 {i} 条")
    return result


def required(view):
    used = uses(view)
    return tuple(tag for tag in labels(view) if tag in used)


def missing(view, mode):
    selected = mode["selected"]
    return tuple(
        key for key in required(view) if view["nodes"].get(selected.get(key), {}).get("exit") != key
    )


def problem(view, mode):
    used = uses(view)
    names = labels(view)
    items = [names[tag] + "（" + "、".join(used[tag]) + "）" for tag in missing(view, mode)]
    if not items:
        return ""
    return "「" + mode["name"] + "」缺少线路　" + "，".join(items)


def dns_path(view, mode):
    # Preserve the legacy remote resolver path. Without LC prefer the explicit
    # proxy default, then an actual business proxy. Never invent a direct route.
    selected = mode["selected"]
    if "LC" in selected:
        return "LC"
    if view["default"] in selected:
        return view["default"]
    return next((tag for tag in sorted(required(view)) if tag in selected), "block")


def legacy_pair(view, mode):
    return set(mode["selected"]) == BUILTIN.keys() and set(required(view)) <= BUILTIN.keys()


def impact(view, tag):
    """Only describe actual references. A catch-all does not enumerate sites."""
    parts = []
    if view["default"] == tag:
        parts.append("默认出口（未命中时，网站范围不固定）")
    uncertain = False
    for i, rule in enumerate(view["rules"], 1):
        if not rule["enabled"] or rule.get("ruleType") == 2 or rule["outboundTag"] != tag:
            continue
        hosts = [s[5:] for s in rule.get("domain", []) if s.startswith("full:")]
        exact = len(hosts) == len(rule.get("domain", [])) and hosts
        limited = any(rule.get(f) for f in ("ip", "process", "protocol", "network", "port", "inboundTag"))
        if not exact or limited:
            uncertain = True
        label = "第 " + str(i) + " 条"
        if hosts:
            label += " " + "、".join(hosts)
        if limited or not exact:
            label += "（按条件）"
        parts.append(label)
    if not parts:
        return "已保留映射，无启用的业务引用"
    return "　".join(parts) + ("　部分目标需结合运行条件判断" if uncertain else "")
