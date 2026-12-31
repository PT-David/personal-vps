"""Read-only comparison of in-memory books. No client reads or credentials in the results."""

from collections import Counter
from dataclasses import dataclass

import books
import editor
import egress
import nodes
import policy
from common import Refused, digest, require

LABELS = dict(
    domain="域名", ip="IP", process="进程", protocol="协议", inboundTag="入站", network="网络", port="端口"
)
SCOPES = ("路由及 DNS", "仅路由", "仅 DNS")
COPIES = {
    "new": "未找到副本",
    "found": "已识别，未绑定",
    "unverified": "未绑定，现有副本是否最新无法确认",
    "bound": "已绑定，已写入",
    "outdated": "已绑定，待写入",
    "deferred": "TUN 待核对，仍用旧版",
    "drift": "异常锁定，需核对",
}


def mode_labels(project):
    names = {mid: m["name"] for mid, m in project["modes"].items()}
    if len(set(n.casefold() for n in names.values())) == len(names):
        return names
    return {mid: f"第 {number} 项　{name}" for number, (mid, name) in enumerate(names.items(), 1)}


def choices(project):
    return {
        **{
            "组合　" + name: (project["modes"][mid]["rule_set"], mid)
            for mid, name in mode_labels(project).items()
        },
        **{"规则集　" + name: (sid, None) for sid, name in books.labels(project).items()},
    }


def _ports(value):
    # Compare alternatives as a set, keeping malformed constraints distinct.
    if not value or any(c not in "0123456789,-" for c in value):
        return value
    ranges = editor._port_ranges(value)
    return frozenset(ranges) if ranges else value


def condition(row):
    def field(key):
        if key in policy.ARRAYS:
            return tuple(row.get(key, ()))
        value = row.get(key, "")
        return _ports(value) if key == "port" else value

    return (row.get("ruleType", 0), *(field(k) for k in LABELS))


def signature(row):
    return (condition(row), row["enabled"], row["outboundTag"])


def normalized(book):
    rows = [] if book["rules"] == [] else policy.normalize(book["rules"])
    exits = egress.labels(book, True)
    require(
        all(isinstance(row.get("outboundTag"), str) and row["outboundTag"] in exits for row in rows),
        "无法识别规则出口。",
    )
    require(
        book["default"] in exits and book["domainStrategy"] in policy.STRATEGIES,
        "默认出口或策略无法识别。",
    )
    return rows


@dataclass
class Difference:
    repeated: bool
    links: dict[int, int]
    changes: dict[int, str]
    fields: tuple[str, ...]
    first_change: bool
    prompt: str

    @property
    def summary(self):
        parts = [self.title]
        if self.first_change:
            other = [field for field in self.fields if field != "动作"]
            if other:
                parts.append("、".join(other) + "不同")
        elif self.fields in (("名称",), ("规则名称",)):
            parts.insert(0, "规则内容相同")
        if self.prompt:
            parts.append(self.prompt)
        if self.repeated:
            parts.append("条件有重复，不推断来源")
        return "。".join(parts)

    @property
    def title(self):
        if self.first_change:
            return "同一业务条件的首条动作不同"
        if not self.fields:
            return "规则内容相同"
        prefix = "仅" if len(self.fields) == 1 and not self.prompt else ""
        return prefix + "、".join(self.fields) + "不同"


def _business(rows):
    """Use the same ordered OR branches as the core; never rewrite a source row."""
    if not any(row["enabled"] and row.get("ruleType") != 2 for row in rows):
        return []
    tags = {tag for row in rows for tag in row.get("inboundTag", ())}
    try:
        aliases = {row["outboundTag"]: row["outboundTag"] for row in rows}
        compiled = policy.compile_rules(rows, aliases, tags)
    except Refused:
        return None
    result = []
    for branch in compiled:
        # Shared guards are ANDed. Lists of alternatives and the network
        # selector are sets, so their spelling order is not a new condition.
        key = (
            frozenset(branch.get("network", "tcp,udp").split(",")),
            _ports(branch.get("port", "")),
            *(frozenset(branch.get(field, ())) for field in policy.ARRAYS),
        )
        result.append((key, branch["outboundTag"]))
    return result


def _same_route_condition(left, right):
    """Compare the guards of two matched rules, without their actions or DNS participation."""
    if condition(left) == condition(right):
        return True
    a, b = _business([left]), _business([right])
    return bool(a and b and {key for key, _ in a} == {key for key, _ in b})


