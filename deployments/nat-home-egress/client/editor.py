"""Independent rule-set drafts and logical route editing. No v2rayN writes."""

import re
import uuid
from collections import Counter
from copy import deepcopy
from pathlib import Path

import books
import migration
import policy
import publish
from books import prepare
from common import atomic, digest, file_json, require, transaction

EXITS = {"LC": "莱卡云出口", "HOME": "家宽出口", "direct": "本机直连", "block": "阻断"}
KINDS = {"HY2": "固定 HY2", "HY2-hop": "跳跃 HY2", "VLESS": "VLESS"}
BUILTIN = {"proxy": "LC", "direct": "direct", "block": "block"}


def row_id():
    return uuid.uuid4().hex


class Draft:
    """One CAS-protected project file containing independent working sets and undo points."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.path = self.folder / "draft.json"
        self.reload()

    @property
    def p(self):
        return books.view(self.project, self.sid)

    @property
    def history(self):
        return self.stacks.get(self.sid, [])

    def labels(self):
        return books.labels(self.project)

    def select(self, sid):
        require(sid in self.project["rule_sets"], books.BAD)
        self.sid = sid

    def reload(self, ignore_draft=False):
        if ignore_draft:
            # Check the version and token the user actually saw before refreshing either one.
            return self.discard()
        self.base = publish.state(self.folder)["active"]
        self.stacks = {}
        src = policy.project()
        self.info = {}
        if self.base:
            _, src, self.info = publish.current(self.folder)
        self.saved = books.upgrade(src, self.folder)
        self.project = deepcopy(self.saved)
        self.sid = next(iter(self.project["rule_sets"]))
        self.token = None
        self.warning = ""
        if not self.path.exists():
            return
        doc = file_json(self.path)
        self.token = digest(doc)
        if doc["base"] == self.base:
            self.project, self.sid, self.stacks = self._decode(doc)
        elif digest(doc["project"]) != self.info.get("project"):
            self.warning = "发现与生成版不同步的草稿。请先到设置选择恢复草稿或放弃草稿。"

    def _decode(self, doc):
        project = books.upgrade(doc["project"], self.folder)
        if doc["project"]["schema"] == 3:
            sid = next(iter(project["rule_sets"]))
            undo = doc.get("undo")
            stacks = {sid: [books.delta(books.upgrade(undo, self.folder), project, sid)]} if undo else {}
        else:
            sid = doc["focus"]
            require(doc["schema"] == 4 and sid in project["rule_sets"], books.BAD)
            stacks = doc["undo"]
            require(isinstance(stacks, dict) and all(isinstance(v, list) for v in stacks.values()), books.BAD)
        return project, sid, stacks

    def _encode(self, project, sid, stacks, base):
        return dict(
            schema=4,
            base=base,
            project=project,
            utc=publish.now(),
            focus=sid,
            undo={k: books.undo_points(v) for k, v in stacks.items() if v and k in project["rule_sets"]},
        )

    @property
    def dirty(self):
        return self.project != self.saved

    def pending(self):
        return books.differences(self.saved, self.project)

    def mode_dirty(self, mid):
        current = self.project["modes"].get(mid)
        saved = self.saved["modes"].get(mid)
        if not saved or current != saved:
            return True
        sid = current["rule_set"]
        return (
            self.saved.get("location") != self.project.get("location")
            or self.project["rule_sets"][sid] != self.saved["rule_sets"][sid]
            or any(
                self.saved["nodes"][nid] != self.project["nodes"][nid]
                for nid in current["selected"].values()
            )
        )

    def generated(self, mid):
        return bool(self.base and not self.warning and mid in self.saved["modes"] and not self.mode_dirty(mid))

    def _check(self):
        publish.available(self.folder)
        token = digest(file_json(self.path)) if self.path.exists() else None
        require(
            token == self.token and self.base == publish.state(self.folder)["active"],
            "另一窗口已更改草稿或生成版。为避免覆盖，请关闭本窗口后重开",
        )

    def discard(self):
        with transaction(self.folder):
            self._check()
            if self.path.exists():
                migration.preserve(self.folder)
                self.path.unlink()
        self.reload()

    def recover(self):
        require(self.warning, "没有待恢复草稿")
        project, sid, stacks = self._decode(file_json(self.path))
        self._write(project, sid, stacks, recover=True)
        self.warning = ""

    def _write(self, project, sid, stacks, recover=False):
        require(not self.warning or recover, "先在设置中处理不同步的草稿")
        books.check(project)
        require(sid in project["rule_sets"], books.BAD)
        doc = self._encode(project, sid, stacks, self.base)
        with transaction(self.folder):
            self._check()
            migration.preserve(self.folder)
            atomic(self.path, doc)
        self.token = digest(doc)
        self.project, self.sid, self.stacks = project, sid, stacks

    def _edit(self, project, sid):
        if project == self.project:
            return
        focus = sid if sid in self.project["rule_sets"] and self.sid in project["rule_sets"] else self.sid
        undo = books.delta(self.project, project, focus)
        stacks = {**self.stacks, sid: [*self.stacks.get(sid, [])[-14:], undo]}
        self._write(project, sid, stacks)

    def change(self, project):
        updated = books.from_view(self.project, self.sid, project)
        owners, _ = books.differences(self.project, updated)
        # A combination can be edited on the dashboard while the rules tab still displays another set.
        owner = next(iter(owners)) if len(owners) == 1 else self.sid
        self._edit(updated, owner)

    def undo(self):
        require(self.history, "当前规则集没有可撤销的编辑")
        frame = self.history[-1]
        project = books.reverse(self.project, frame)
        self._write(project, frame["focus"], {**self.stacks, self.sid: self.history[:-1]})

    def add_set(self, name, copy=False):
        project = deepcopy(self.project)
        sid = row_id()
        book = deepcopy(project["rule_sets"][self.sid]) if copy else books.fields(prepare(policy.project()))
        if copy:
            old = book["rule_ids"]
            book["rule_ids"] = [row_id() for _ in old]
            book["origins"] = {new: book["origins"][key] for new, key in zip(book["rule_ids"], old)}
        project["rule_sets"][sid] = dict(book, name=books.name(name), revision=1)
        self._edit(project, sid)
        return sid

    def rename_set(self, name):
        project = deepcopy(self.project)
        project["rule_sets"][self.sid]["name"] = books.name(name)
        self._edit(project, self.sid)

    def drop_set(self):
        require(not books.refs(self.project, self.sid), "仍有组合使用此规则集，请先编辑组合并改绑")
        require(len(self.project["rule_sets"]) > 1, "至少保留一套规则")
        project = deepcopy(self.project)
        del project["rule_sets"][self.sid]
        self._edit(project, next(iter(project["rule_sets"])))

    def candidate(self, selection, shared):
        saved = self.saved if self.base else dict(self.saved, rule_sets={})
        return books.candidate(saved, self.project, selection, shared)

    def plan(self, selection=None, shared=None):
        self._check()
        require(not self.warning, "请先处理不同步的草稿")
        selected = {self.sid} if selection is None else set(selection)
        if shared is None:
            shared = not self.base or self.pending()[1] and len(self.project["rule_sets"]) == 1
        p = self.candidate(selected, shared)
        result = publish.plan(p, self.folder)
        require(result["base"] == self.base and result["draft"] == self.token, "草稿或版本变化，请重新预览")
        return dict(result, selection=sorted(selected), shared=shared)

    def rebase(self, plan, after, published):
        """Return the exact preimage and remaining drafts for the publication journal."""
        self._check()
        before = file_json(self.path) if self.token else None
        if after["active"] == self.base:
            return before, before
        work = deepcopy(self.project)
        for sid in plan["selection"]:
            if sid in work["rule_sets"]:
                work["rule_sets"][sid] = deepcopy(published["rule_sets"][sid])
        next_doc = None
        if work != published:
            # Keep undo only for unpublished edits. A published node cannot be reverted by undoing a rule.
            remaining, shared = books.differences(published, work)
            stacks = {
                sid: [
                    frame
                    for frame in frames
                    if (not frame["shared"] or shared) and remaining.issuperset(frame["owners"])
                ]
                for sid, frames in self.stacks.items()
            }
            next_doc = self._encode(work, self.sid, stacks, after["active"])
        return before, next_doc

    def publish(self, plan, mids, confirm=False, *, refresh=True):
        p = self.candidate(plan["selection"], plan["shared"])
        result = publish.update(p, self.folder, plan, mids, confirm, workspace=self)
        if refresh:
            self.after_publish()
        return result

    def after_publish(self):
        # The previous API left a matching v3 draft until this hook. Never discard a
        # rebased draft or an edit written by a second window.
        if self.token and self.path.exists():
            with transaction(self.folder):
                publish.available(self.folder)
                if self.path.exists():
                    doc = file_json(self.path)
                    if (
                        doc["project"]["schema"] == 3
                        and self.token == digest(doc)
                        and publish.state(self.folder)["active"]
                    ):
                        if digest(doc["project"]) == publish.current(self.folder)[2]["project"]:
                            self.path.unlink()
        focus = self.sid
        self.reload()
        if focus in self.project["rule_sets"]:
            self.select(focus)


def label(p, mode, tag):
    if tag not in policy.EXITS:
        return EXITS[tag]
    if not mode:
        return "请先选择组合"
    node = p["nodes"][mode["selected"][tag]]
    return node["alias"] + "（" + KINDS[node["kind"]] + "）"


def display_modes(p):
    order = {"智能 VLESS": 0, "智能 HY2": 1, "智能 HY2-hop": 2}
    return sorted(
        p["modes"].items(), key=lambda item: (order.get(item[1]["name"], 3), item[1]["name"].casefold())
    )


def templates(p, sid=None, name=None):
    sample = deepcopy(p)
    if sid:
        sample["modes"] = {}
    added = policy.presets(sample)
    suggestions = []
    for mid, m in display_modes(sample):
        if mid not in added:
            continue
        if sid and any(
            old.get("rule_set") == sid and old["selected"] == m["selected"] for old in p["modes"].values()
        ):
            continue
        if name:
            m["name"] = "智能｜" + name + "｜" + m["name"].split(" ", 1)[1]
        if not any(v["name"].casefold() == m["name"].casefold() for v in p["modes"].values()):
            suggestions.append(m)
    return suggestions


def propose(alias):
    """Suggestions for the chooser only. No match is added without a user decision."""
    alias = alias.casefold()
    lc = bool(re.search(r"莱卡云|萊卡雲|\blc\b|普通出口", alias))
    home = bool(re.search(r"家宽|家寬|\bhome\b", alias))
    return "" if lc == home else ("LC" if lc else "HOME")


def origin(kind, row, tag, **details):
    return dict(
        kind=kind,
        name=row.get("remarks", ""),
        original=row.get("outboundTag"),
        mapped=tag,
        utc=publish.now(),
        **details,
    )


def imported(p, data, source, strategy, mapping, replace, legacy=None, ident=None):
    """Build an unapplied import with original row numbers and exit provenance."""
    rows, removed = policy.import_plan(data, legacy)
    logical = isinstance(data, dict)
    mapped = policy.import_rules(rows, mapping, logical)
    draft = prepare(deepcopy(p))
    if replace:
        draft.update(
            rules=[],
            rule_ids=[],
            origins={},
            default=data["default"] if logical else "LC",
            domainStrategy=data["domainStrategy"] if logical else strategy,
        )
    require(
        draft["default"] in EXITS and draft["domainStrategy"] in policy.STRATEGIES,
        "不认识默认出口或域名策略，请检查原规则集",
    )
    originals = policy.normalize(data["rules"] if logical else data)
    source_rows = [(i, r) for i, r in enumerate(originals, 1) if not policy.old_helper(r, legacy or {})]
    for (n, r), row in zip(source_rows, mapped, strict=True):
        rid = row_id()
        draft["rules"].append(row)
        draft["rule_ids"].append(rid)
        draft["origins"][rid] = origin(
            "v2rayN" if ident is not None else "剪贴板",
            r,
            row["outboundTag"],
            source=source,
            source_id=ident,
            number=n,
        )
    draft["last_import"] = dict(name=source, utc=publish.now())
    return draft, removed


def catchall(r):
    if (
        not r["enabled"]
        or r.get("ruleType") == 2
        or any(r.get(k) for k in ("inboundTag", "protocol", "process", "domain"))
    ):
        return False
    return (
        (not r.get("ip") or {"0.0.0.0/0", "::/0"} <= set(r["ip"]))
        and r.get("network", "") in ("", "tcp,udp", "udp,tcp")
        and r.get("port", "") in ("", "0-65535", "1-65535")
        and bool(r.get("port") or r.get("network") or r.get("ip"))
    )


def insertion(p):
    # Preserve all existing priorities, except the trailing catch-all. Do not bypass a block.
    rows = p["rules"]
    index = len(rows)
    while index and not rows[index - 1]["enabled"]:
        index -= 1
    if index and catchall(rows[index - 1]) and rows[index - 1]["outboundTag"] != "block":
        return index - 1
    return len(rows)


def position_index(value, limit):
    """Convert a displayed 1-based final position. Hidden and disabled rows still count."""
    token = str(value).strip()
    message = f"请填写 1 到 {limit} 之间的整数，按完整规则集编号。"
    require(token.isdecimal() and len(token) <= 10, message)
    number = int(token)
    require(1 <= number <= limit, message)
    return number - 1


def move_rule(p, rid, index):
    require(rid in p["rule_ids"], "所选规则已变化，请重新选择。")
    require(type(index) is int and 0 <= index < len(p["rules"]), "移动位置超出完整规则集。")
    start = p["rule_ids"].index(rid)
    for field in ("rules", "rule_ids"):
        p[field].insert(index, p[field].pop(start))


def position_notes(before, after, rid):
    """Report actual changes in priority, without assuming overlapping traffic."""
    dest = after["rule_ids"].index(rid)
    row = after["rules"][dest]
    moving = rid in before["rule_ids"]
    start = before["rule_ids"].index(rid) if moving else insertion(before)
    notes = []
    if before["rules"] and policy.direct_dns_fallback(before["rules"][-1]) != policy.direct_dns_fallback(
        after["rules"][-1]
    ):
        notes.append("末条变化会改变简易 DNS 的默认处理。请核对原先的直连范围。")
    if not row["enabled"] or row.get("ruleType") == 2:
        return notes
    probe = {"full:" + v for v in policy.TARGETS.values()}

    def counts(r):
        return r["enabled"] and r.get("ruleType") != 2

    def special(r):
        tags = []
        if r["outboundTag"] in ("block", "direct"):
            tags.append(EXITS[r["outboundTag"]])
        if probe.intersection(r.get("domain", [])):
            tags.append("出口检测")
        if catchall(r):
            tags.append("全匹配")
        return tags

    def explain(tags):
        if "出口检测" in tags:
            return "请检查两条检测规则是否仍占前两个路由分支，否则内置对照受限。"
        return "若条件重叠，先匹配的规则决定出口。请核对保护范围。"

    # Compare existing moves to the original order, insertions to the automatic slot.
    # Removing the moving row gives both placements the same coordinate system.
    others = after["rules"][:dest] + after["rules"][dest + 1 :]
    lo, hi = sorted((start, dest))
    crossed = [(i, r) for i, r in enumerate(others[lo:hi], lo) if counts(r)]
    for i, r in crossed:
        tags = special(r)
        if tags:
            relation = "先于" if dest < start else "晚于"
            number = i + 1 + (dest <= i)
            notes.append(f"调整后，本条{relation}第 {number} 条（{'、'.join(tags)}）。" + explain(tags))
    tags = special(row)
    if tags and crossed:
        notes.append(
            "本条涉及" + "、".join(tags) + f"，与 {len(crossed)} 条已启用路由的顺序改变。" + explain(tags)
        )
    for i, r in enumerate(others[:dest], 1):
        if catchall(r):
            impact = "匹配 IP 时可能先被它截获。" if r.get("ip") else "本条路由不会先于它命中。"
            notes.append(f"前面第 {i} 条全匹配规则走{EXITS[r['outboundTag']]}。" + impact)
            break
    return notes


def edit_rule(p, row, rid=None, kind="本地新增", index=None):
    require(row.get("outboundTag") in EXITS, "请先选择目标出口")
    row = policy.normalize([row])[0]
    if rid:
        index = p["rule_ids"].index(rid)
        if p["rules"][index] != row:
            p["origins"][rid]["edited"] = True
        p["rules"][index] = row
    else:
        index = insertion(p) if index is None else index
        require(type(index) is int and 0 <= index <= len(p["rules"]), "插入位置超出完整规则集。")
        rid = row_id()
        p["origins"][rid] = origin(kind, row, row["outboundTag"])
        p["rule_ids"].insert(index, rid)
        p["rules"].insert(index, row)
    return rid


def batch(p, selected, visible, action, target=None):
    ids = set(selected)
    require(ids and ids <= set(visible) <= set(p["rule_ids"]), "只能操作选中的可见规则，请重新选择")
    require(
        action in ("delete", "enable", "disable", "exit", "up", "down", "top", "bottom"), "无效的批量操作"
    )
    if action == "exit":
        require(target in EXITS, "请选择目标出口")
    rows = list(zip(p["rule_ids"], p["rules"], strict=True))
    if action in ("up", "down", "top", "bottom"):
        # Move only within the visible slots. Hidden rows keep their exact positions.
        shown = set(visible)
        slots = [n for n, (k, _) in enumerate(rows) if k in shown]
        order = [rows[n] for n in slots]
        if action in ("top", "bottom"):
            order.sort(key=lambda item: (item[0] in ids) == (action == "bottom"))
        else:
            step = 1 if action == "up" else -1
            for n in range(1, len(order)) if step > 0 else range(len(order) - 2, -1, -1):
                if order[n][0] in ids and order[n - step][0] not in ids:
                    order[n], order[n - step] = order[n - step], order[n]
        for j, slot in enumerate(slots):
            rows[slot] = order[j]
    elif action == "delete":
        for k in ids:
            del p["origins"][k]
        rows = [pair for pair in rows if pair[0] not in ids]
    else:
        for k, row in rows:
            if k in ids:
                key, val = ("outboundTag", target) if action == "exit" else ("enabled", action == "enable")
                if row.get(key) != val:
                    row[key] = val
                    p["origins"][k]["edited"] = True
    p.update(rule_ids=[k for k, r in rows], rules=[r for k, r in rows])
    prepare(p)


def _probe_issues(row, tag, domain):
    issues = []
    if not row["enabled"]:
        issues.append("已停用")
    if row.get("ruleType") == 2:
        issues.append("仅 DNS")
    if row["outboundTag"] != tag:
        issues.append("指向" + EXITS[row["outboundTag"]])
    if [d for d in row["domain"] if not d.startswith("#")] != [domain]:
        issues.append("含其他域名或重复项")
    for key, name in (("port", "端口"), ("protocol", "协议"), ("network", "网络"), ("inboundTag", "入站")):
        if row.get(key):
            issues.append(name + "限制")
    return issues


def probe_checks(p, positions):
    """Explain verified branch positions using the original, unfiltered rule numbers."""
    checks = {}
    complete = positions.keys() == policy.TARGETS.keys()
    for tag, domain in policy.TARGETS.items():
        target = "full:" + domain
        matches = [n for n, row in enumerate(p["rules"], 1) if target in row.get("domain", [])]
        number = matches[0] if matches else None
        reason = "缺少精确规则"
        action = "add"
        for n in matches:
            row = p["rules"][n - 1]
            issues = _probe_issues(row, tag, target)
            # IP and process become separate branches. Never move those along with the domain.
            extra = [name for key, name in (("ip", "IP"), ("process", "进程")) if row.get(key)]
            if not issues and (complete or (extra and positions.get(tag) == 1)):
                # An existing first domain can stay in a mixed row when only one rule goes ahead of it.
                number, reason, action = n, "已就绪", "keep"
                break
            if not issues and not extra:
                number, reason, action = n, "已在前两项" if tag in positions else "优先级靠后", "reuse"
                break
            if n == number:
                reason = "、".join(issues + ["同条含" + item for item in extra])
        checks[tag] = dict(matches=matches, number=number, reason=reason, action=action)
    # Moving the last dedicated rows can expose a direct fallback for unrelated DNS queries.
    moving = {c["number"]: c for c in checks.values() if c["action"] == "reuse"}
    last = len(p["rules"])
    if last in moving:
        tail = next(n for n in range(last - 1, 0, -1) if n not in moving)
        if policy.direct_dns_fallback(p["rules"][tail - 1]):
            moving[last].update(action="add", reason="移走会改变默认 DNS，保留此条")
    return checks


def probe_draft(p, checks, inbounds):
    """Prepare a reversible edit. Leave mixed, restricted and disabled rows untouched."""
    draft = deepcopy(p)
    move, selected = [], []
    for tag, check in checks.items():
        if check["action"] == "add":
            row = dict(
                enabled=True,
                ruleType=1,
                remarks="出口检测 " + EXITS[tag],
                outboundTag=tag,
                domain=["full:" + policy.TARGETS[tag]],
            )
            rid = edit_rule(draft, row, kind="手动添加的出口检测", index=len(draft["rules"]))
        else:
            rid = p["rule_ids"][check["number"] - 1]
        if check["action"] != "keep":
            move.append(rid)
        selected.append(rid)
    if move:
        batch(draft, move, draft["rule_ids"], "top")
    require(
        policy.target_positions(draft, set(inbounds)).keys() == policy.TARGETS.keys(),
        "修复预览未通过检测规则检查，未修改草稿。请手动核对两条检测规则",
    )
    return draft, selected


def references(p, ids):
    ids = set(ids)
    return [m["name"] for m in p["modes"].values() if ids.intersection(m["selected"].values())]


def impact(p, ids):
    ids = set(ids)
    rows = [r for k, r in zip(p["rule_ids"], p["rules"]) if k in ids]
    c = Counter(r["outboundTag"] for r in rows)
    return f"阻断 {c['block']} 条，本机直连 {c['direct']} 条，全匹配 {sum(map(catchall, rows))} 条。默认走{EXITS[p['default']]}。"


def _port_ranges(value):
    try:
        slots = [list(map(int, part.split("-"))) for part in value.split(",")]
    except ValueError:
        return None
    if not all(1 <= len(slot) <= 2 and 0 <= slot[0] <= slot[-1] <= 65535 for slot in slots):
        return None
    return [(slot[0], slot[-1]) for slot in slots]


def _disjoint(a, b):
    """Only suppress overlaps when the two branches cannot match the same connection."""
    for key in ("network", "inboundTag", "protocol"):
        if a.get(key) and b.get(key):
            left, right = a[key], b[key]
            if key == "network":
                left, right = left.split(","), right.split(",")
            if set(left).isdisjoint(right):
                return True
    if a.get("port") and b.get("port"):
        left, right = _port_ranges(a["port"]), _port_ranges(b["port"])
        if left and right and not any(lo <= end and hi >= start for lo, hi in left for start, end in right):
            return True
    return False


def _overlap(known, value, row):
    candidates = [value]
    if value.startswith(("full:", "domain:")):
        suffix = value.partition(":")[2]
        while suffix:
            candidates.append("domain:" + suffix)
            suffix = suffix.partition(".")[2]
    matches = []
    for candidate in set(candidates):
        for number, prior in known.get(candidate, ()):
            if not _disjoint(prior, row):
                matches.append((number, prior))
                break
    return min(matches, default=None, key=lambda pair: pair[0])


def _probe_hint(row, probe, expected, position, first_probe):
    issues = _probe_issues(row, expected, probe)
    # IP/process compile after the domain. They cannot invalidate a ready pair.
    if (row.get("ip") or row.get("process")) and not (
        position == 2 and first_probe and expected != first_probe
    ):
        issues.append("另含 IP 或进程分支")
    if position > 2:
        issues.append("优先级靠后")
    if not issues:
        return ""
    return (
        f"内置对照要求 {probe} 在前两个路由分支中单独走{EXITS[expected]}。"
        + "、".join(issues)
        + "。有意这样分流可保留。要使用对照，请打开「可选出口验证」核对。"
    )


def warnings(p):
    """Explain concrete conditions only. Labels never establish a rule's purpose."""
    rows = p["rules"]
    result = {}
    known = {}
    first_all = None
    first_probe = None
    probes = {"full:" + domain: tag for tag, domain in policy.TARGETS.items()}
    active = [i for i, r in enumerate(rows, 1) if r["enabled"] and r.get("ruleType") != 2]
    branches = 0
    for n in active:
        row = rows[n - 1]
        first_position = branches + 1
        branches += max(1, sum(bool(row.get(k)) for k in ("domain", "ip", "process")))
        tag = row["outboundTag"]
        messages = []
        if first_all:
            prior = rows[first_all - 1]
            if prior.get("ip"):
                messages.append(
                    f"第 {first_all} 条覆盖全部 IP 范围，可能遮挡本条。请核对域名解析条件和顺序。"
                )
            else:
                messages.append(
                    f"第 {first_all} 条全匹配，已遮挡本条路由。要让本条例外生效，请核对保护规则后调整顺序。"
                )
        if catchall(row):
            if n < active[-1]:
                messages.append("全匹配未放末尾。请核对后续路由，确保例外和阻断优先。")
            if tag != p["default"]:
                coverage = "全部 IP 范围" if row.get("ip") else "全部端口"
                messages.append(
                    f"本条覆盖{coverage}，走{EXITS[tag]}。命中时不会用默认的{EXITS[p['default']]}。"
                    "请核对规则顺序和默认出口。"
                )
            if not first_all or rows[first_all - 1].get("ip"):
                first_all = n
        domains = [v for v in row.get("domain", []) if not v.startswith("#")]
        for value in domains:
            match = _overlap(known, value.lower(), row)
            if match:
                other, prior = match
                old = prior["outboundTag"]
                why = "同域不同出口" if old != tag else "域名范围重叠"
                limited = any(prior.get(k) for k in ("port", "network", "protocol", "inboundTag"))
                effect = "受前条附加条件影响，可能遮挡" if limited else "先匹配，遮挡"
                if ":" in value and not value.startswith(("full:", "domain:", "keyword:")):
                    effect = "受列表或表达式影响，可能遮挡"
                messages.append(
                    f"与第 {other} 条{why}。前条走{EXITS[old]}，{effect}本条中的 {value}。请核对条件和顺序。"
                )
            if value in probes:
                hint = _probe_hint(row, value, probes[value], first_position, first_probe)
                if hint:
                    messages.append(hint)
                elif first_position == 1:
                    first_probe = probes[value]
        for value in set(domains):
            known.setdefault(value.lower(), []).append((n, row))
        if messages:
            result[n] = "".join(dict.fromkeys(messages))
    return result


