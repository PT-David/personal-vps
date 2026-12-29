"""Read-only comparison of in-memory books. No client reads or credentials in the results."""

from collections import Counter
from dataclasses import dataclass

import books
import editor
import nodes
import policy
from common import digest, require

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
    "drift": "异常锁定，需核对",
}


def mode_labels(project):
    names = {mid: m["name"] for mid, m in project["modes"].items()}
    if len(set(n.casefold() for n in names.values())) == len(names):
        return names
    return {mid: f"{number} · {name}" for number, (mid, name) in enumerate(names.items(), 1)}


def choices(project):
    return {
        **{
            "组合 · " + name: (project["modes"][mid]["rule_set"], mid)
            for mid, name in mode_labels(project).items()
        },
        **{"规则集 · " + name: (sid, None) for sid, name in books.labels(project).items()},
    }


def condition(row):
    return (
        row.get("ruleType", 0),
        *(tuple(row.get(field, ())) if field in policy.ARRAYS else row.get(field, "") for field in LABELS),
    )


def signature(row):
    return (condition(row), row["enabled"], row["outboundTag"])


def normalized(book):
    rows = [] if book["rules"] == [] else policy.normalize(book["rules"])
    require(all(row.get("outboundTag") in editor.EXITS for row in rows), "无法识别规则出口。")
    require(
        book["default"] in editor.EXITS and book["domainStrategy"] in policy.STRATEGIES,
        "默认出口或策略无法识别。",
    )
    return rows


@dataclass
class Difference:
    summary: str
    links: dict[int, int]
    changes: dict[int, str]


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
    if first != second:
        flags.append("条件或条数")
    if a["default"] != b["default"]:
        flags.append("默认出口")
    if a["domainStrategy"] != b["domainStrategy"]:
        flags.append("域名策略")
    if (x != y and Counter(x) == Counter(y)) or list(links.values()) != sorted(links.values()):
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
    summary = "规则内容相同" if not flags else ("仅" if len(flags) == 1 else "") + "、".join(flags) + "不同"
    if flags in (["名称"], ["规则名称"]):
        summary = "规则内容相同，" + summary
    repeats = {key for key in first.keys() | second.keys() if max(first[key], second[key]) > 1}
    if repeats:
        # Match outcome can change even when the number of repeated rows differs.
        # Compare only the first enabled business action within each repeated
        # condition. Other rules may still preempt it for a particular target.
        def foremost(seq):
            actions = {}
            for key, enabled, tag in seq:
                if key in repeats and key[0] != 2 and enabled and first[key] and second[key]:
                    actions.setdefault(key, tag)
            return actions

        if foremost(x) != foremost(y):
            summary = summary.removeprefix("仅") + "。重复条件的首条启用动作有变，请用同一目标复核"
        else:
            summary += "。条件有重复，不推断来源"
    return Difference(summary, links, changes)


def row_text(index, row):
    condition_text = "  ".join(
        label + " " + ("、".join(row[key]) if isinstance(row[key], list) else row[key])
        for key, label in LABELS.items()
        if row.get(key)
    )
    name = row.get("remarks") or "未命名"
    state = "启用" if row["enabled"] else "停用"
    return (
        f"第 {index} 条「{name}」  {state} · {SCOPES[row.get('ruleType', 0)]} → {editor.EXITS[row['outboundTag']]}\n"
        + (condition_text or "缺少条件")
    )


def exceptions(rows, default):
    active = [r for r in rows if r["enabled"] and r.get("ruleType") != 2]
    counts = Counter(r["outboundTag"] for r in active if r["outboundTag"] != default)
    off = sum(not r["enabled"] for r in rows)
    return f"共 {len(rows)} 条 · 停用 {off} · 仅 DNS {len(rows) - len(active) - off} · 路由例外 " + (
        "、".join(f"{editor.EXITS[k]} {v}" for k, v in counts.items()) or "无"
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
        self.book = project["rule_sets"][self.sid]
        self.mode = project["modes"][self.mid] if self.mid else None
        require(not self.mode or self.mode["rule_set"] == self.sid, "组合引用已改变，请重新选择。")
        self.rows = normalized(self.book)
        names = mode_labels(project)
        self.title = books.labels(project)[self.sid]
        self.name = names.get(self.mid, "未选择组合，线路未定")
        self.refs = [names[m] for m in books.refs(project, self.sid)]
        saved = draft.saved["rule_sets"].get(self.sid) if draft.base else None
        dirty = not saved or self.book != saved or (self.mid and draft.mode_dirty(self.mid))
        self.source = "草稿尚未发布" if dirty else "与生成版一致"
        if saved:
            self.source += f" · 规则集最近生成 v{saved['revision']}"
        if draft.warning:
            self.source = "有不同步草稿，当前按生成版查看"
        self.lines = []
        self.scope = []
        self.status = ""
        if self.mode:
            require(set(self.mode["selected"]) == set(policy.EXITS), "组合缺少基础线路。")
            for tag in policy.EXITS:
                node_id = self.mode["selected"][tag]
                node = self.p["nodes"][node_id]
                require(node["exit"] == tag and node["kind"] in editor.KINDS, "节点与出口或协议不一致。")
                hop = "跳跃开启" if node["kind"] == "HY2-hop" else "无跳跃"
                self.lines.append(f"{editor.EXITS[tag]}　{editor.label(self.p, self.mode, tag)} · {hop}")
                linked = [
                    names[m] for m, item in project["modes"].items() if node_id in item["selected"].values()
                ]
                self.scope.append(f"更换{editor.EXITS[tag]}的共享基础节点会影响　" + "、".join(linked))
            prior = draft.saved["modes"].get(self.mid) if draft.base else None
            if prior:
                note = copy_status(scanned.get(self.mid, {}))
                runtime = verification_ui.REASONS.get(codes.get(self.mid), "未核对")
                self.status = f"生成版副本　{note} · 运行　{runtime}"
                if prior["rule_set"] != self.sid:
                    self.status += "（生成版仍引用其他规则集）"
            else:
                self.status = "此组合尚无生成版，未写入副本"
        else:
            self.status = "未选择组合，线路未定，不推测绑定或运行状态。"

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
    if tag not in policy.EXITS or not all(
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
    changes = {}
    for tag in policy.EXITS:
        delta = line_delta(a.p, a.mode, b.p, b.mode, tag)
        if delta.changed:
            changes.setdefault(delta, []).append(editor.EXITS[tag])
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
        same = condition(a.rows[x.number - 1]) == condition(b.rows[y.number - 1])
        rule = "最先命中的条件相同" if same else "最先命中的规则条件不同"
    if x.tag != y.tag:
        if x.tag not in policy.EXITS or y.tag not in policy.EXITS:
            return rule + f"，A 预计{editor.EXITS[x.tag]}，B 预计{editor.EXITS[y.tag]}。"
        return rule + "，动作不同，预计出口不同。"
    if x.tag not in policy.EXITS:
        return rule + "，两侧均为" + editor.EXITS[x.tag] + "，不使用基础线路。"
    if not a.mode or not b.mode:
        return rule + "，出口相同。未选择组合的一侧无法确定线路。"
    delta = line_delta(a.p, a.mode, b.p, b.mode, x.tag)
    return rule + "，出口相同，" + delta.note + "。"