def _dns_scopes(rows):
    # Keep DNS participation visible without predicting resolver behaviour.
    return {
        (row.get("ruleType", 0), frozenset(row.get("domain", ())))
        for row in rows
        if row.get("ruleType") != 1
    }


def _first_actions(routes):
    result = {}
    for condition, action in routes:
        result.setdefault(condition, action)
    return result


def difference(a, b):
    """Compare ordered values, not editing IDs. Only align unambiguous conditions."""
    left, right = normalized(a), normalized(b)
    x, y = [list(map(signature, rows)) for rows in (left, right)]
    first, second = [Counter(k[0] for k in seq) for seq in (x, y)]
    positions = {sig[0]: i for i, sig in enumerate(y, 1) if second[sig[0]] == 1}
    links = {i: positions[key] for i, (key, *_) in enumerate(x, 1) if first[key] == 1 and key in positions}
    changes = {}
    for i, j in links.items():
        r, s = left[i - 1], right[j - 1]
        fields = [
            name
            for field, name in (("enabled", "启停"), ("outboundTag", "动作"), ("remarks", "名称"))
            if r.get(field, "") != s.get(field, "")
        ]
        changes[i] = "、".join(fields) + "不同" if fields else "内容一致"

    flags = []
    routes_a, routes_b = _business(left), _business(right)
    first_change = order_change = False
    if routes_a is not None and routes_b is not None:
        # Keep the first active action for each compiled condition. This is
        # a configuration difference only: an earlier branch may preempt it.
        actions_a, actions_b = map(_first_actions, (routes_a, routes_b))
        common = actions_a.keys() & actions_b.keys()
        first_change = any(actions_a[k] != actions_b[k] for k in common)
        order_change = [k for k in actions_a if k in common] != [k for k in actions_b if k in common]
    if first != second:
        flags.append("条件或条数")
        if _dns_scopes(left) != _dns_scopes(right):
            flags.append("DNS 适用范围")
    if a["default"] != b["default"]:
        flags.append("默认出口")
    if a["domainStrategy"] != b["domainStrategy"]:
        flags.append("域名策略")

    # Compare relative order even if an action also changed. Conditions with
    # different multiplicities cannot be aligned without guessing a source.
    def order(seq):
        return [key for key, *_ in seq if first[key] == second[key]]

    if order_change or (x != y and Counter(x) == Counter(y)) or order(x) != order(y):
        flags.append("顺序")

    # Repeated conditions have no reliable correspondence. Compare distributions within
    # each repeated condition instead of pairing a specific row by its position.
    def counts(seq, field):
        return Counter((sig[0], sig[field]) for sig in seq if first[sig[0]] == second[sig[0]])

    for idx, title in ((1, "启停"), (2, "动作")):
        if counts(x, idx) != counts(y, idx):
            flags.append(title)
    if x != y and not any(name in flags for name in ("条件或条数", "启停", "动作", "顺序")):
        flags.append("规则内容")
    labels_a = [row.get("remarks", "") for row in left]
    labels_b = [row.get("remarks", "") for row in right]
    if (
        Counter(filter(None, labels_a)) != Counter(filter(None, labels_b))
        or (x == y and labels_a != labels_b)
        or any("名称" in change for change in changes.values())
    ):
        flags.append("规则名称")
    if a["name"] != b["name"] and not flags:
        flags.append("名称")
    prompt = ""
    if first_change:
        prompt = "请用同一目标复核首条命中规则"
    elif first != second and (routes_a is None or routes_a != routes_b):
        prompt = "请用同一目标复核匹配结果"
    repeated = any(n > 1 for n in (first | second).values())
    return Difference(repeated, links, changes, tuple(flags), first_change, prompt)


def row_text(index, row, exits=editor.EXITS):
    condition_text = "\n".join(
        label + " " + ("、".join(row[key]) if isinstance(row[key], list) else row[key])
        for key, label in LABELS.items()
        if row.get(key)
    )
    name = row.get("remarks") or "未命名"
    state = "启用" if row["enabled"] else "停用"
    return (
        f"第 {index} 条「{name}」　{state}\n范围　{SCOPES[row.get('ruleType', 0)]}\n动作　{exits[row['outboundTag']]}\n"
        + (condition_text or "缺少条件")
    )