def preview_domain(p, domain, port, net):
    """Conservative offline match. Stop on the first possibly matching unresolved branch."""
    name = domain.strip().lower().rstrip(".")
    require(
        re.fullmatch(r"[a-z0-9.-]{1,253}", name)
        and ".." not in name
        and 0 < port <= 65535
        and net in ("tcp", "udp"),
        "请输入单个 ASCII 域名、有效目标端口与网络",
    )
    for n, r in enumerate(p["rules"], 1):
        if not r["enabled"] or r.get("ruleType") == 2:
            continue
        if r.get("network") and r["network"] not in ("tcp", "udp", "tcp,udp", "udp,tcp"):
            return n, None
        if r.get("network") and net not in r["network"].split(","):
            continue
        if r.get("port"):
            spans = _port_ranges(r["port"])
            if not spans:
                return n, None
            if not any(start <= port <= end for start, end in spans):
                continue
        definite = False
        unknown = bool(r.get("ip") or r.get("process"))
        for val in r.get("domain", []):
            val = val.lower()
            if val.startswith("#"):
                continue
            prefix, sep, word = val.partition(":")
            if not sep:
                definite |= val in name
            elif prefix == "domain":
                definite |= word == name or name.endswith("." + word)
            elif prefix == "full":
                definite |= word == name
            elif prefix == "keyword":
                definite |= word in name
            else:
                unknown = True
        if not (r.get("domain") or r.get("ip") or r.get("process")):
            definite = True
        if definite:
            return n, None if r.get("inboundTag") or r.get("protocol") else r["outboundTag"]
        if unknown:
            return n, None
    return None, p["default"]


