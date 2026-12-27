"""Private draft and rule editing on top of the P3D.2 project. No v2rayN writes."""

import re
import uuid
from collections import Counter
from copy import deepcopy
from pathlib import Path

import policy
import publish
from common import atomic, digest, file_json, require, transaction

EXITS = {"LC": "莱卡云出口", "HOME": "家宽出口", "direct": "本机直连", "block": "阻断"}
KINDS = {"HY2": "固定 HY2", "HY2-hop": "跳跃 HY2", "VLESS": "VLESS"}
BUILTIN = {"proxy": "LC", "direct": "direct", "block": "block"}


def row_id():
    return uuid.uuid4().hex


def prepare(p):
    """Keep original v2rayN IDs intact, even when missing or duplicated."""
    require(p["schema"] == 3, "不支持该草稿版本，请保留原目录并核对工具版本")
    if "rule_ids" not in p:
        p["rule_ids"] = [digest([position, row])[:32] for position, row in enumerate(p["rules"])]
        p["origins"] = {i: {"kind": "旧版本地规则"} for i in p["rule_ids"]}
    ids = p["rule_ids"]
    require(
        len(set(ids)) == len(ids) == len(p["rules"])
        and set(ids) == set(p["origins"])
        and all(isinstance(i, str) and re.fullmatch("[a-f0-9]{32}", i) for i in ids),
        "草稿中的规则标识不一致，停止更新。请从上次生成版恢复",
    )
    return p


class Draft:
    """One atomic file, one durable undo point plus a bounded in-memory edit history."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.path = self.folder / "draft.json"
        self.history = []
        self.reload()

    def reload(self, ignore_draft=False):
        self.base = publish.state(self.folder)["active"]
        self.history = []
        p = policy.project()
        self.info = {}
        if self.base:
            _, p, self.info = publish.current(self.folder)
        self.clean = digest(prepare(p))
        self.p = p
        self.token = None
        self.warning = ""
        if self.path.exists():
            doc = file_json(self.path)
            self.token = digest(doc)
            if ignore_draft:
                self.discard()
            elif doc["base"] == self.base:
                self.p = prepare(doc["project"])
                if doc.get("undo"):
                    self.history = [prepare(doc["undo"])]
            elif digest(doc["project"]) != self.info.get("project"):
                self.warning = "发现与生成版不同步的草稿。请先到设置选择恢复草稿或放弃草稿。"

    @property
    def dirty(self):
        return digest(self.p) != self.clean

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
            self.path.unlink(missing_ok=True)
        self.token = None
        self.warning = ""
        self.history = []

    def recover(self):
        require(self.warning, "没有待恢复草稿")
        p = prepare(file_json(self.path)["project"])
        self.change(p, recover=True)
        self.warning = ""

    def change(self, project, undo=False, recover=False):
        require(not self.warning or recover, "先在设置中处理不同步的草稿")
        prepare(project)
        if project == self.p and not recover:
            return
        history = self.history[:-1] if undo else [*self.history[-14:], self.p]
        doc = dict(base=self.base, project=project, utc=publish.now(), undo=history[-1] if history else None)
        with transaction(self.folder):
            self._check()
            atomic(self.path, doc)
        self.token = digest(doc)
        self.history = history
        self.p = project

    def undo(self):
        require(self.history, "还没有可撤销的编辑")
        self.change(self.history[-1], undo=True)

    def after_publish(self):
        # A crash here is benign: a matching newly published draft is recognised at startup.
        with transaction(self.folder):
            require(
                not self.path.exists() or digest(file_json(self.path)) == self.token,
                "其他窗口已有新草稿，请重新打开工具核对",
            )
            self.path.unlink(missing_ok=True)
        self.reload()


def label(p, mode, tag):
    if tag not in policy.EXITS:
        return EXITS[tag]
    if not mode:
        return EXITS[tag] + " · 待选组合"
    node = p["nodes"][mode["selected"][tag]]
    return KINDS[node["kind"]] + " · " + node["alias"]


def display_modes(p):
    order = {"智能 VLESS": 0, "智能 HY2": 1, "智能 HY2-hop": 2}
    return sorted(
        p["modes"].items(), key=lambda item: (order.get(item[1]["name"], 3), item[1]["name"].casefold())
    )


def templates(p):
    sample = deepcopy(p)
    added = policy.presets(sample)
    return [m for mid, m in display_modes(sample) if mid in added]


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


def warnings(p):
    rows = p["rules"]
    result = {}
    known = {}
    first_all = None
    tests = []
    for n, r in enumerate(rows, 1):
        if not r["enabled"] or r.get("ruleType") == 2:
            continue
        tag = r["outboundTag"]
        messages = []
        if first_all:
            messages.append(f"前面第 {first_all} 条全匹配，可能遮挡")
        if catchall(r):
            if n < len(rows):
                messages.append("全匹配未放末尾")
            if tag != p["default"]:
                messages.append("全匹配可能覆盖默认出口")
            first_all = first_all or n
        for val in r.get("domain", []):
            val = val.lower()
            if val.startswith("#"):
                continue
            parent = None
            if val.startswith(("full:", "domain:")):
                suffix = val.partition(":")[2]
                while suffix:
                    found = known.get("domain:" + suffix)
                    if found and found[0] != n:
                        parent = found
                        break
                    suffix = suffix.partition(".")[2]
            other, old = known.get(val, parent or (None, None))
            if other and other != n:
                if tag != old:
                    messages.append(f"与第 {other} 条同域不同出口，可能冲突")
                else:
                    messages.append(f"第 {other} 条域名范围重叠，可能遮挡")
            known.setdefault(val, (n, tag))
        if re.search("测试|測試|检测|核对|\\btest\\b", r.get("remarks", ""), re.I) or any(
            v in {"full:" + s for s in policy.TARGETS.values()} for v in r.get("domain", [])
        ):
            tests.append(n)
        if messages:
            result[n] = "，".join(dict.fromkeys(messages))
    if tests and len(tests) < len(rows):
        for n in tests:
            result[n] = ("疑似测试与业务混用 " + result.get(n, "")).strip()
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
            try:
                parts = [list(map(int, slot.split("-"))) for slot in r["port"].split(",")]
                if not all(1 <= len(part) <= 2 and 0 <= part[0] <= part[-1] <= 65535 for part in parts):
                    return n, None
                if not any(part[0] <= port <= part[-1] for part in parts):
                    continue
            except ValueError:
                return n, None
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