def exceptions(rows, default, exits=editor.EXITS):
    active = [r for r in rows if r["enabled"] and r.get("ruleType") != 2]
    counts = Counter(r["outboundTag"] for r in active if r["outboundTag"] != default)
    off = sum(not r["enabled"] for r in rows)
    return f"共 {len(rows)} 条，停用 {off} 条，仅 DNS {len(rows) - len(active) - off} 条。路由例外　" + (
        "、".join(f"{exits[k]} {v}" for k, v in counts.items()) or "无"
    )


def copy_status(record):
    if record.get("status") == "unverified" and record.get("old_match"):
        return "未绑定，有旧版副本，不能确认归属"
    return COPIES.get(record.get("status"), "尚未识别")


class Side:
    """One explicitly chosen set or mode, always based on the current editor view."""

    def __init__(self, draft, selection, scanned, codes):
        import verification_ui

        self.sid, self.mid = selection
        project = draft.project
        self.p = books.view(project, self.sid)
        original = project["rule_sets"][self.sid]
        self.book = dict(original, exits=project.get("exits", {}))
        self.exits = egress.labels(project, True)
        self.mode = project["modes"][self.mid] if self.mid else None
        require(not self.mode or self.mode["rule_set"] == self.sid, "组合引用已改变，请重新选择。")
        self.rows = normalized(self.book)
        names = mode_labels(project)
        self.title = books.labels(project)[self.sid]
        self.name = names.get(self.mid, "未选择组合，线路未定")
        self.refs = [names[m] for m in books.refs(project, self.sid)]
        saved = draft.saved["rule_sets"].get(self.sid) if draft.base else None
        dirty = not saved or original != saved or (self.mid and draft.mode_dirty(self.mid))
        self.source = "草稿尚未发布" if dirty else "与生成版一致"
        if saved:
            self.source += f"。规则集最近生成 v{saved['revision']}"
        if draft.warning:
            self.source = "有不同步草稿，当前按生成版查看"
        self.alerts = []
        if policy.generation_issue(self.p):
            self.alerts.append("未通过生成检查")
        if draft.warning:
            self.alerts.append("草稿不同步，按生成版查看")
        elif dirty and saved:
            self.alerts.append("草稿未发布")
        elif not saved:
            self.alerts.append("规则集尚未生成")
        self.lines = []
        self.scope = []
        self.status = ""
        self.tags = egress.required(self.p)
        self.missing = ()
        if self.mode:
            selected = self.mode["selected"]
            available = egress.labels(self.p)
            require(selected.keys() <= available.keys(), "组合包含未知出口。")
            self.tags = tuple(tag for tag in available if tag in selected or tag in self.tags)
            self.missing = egress.missing(self.p, self.mode)
            if self.missing:
                self.alerts.append("缺少线路　" + "、".join(self.exits[k] for k in self.missing))
            for tag in self.tags:
                if tag in self.missing:
                    self.lines.append(self.exits[tag] + "　缺少线路")
                    continue
                node_id = selected[tag]
                node = self.p["nodes"][node_id]
                require(node["exit"] == tag and node["kind"] in editor.KINDS, "节点与出口或协议不一致。")
                hop = "跳跃开启" if node["kind"] == "HY2-hop" else "无跳跃"
                self.lines.append(f"{self.exits[tag]}　{editor.label(self.p, self.mode, tag)}，{hop}")
                linked = [
                    names[m] for m, item in project["modes"].items() if node_id in item["selected"].values()
                ]
                self.scope.append(f"更换{self.exits[tag]}的共享基础节点会影响　" + "、".join(linked))
            prior = draft.saved["modes"].get(self.mid) if draft.base else None
            if prior:
                record = scanned.get(self.mid, {})
                note = copy_status(record)
                code = codes.get(self.mid)
                runtime = verification_ui.REASONS.get(code, "未核对")
                status = record.get("status")
                if status != "bound":
                    self.alerts.append(
                        {
                            "new": "未找到副本",
                            "found": "副本未绑定",
                            "unverified": "旧版副本未绑定" if record.get("old_match") else "副本归属待核对",
                            "outdated": "副本待写入",
                            "deferred": "TUN 待核对，当前规则未同步",
                            "drift": "绑定异常",
                        }.get(status, "副本未核对")
                    )
                duplicate = (code, status) in {
                    ("missing", "new"),
                    ("drift", "drift"),
                    ("outdated", "outdated"),
                }
                if code not in ("ready", "other", "ordinary") and not duplicate:
                    self.alerts.append("运行尚未核对" if runtime == "未核对" else runtime)
                self.status = f"生成版副本　{note}\n上次运行核对　{runtime}"
                if prior["rule_set"] != self.sid:
                    self.status += "（生成版仍引用其他规则集）"
                    self.alerts.append("生成版仍引用其他规则集")
            else:
                self.status = "此组合尚无生成版，未写入副本"
                if saved:
                    self.alerts.append("组合尚未生成")
        else:
            self.status = "未选择组合，线路未定，不推测绑定或运行状态。"
            self.alerts.append("未选择组合，线路未定")

    def node_name(self, result):
        if not result or not result.tag:
            return "待核对"
        if result.tag in egress.ACTIONS:
            return "不使用代理"
        if not self.mode:
            return "未选组合"
        if result.tag in self.missing:
            return "缺少线路"
        return self.p["nodes"][self.mode["selected"][result.tag]]["alias"]

    def assess(self, target, port, net):
        import matcher

        return matcher.analyze(self.p, target, port, net)