def preview_message(p, mode, domain, port, net):
    """Explain unresolved rows without treating a possible action as measured."""

    def show(tag):
        name = EXITS[tag]
        return name + "。预计线路为" + label(p, mode, tag) if mode and tag in policy.EXITS else name

    n, tag = preview_domain(p, domain, port, net)
    if tag:
        return (f"第 {n} 条" if n else "未匹配，使用默认出口") + "，预计走" + show(tag)

    # Trace a conditional path only. Do not look up DNS or load any local databases.
    unresolved = []
    rest = "默认出口" + show(p["default"])
    for i, row in enumerate(p["rules"][n - 1 :], n):
        matched, target = preview_domain({"rules": [row], "default": p["default"]}, domain, port, net)
        if not matched:
            continue
        if target:
            rest = f"第 {i} 条，预计走" + show(target)
            break
        reasons = []
        if row.get("ip"):
            reasons.append("局域网 IP 库" if row["ip"] == ["geoip:private"] else "目标 IP 或 IP 库")
        domains = row.get("domain", [])
        if "geosite:private" in domains:
            reasons.append("局域网域名库")
        elif any(v.startswith(("geosite:", "ext:", "regexp:")) for v in domains):
            reasons.append("域名库或表达式")
        for key, field in (("process", "进程"), ("inboundTag", "入站"), ("protocol", "协议")):
            if row.get(key):
                reasons.append(field)
        unresolved.append(f"第 {i} 条需核对" + ("、".join(reasons) or "运行条件"))
        if len(unresolved) > 3:
            return "离线无法确定实际出口。\n" + "。".join(unresolved[:3]) + "。后续仍有待核对的条件。"
    return (
        "离线无法确定实际出口。待核对的规则不代表已命中。\n"
        + "。".join(unresolved)
        + "。\n若以上条件均不匹配，将使用"
        + rest
        + "。"
    )