@dataclass(frozen=True)
class LineDelta:
    """Only equality evidence leaves the comparison, never parameters or digests."""

    same_record: bool | None
    same_params: bool | None

    @property
    def changed(self):
        return self.same_record is not True or self.same_params is not True

    @property
    def note(self):
        if self.same_record is None:
            return "节点记录未定，出站参数待核对"
        record = "节点记录相同" if self.same_record else "节点记录不同"
        if self.same_params is None:
            return record + "，出站参数待核对"
        return record + ("，已存出站参数相同" if self.same_params else "，已存出站参数不同")


def _snapshot(p, key, tag):
    """Validate stored base settings only. compose.generate overwrites the outbound tag.

    Source profiles and the client's global network options are deliberately not
    fetched. Neither a trust digest (it includes source) nor identity (it omits
    port) establishes equality of the actual stored outbound fields.
    """
    try:
        entry = p["nodes"][key]
        ob = entry["outbound"]
        kind, identity = nodes.inspect(ob)
        if entry["exit"] != tag or entry["kind"] != kind or entry["identity"] != digest(identity):
            return None
        if p["trust"][key] != digest([entry["identity"], tag, entry["source"], ob]):
            return None
        return {k: v for k, v in ob.items() if k != "tag"}
    except (KeyError, ValueError, TypeError, IndexError, AttributeError, RecursionError, OverflowError):
        return None


def line_delta(old_p, old_mode, new_p, new_mode, tag):
    """Compare the chosen exit between in-memory views, including successive drafts."""
    modes = (old_mode, new_mode)
    if not egress.valid(tag) or not all(
        isinstance(m, dict) and isinstance(m.get("selected"), dict) for m in modes
    ):
        return LineDelta(None, None)
    ids = [m["selected"].get(tag) for m in modes]
    if not all(isinstance(key, str) and key for key in ids):
        return LineDelta(None, None)
    old = _snapshot(old_p, ids[0], tag)
    new = _snapshot(new_p, ids[1], tag)
    return LineDelta(ids[0] == ids[1], None if old is None or new is None else old == new)


def summary(a, b, diff):
    rules = "同一套规则" if a.sid == b.sid else diff.summary
    if not a.mode or not b.mode:
        return rules + "。未指定两侧组合，无法比较线路"
    if a.missing or b.missing:
        return rules + "。组合缺少线路，无法完整比较"
    if set(a.tags) != set(b.tags):
        return rules + "。两侧配置的出口范围不同"
    if not a.tags:
        return rules + "。两侧不使用代理线路"
    changes = {}
    for tag in a.tags:
        delta = line_delta(a.p, a.mode, b.p, b.mode, tag)
        if delta.changed:
            changes.setdefault(delta, []).append(a.exits[tag])
    if not changes:
        return rules + "。两侧基础线路相同，节点记录与已存出站参数均一致"
    groups = []
    for delta, labels in changes.items():
        scope = "、".join(labels)
        if delta.same_record is False and delta.same_params is False:
            groups.append(scope + "的基础线路不同（记录和已存参数都不同）")
        else:
            groups.append(scope + "的" + delta.note)
    return "。".join([rules, *groups])


def explain(a, b, x, y):
    if not x.tag or not y.tag:
        return "至少一侧结果不确定。展开详情查看较早的可能命中和缺少的条件。"
    if x.number is None and y.number is None:
        rule = "两侧都走默认出口"
    elif x.number is None or y.number is None:
        rule = ("A" if x.number is None else "B") + " 走默认出口，另一侧先命中规则"
    else:
        same = _same_route_condition(a.rows[x.number - 1], b.rows[y.number - 1])
        rule = "最先命中的条件相同" if same else "最先命中的规则条件不同"
    if x.tag != y.tag:
        if x.tag in egress.ACTIONS or y.tag in egress.ACTIONS:
            return rule + f"，A 预计{a.exits[x.tag]}，B 预计{b.exits[y.tag]}。"
        return rule + "，动作不同，预计出口不同。"
    if x.tag in egress.ACTIONS:
        return rule + "，两侧均为" + a.exits[x.tag] + "，不使用基础线路。"
    if not a.mode or not b.mode:
        return rule + "，出口相同。未选择组合的一侧无法确定线路。"
    delta = line_delta(a.p, a.mode, b.p, b.mode, x.tag)
    return rule + "，出口相同，" + delta.note + "。"


@dataclass
class Presentation:
    title: str
    shared: str
    rows: list[tuple[str, str, str, bool]]
    notes: list[str]


def destination(exits, tag):
    if tag is None:
        return "暂时无法确定"
    name = exits[tag]
    if egress.BUILTIN.get(tag) == name:
        return name.removesuffix("出口")
    return name


def _protocol(side, tag):
    if tag is None:
        return "待核对", "待核对"
    if tag in egress.ACTIONS:
        return "不适用", "不适用"
    if tag in side.missing:
        return "缺少线路", "待核对"
    if not side.mode:
        return "未选组合", "未选组合"
    kind = side.p["nodes"][side.mode["selected"][tag]]["kind"]
    return ("VLESS" if kind == "VLESS" else "HY2", "开启" if kind == "HY2-hop" else "关闭")


def _configuration(side):
    def group(i):
        if not side.tags:
            return "不适用"
        options = {tag: _protocol(side, tag)[i] for tag in side.tags}
        if len(set(options.values())) == 1:
            return next(iter(options.values()))
        return "\n".join(destination(side.exits, tag) + "　" + name for tag, name in options.items())

    return (
        destination(side.exits, side.book["default"]),
        f"{len(side.rows)} 条",
        group(0),
        group(1),
    )


def _target(side, result):
    if not result:
        return "无法预览", "待核对", "待核对", "待核对"
    first = result.path[0]
    rule = first.title if first.number else "采用默认出口"
    if not result.tag:
        rule = f"第 {first.number} 条待核对"
    return (destination(side.exits, result.tag), rule, *_protocol(side, result.tag))


def _alerts(left, right):
    """Keep the scope of each warning. Report a shared limitation only once."""
    groups = (
        ("两侧", [msg for msg in left if msg in right]),
        ("左侧", [msg for msg in left if msg not in right]),
        ("右侧", [msg for msg in right if msg not in left]),
    )
    return [label + "　" + "，".join(items) for label, items in groups if items]


def _unknown(result):
    if not result:
        return "无法预览"
    why = result.path[0].reason
    # Values and full condition lists remain available in the expanded rationale.
    for key, short in (
        ("实际解析 IP", "缺少解析 IP"),
        ("地理域名库", "缺少域名库"),
        ("地理 IP 库", "缺少地理库"),
        ("进程", "缺少进程信息"),
        ("入站", "需核对入站"),
        ("协议", "需核对协议"),
        ("表达式", "需核对表达式"),
    ):
        if key in why:
            return short + (" 和地理库" if key == "实际解析 IP" and "地理 IP 库" in why else "")
    return "缺少运行信息"


def _uncertain(x, y):
    left = _unknown(x) if not x or not x.tag else ""
    right = _unknown(y) if not y or not y.tag else ""
    if left == right:
        return "两侧" + left + "，去向暂时不确定"
    if left and right:
        return "两侧暂时不确定，左侧" + left + "，右侧" + right
    return ("左侧" + left if left else "右侧" + right) + "，去向暂时不确定"


def _route(side, tag):
    if tag == "direct":
        return "由本机直连"
    return "阻断连接" if tag == "block" else "走" + destination(side.exits, tag)


def _transport_change(rows):
    protocol, hop = (row[3] for row in rows[-2:])
    if protocol and hop:
        return "协议和跳跃设置不同"
    if protocol or hop:
        return "协议不同" if protocol else "端口跳跃设置不同"
    return ""


def _config_title(a, b, diff, transport, notes):
    if diff.prompt:
        notes.insert(0, diff.prompt)
    if diff.first_change and "DNS 适用范围" in diff.fields:
        notes.insert(0, "DNS 适用范围也不同")
    rule = ""
    if diff.fields:
        rule = "规则多项设置不同" if len(diff.fields) > 3 and not diff.first_change else diff.title
    if not a.mode or not b.mode:
        return rule or "两套规则内容相同"
    if a.missing or b.missing:
        return "组合缺少线路，请先补齐"
    if set(a.tags) != set(b.tags):
        return (rule.removeprefix("仅") + "，" if rule else "") + "配置的出口范围不同"
    if not a.tags:
        return rule or "两侧规则相同，不使用代理线路"
    if transport:
        return (rule.removeprefix("仅") + "，" if rule else "") + transport
    by_exit = {}
    for tag in a.tags:
        delta = line_delta(a.p, a.mode, b.p, b.mode, tag)
        if delta.changed:
            by_exit.setdefault(delta.note, []).append(destination(a.exits, tag))
    if not by_exit:
        return rule or "两侧规则和基础线路配置相同"
    if not rule and len(by_exit) == 1:
        return next(iter(by_exit))
    for note, exits in by_exit.items():
        notes.append("、".join(exits) + "　" + note)
    return rule.removeprefix("仅") or "两侧基础节点需分别核对"


def presentation(a, b, diff, x=None, y=None):
    """Produce a single aligned table. Unknown is never evidence of a difference."""
    target = x is not None or y is not None
    shared = ""
    if a.sid == b.sid:
        shared = f"共用「{a.title}」" if len(a.title) <= 12 else "共用同一套规则"
        if len(a.title) <= 12 and not a.title.endswith(("规则", "规则集")):
            shared += "规则"
    notes = _alerts(a.alerts, b.alerts)
    if target:
        labels = ("预计出口", "命中规则", "协议", "端口跳跃")
        left, right = _target(a, x), _target(b, y)
    else:
        labels = ("默认出口", "规则数量", "协议", "端口跳跃")
        left, right = _configuration(a), _configuration(b)
    definite = not target or bool(x and y and x.tag and y.tag)
    missing = (
        (x.tag in a.missing or y.tag in b.missing) if target and definite else bool(a.missing or b.missing)
    )
    paired = bool(a.mode and b.mode and not missing)
    rows = [
        (label, l, r, definite and l != r and (i < 2 or paired))
        for i, (label, l, r) in enumerate(zip(labels, left, right))
    ]
    if not definite:
        return Presentation(_uncertain(x, y), shared, rows, notes)
    transport = _transport_change(rows) if paired else ""
    if not target:
        return Presentation(_config_title(a, b, diff, transport, notes), shared, rows, notes)
    if x.tag != y.tag:
        title = "左侧预计" + _route(a, x.tag) + "，右侧预计" + _route(b, y.tag)
    else:
        title = "两边预计都" + _route(a, x.tag)
        if x.tag not in egress.ACTIONS and paired:
            delta = line_delta(a.p, a.mode, b.p, b.mode, x.tag)
            if transport:
                title += "，" + transport
            elif delta.changed:
                notes.insert(0, delta.note)
            elif not rows[1][3]:
                title += "，所用基础线路相同"
    if missing:
        affected = [
            name + "「" + destination(side.exits, tag) + "」"
            for name, side, tag in (("左侧", a, x.tag), ("右侧", b, y.tag))
            if tag in side.missing
        ]
        title = "、".join(affected) + "缺少线路，请编辑组合"
    if x.number and y.number and not rows[1][3]:
        if not _same_route_condition(a.rows[x.number - 1], b.rows[y.number - 1]):
            rows[1] = (*rows[1][:3], True)
            notes.insert(0, "命中规则同名，但匹配条件不同")
    return Presentation(title, shared, rows, notes)
