"""User choices for independently edited rule sets, publication scope and Custom copies."""

import tkinter as tk
from tkinter.scrolledtext import ScrolledText

import books
import editor
import egress
import policy
import publish
import variant_ui
import variants
from common import require
from widgets import Dialog, button, confirm, entry, grid, hint, line, sync, text


def references(app):
    d = app.draft
    sid = d.sid
    rows = books.refs(d.project, sid)
    win = Dialog(app.root, "规则集引用", "references", 765, 430)
    text(win.body, d.labels()[sid], "Strong")
    text(win.body, f"共 {len(rows)} 个组合。修改这套规则时，下列组合会一起重新计算。", "Muted")
    options = egress.labels(app.p)
    table = grid(win.body, [("智能组合", 218), ("出口", 155), ("使用线路", 308)], key="used_by")
    routes = []
    for mid, m in editor.display_modes(app.p):
        if mid not in rows:
            continue
        for tag in options:
            if tag in m["selected"] or tag in egress.required(app.p):
                routes.append((mid + tag, (m["name"], options[tag], editor.label(app.p, m, tag)), ""))
        if not m["selected"] and not egress.required(app.p):
            routes.append((mid, (m["name"], "无代理", "本机直连或阻断"), ""))
    sync(table, routes)
    win.actions.children["cancel"].pack_forget()
    win.present("关闭", win.destroy)


def edit_set(app, action):
    d = app.draft
    book = d.project["rule_sets"][d.sid]
    titles = {"new": "新建规则集", "copy": "独立复制规则集", "rename": "重命名规则集"}
    hints = {
        "new": "从空白规则开始。请为这套规则单独新建组合，或编辑已有组合并改绑。",
        "copy": "复制当前规则、默认出口、策略和来源。后续编辑互不影响。不会复制节点或自动创建组合。",
        "rename": "只更改显示名称。组合仍引用原编号，已导入的 v2rayN 别名保持原样。",
    }
    win = Dialog(app.root, titles[action], "set_edit")
    text(win.body, hints[action], "Body", wraplength=570)
    initial = "" if action == "new" else book["name"]
    if action == "copy":
        initial = policy.copy_name(d.project["rule_sets"], initial, limit=48)
    value = tk.StringVar(value=initial)
    bar = line(win.body)
    text(bar, "规则集名称", "Text", "left")
    field = entry(bar, value, 34, "name", True)
    text(win.body, "仅在规则集重名时显示短编号。编号不会写进名称。", "Muted")

    def apply():
        if action == "rename":
            d.rename_set(value.get())
        else:
            d.add_set(value.get(), copy=action == "copy")
        win.destroy()
        app.book.reset_scope()
        app.edited("已保存规则集草稿。下一步可在首页新建组合，选择这套规则与所需线路。")
        app.book.clear_filter()

    win.present("保存到草稿", apply)
    field.focus_set()
    field.selection_range(0, "end")


def drop_set(app):
    d = app.draft
    require(not books.refs(d.project, d.sid), "仍有组合使用这套规则，请先点「查看引用」，再到首页改绑。")
    require(len(d.project["rule_sets"]) > 1, "至少保留一套规则")

    def remove():
        d.drop_set()
        app.book.reset_scope()
        app.edited("已从草稿移除规则集，可撤销。原节点和文件保持不变。")
        app.book.clear_filter()

    confirm(
        app.root,
        "移除未引用的规则集",
        "仅移除本地规则集「" + d.labels()[d.sid] + "」。保存发布前可撤销。",
        "移除规则集",
        remove,
        True,
    )


def _short(value, size=19):
    if len(value) <= size:
        return value
    if value.startswith("["):
        return value[: size - 1] + "…"
    return value[: size - 8] + "…" + value[-7:]


def _context(win, app):
    home = app.draft.project["modes"].get(app.mode_id())
    items = [
        ("首页选择", home["name"] if home else "未选择"),
        ("正在编辑", app.draft.labels()[app.draft.sid]),
        ("v2rayN 活动项", getattr(app, "active_summary", "未核对")),
    ]
    row = line(win.body, style="Bar", pad=8)
    for field, value in items:
        text(row, field + "　" + _short(value, 12), "Bar", "left", fill="x")
    return [field + "　" + value for field, value in items]


def _more(parent, content):
    """Keep long names, change explanations and file suffixes accessible from the keyboard."""

    def show():
        dialog = Dialog(parent, "查看详情", "details", 790, 495)
        box = ScrolledText(dialog.body, font="TkDefaultFont", wrap="word", relief="flat", width=74)
        box.pack(fill="both", expand=True, pady=6)
        box.insert("1.0", content())
        box.configure(state="disabled")
        dialog.actions.children["cancel"].pack_forget()
        dialog.present("返回", dialog.destroy)
        box.focus_set()

    button(parent.actions, "查看详情", show, "Link", "details")


def _changes(old, new):
    if not new:
        return "移除规则集"
    if not old:
        return "新建规则集"
    labels = []
    if new["name"] != old["name"]:
        labels.append("改名")
    if old["default"] != new["default"]:
        labels.append("默认出口变化")
    if old["domainStrategy"] != new["domainStrategy"]:
        labels.append("域名策略变化")
    if old["rules"] != new["rules"]:
        labels.append("规则变化")
    return "、".join(labels) or ("组合变化" if old == new else "记录变化")


def _rule_details(old, new, before_names=editor.EXITS, after_names=editor.EXITS):
    """Compare by stable rule ID, so a move cannot be reported as an exit change."""
    previous = dict(zip(old["rule_ids"], old["rules"]))
    current = dict(zip(new["rule_ids"], new["rules"]))
    added = len(current.keys() - previous.keys())
    removed = len(previous.keys() - current.keys())
    modified = [rid for rid in current if rid in previous and current[rid] != previous[rid]]
    if added or removed or modified:
        yield f"新增 {added} 条，移除 {removed} 条，修改 {len(modified)} 条。"
    if [k for k in previous if k in current] != [k for k in current if k in previous]:
        yield "已有规则的优先顺序发生变化，请核对重叠条件。"
    for index, (rid, rule) in enumerate(current.items(), 1):
        before = previous.get(rid)
        if not before or before == rule:
            continue
        changes = []
        if before["outboundTag"] != rule["outboundTag"]:
            start = before_names[before["outboundTag"]]
            end = after_names[rule["outboundTag"]]
            changes.append(f"目标由{start}改为{end}")
        if before["enabled"] != rule["enabled"]:
            changes.append("启用" if rule["enabled"] else "停用")
        if any(
            before.get(k) != rule.get(k)
            for k in before.keys() | rule.keys()
            if k not in ("enabled", "outboundTag")
        ):
            changes.append("条件或其他字段变化")
        if changes:
            yield f"第 {index} 条，" + "，".join(changes) + "。"


def incomplete(app, selection):
    d = app.draft
    pending = []
    for mid, mode in editor.display_modes(d.project):
        sid = mode["rule_set"]
        if sid not in selection:
            continue
        view = books.view(d.project, sid)
        for tag in egress.missing(view, mode):
            pending.append(
                (
                    mid,
                    mode["name"],
                    d.labels()[sid],
                    egress.labels(view)[tag],
                    "、".join(egress.uses(view)[tag]),
                )
            )
    if not pending:
        return False
    win = Dialog(app.root, "先补齐组合线路", "missing_routes", 810, 395)
    text(win.body, "已保留草稿，生成版和已导入的副本没有变化。", "Strong")
    text(win.body, "选中一项可直接补齐。暂时没有线路时，可先保存其他独立规则集。", "Muted")
    table = grid(
        win.body, [("组合", 185), ("规则集", 130), ("缺少线路", 140), ("受影响范围", 255)], key="missing"
    )
    sync(table, [(str(i), row[1:], "") for i, row in enumerate(pending)], ["0"])
    win.table = table

    def repair():
        choice = table.selection()
        if choice:
            mid = pending[int(choice[0])][0]
            win.destroy()
            app.tabs.select(0)
            app.paint_home(mid)
            app.mode("edit")

    table.bind("<Return>", lambda _: repair())
    win.actions.children["cancel"].configure(text="返回草稿")
    win.present("编辑所选组合", repair)
    table.focus_set()
    return True


def scope(app, focus=None):
    """Use the home selection only when explicitly invoked from home. Never move the editor."""
    d = app.draft
    groups, shared = d.pending()
    target = d.project["modes"][focus]["rule_set"] if focus else d.sid
    single = len(d.project["rule_sets"].keys() | d.saved["rule_sets"].keys()) == 1
    if single or (not shared and groups <= {target}):
        return app.preview_scope({target}, shared)
    win = Dialog(app.root, "选择本次保存范围", "scope", 875, 473)
    context = _context(win, app)
    labels = books.labels(d.project, d.saved)
    source = "首页所选组合引用" if focus else "规则页正在编辑"
    note = source + "「" + labels[target] + "」。"
    if target not in groups:
        note += "这套规则没有待保存的更改。"
    text(win.body, note, "Strong", wraplength=770)
    text(
        win.body,
        "点行或按空格勾选。未选的更改留在草稿，仅补写副本时可全部不选。",
        "Muted",
        wraplength=770,
    )
    table = grid(
        win.body, [("保存", 65), ("规则集或节点库", 188), ("草稿变更", 165), ("关联组合", 330)], "groups"
    )
    chosen = win.chosen = {target} & groups
    if shared and not d.base:
        chosen.add("shared")
    deletions = {sid for sid in groups if sid not in d.project["rule_sets"] and not books.refs(d.saved, sid)}
    if deletions == groups and not shared:
        chosen.update(deletions)
    rows = []
    for sid in sorted(groups, key=lambda k: labels[k]):
        old = d.saved["rule_sets"].get(sid)
        new = d.project["rule_sets"].get(sid)
        refs = [m["name"] for m in d.project["modes"].values() if m["rule_set"] == sid]
        if not new and not books.refs(d.saved, sid):
            rows.append((sid, labels[sid], "待完成删除，不在使用", "可单独完成，不写入 v2rayN"))
        elif not new:
            rows.append((sid, labels[sid], "移除并改绑", "请一并选择改绑后的规则集"))
        else:
            rows.append((sid, labels[sid], _changes(old, new), "、".join(refs) or "未引用"))
    if shared:
        nodes = d.project["nodes"]
        old = d.saved["nodes"]
        changed = [nid for nid in set(old) | set(nodes) if old.get(nid) != nodes.get(nid)]
        refs = editor.references(d.project, changed)
        changed_exits = d.project.get("exits") != d.saved.get("exits")
        message = (
            "、".join(
                filter(
                    None,
                    ["出口变化" if changed_exits else "", f"{len(changed)} 个节点变化" if changed else ""],
                )
            )
            or "设置变化"
        )
        rows.append(("shared", "共享出口、节点与设置", message, "、".join(refs) or "核对共享变更"))

    def draw():
        if hasattr(win, "accept"):
            win.accept.configure(
                text="核对本地删除" if chosen and chosen <= deletions else "下一步，核对副本"
            )
        sync(
            table,
            [
                (k, ("✓" if k in chosen else "□", label, msg, refs), "good" if k in chosen else "")
                for k, label, msg, refs in rows
            ],
        )

    def toggle(key):
        if key:
            chosen.symmetric_difference_update([key])
            draw()
        return "break"

    def preview():
        win.destroy()
        app.preview_scope(chosen - {"shared"}, "shared" in chosen)

    def details():
        parts = [*context, "", note]
        for key, name, message, modes in rows:
            parts.extend(
                [
                    "",
                    ("本次保存　" if key in chosen else "保留草稿　") + name,
                    "变更　" + message,
                    "组合　" + modes,
                ]
            )
        return "\n".join(parts)

    table.bind("<ButtonRelease-1>", lambda e: toggle(table.identify_row(e.y)))
    table.bind("<space>", lambda e: toggle(table.focus()))
    draw()
    if rows:
        table.focus(rows[0][0])
    _more(win, details)
    win.present("核对本地删除" if chosen and chosen <= deletions else "下一步，核对副本", preview)


class Review(Dialog):
    def __init__(self, app, plan):
        super().__init__(app.root, "确认保存与副本更新", "publish", 945, 572)
        self.app = app
        self.plan = plan
        d = app.draft
        self.project = d.candidate(plan["selection"], plan["shared"])
        self.bound = publish.managed(app.folder)
        self.labels = books.labels(self.project, d.saved)
        self.context = _context(self, app)
        groups, shared = d.pending()
        chosen = [self.labels[k] for k in plan["selection"]]
        if plan["shared"]:
            chosen.append("共享出口、节点与设置")
        self.scope = "、".join(chosen) or "核对上次生成版"
        draft_labels = books.labels(d.project, d.saved)
        deferred = [draft_labels[k] for k in sorted(groups.difference(plan["selection"]))]
        if shared and not plan["shared"]:
            deferred.append("共享出口、节点与设置")
        self.deferred = "、".join(deferred)
        text(self.body, "本次范围　" + _short(self.scope, 46), "Strong")
        if deferred:
            text(self.body, "留在草稿　" + _short(self.deferred, 46), "Muted")
        self.referenced = set().union(*plan["node_refs"].values())
        self.warnings = self._warnings()
        self.has_native = any(item["native"] for item in plan["entries"].values())
        self.manual = {
            mid for mid, item in plan["entries"].items()
            if item["native"] or item["entry"] or (self.has_native and item["dns"])
        }
        self.summary = self._summary()
        text(self.body, self.summary, "Accent", wraplength=790)
        self.effect = self._line_effects()
        if self.effect:
            text(self.body, self.effect, "Body", wraplength=785)
        if self.warnings:
            text(self.body, _short(self.warnings[0], 40) + " 请查看详情。", "Warning")
        if plan.get("deferred"):
            first = next(iter(plan["deferred"].values()))
            text(self.body, f"{len(plan['deferred'])} 份 TUN 暂缓　·　{variants.REASONS[first['reason']]}。"
                 "可先保存普通版，稍后在组合详情重新核对。", "Warning", wraplength=785)
        text(
            self.body,
            ("TUN 和待补写副本默认不选。点行或按空格选择，先核对入口与 DNS 变化。"
             if self.has_native else "点行或按空格选择副本，待补写项需手动勾选。更新活动副本后请重启服务。"),
            "Muted",
            wraplength=790,
        )
        # Even a second change to a previously postponed copy needs fresh consent.
        self.included = set(plan["eligible"]).difference(plan["backlog"], plan["outstanding"], self.manual)
        self.changes = grid(
            self.body,
            [
                ("写入", 58),
                ("智能组合", 163),
                ("生成影响", 116),
                ("节点引用", 78),
                ("规则集", 128),
                ("v2rayN 副本", 134),
                ("先前进度", 88),
            ],
            "changes",
        )
        hint(
            self.changes,
            "点行或按空格勾选。待补写的副本默认不选，确认后在首页核对，活动副本需在 v2rayN 手动重启服务。",
        )
        self.changes.bind("<ButtonRelease-1>", lambda e: self.toggle(self.changes.identify_row(e.y)))
        self.changes.bind("<space>", lambda e: self.toggle(self.changes.focus()))
        _more(self, self.details)
        self.present("确认保存", self.approve)
        self.render()
        if self.changes.get_children():
            self.changes.focus(self.changes.get_children()[0])

    def _summary(self):
        plan = self.plan
        waiting = len(set(plan["eligible"]).intersection(plan["outstanding"]))
        if plan["changed"] or plan["removed"]:
            message = f"配置变更 {len(plan['changed'])} 项，移除组合 {len(plan['removed'])} 项。"
        elif plan["creates_version"]:
            message = "仅保存改名或项目记录，线路配置不变。"
        else:
            message = "本次范围没有新变更。"
        if self.has_native or any(x["entry"] and not x["added"] for x in plan["entries"].values()):
            entry_count = sum(x["entry"] for x in plan["entries"].values())
            dns_count = sum(x["dns"] for x in plan["entries"].values())
            keep = len(plan["entries"]) - len(plan["changed"])
            message = (f"本地变更 {len(plan['changed'])} 份，保留 {keep} 份，移除 {len(plan['removed'])} 份"
                       f"　·　入口变化 {entry_count} 份，DNS 变化 {dns_count} 份。")
        if waiting:
            message += f"此前有 {waiting} 份待补写。"
        if self.referenced:
            message += f"节点库变更涉及 {len(self.referenced)} 个组合。"
        return message

    def _line_effects(self):
        """Show the first changed exit for an existing combination before confirmation."""
        affected = {}
        previous = self.app.draft.saved["modes"]
        for mid, mode in editor.display_modes(self.project):
            if mid not in previous:
                continue
            for tag, nid in mode["selected"].items():
                if previous[mid]["selected"].get(tag) != nid or nid in self.plan["node_refs"]:
                    affected.setdefault((mode["rule_set"], tag), mid)
        if not affected:
            return ""
        (_, tag), mid = next(iter(affected.items()))
        view = books.for_mode(self.project, mid)
        prefix = _short(egress.labels(view)[tag], 14)
        other = f" 等 {len(affected)} 处，详见「查看详情」" if len(affected) > 1 else ""
        return f"{prefix}　·　{_short(egress.impact(view, tag), 49)}{other}"

    def _warnings(self):
        result = []
        for sid, diff in self.plan["rule_sets"].items():
            if sid not in self.project["rule_sets"]:
                continue
            name = self.labels[sid]
            for action in diff["removed_protection"]:
                result.append(
                    f"「{name}」不再有启用的{editor.EXITS[action]}规则。原先命中的流量可能改走其他出口，"
                    "请返回规则页核对原有保护。"
                )
            for i, message in editor.warnings(books.view(self.project, sid)).items():
                result.append(f"「{name}」第 {i} 条。{message}")
        return result

    def _rows(self):
        plan = self.plan
        for mid, m in editor.display_modes(self.project):
            allowed = mid in plan["eligible"]
            picked = mid in self.included
            changed = mid in plan["changed"]
            assigned = mid in self.bound
            held = mid in plan.get("deferred", {})
            if held:
                status = "冻结旧副本" if assigned else "旧版暂停导入"
            elif picked:
                status = "本次写入"
            elif allowed:
                status = "仅生成，暂不写入" if changed else "暂不写入"
            elif assigned:
                status = "已一致"
            else:
                status = "仅生成，未绑定" if changed else "未绑定"
            entry = plan["entries"][mid]
            effect = "本次变更" if changed else "配置不变"
            if self.has_native or (entry["entry"] and not entry["added"]):
                direction = "TUN" if entry["native"] else "普通"
                impact = "＋".join(k for k, val in (("入口",entry["entry"]),("DNS",entry["dns"])) if val)
                effect = direction + " " + (impact or ("更新" if changed else "不变"))
            yield (
                mid,
                (
                    "✓" if picked else "□" if allowed else "—",
                    m["name"],
                    "TUN 待核对" if held else effect,
                    "涉及" if mid in self.referenced else "—",
                    self.labels[m["rule_set"]],
                    status,
                    "待补写" if mid in plan["outstanding"] else "—",
                ),
                "good" if picked else "warn" if allowed or held else "",
            )
        for mid in plan["removed"]:
            m = self.app.draft.saved["modes"][mid]
            yield (mid, ("—", m["name"], "本次移除", "—", self.labels[m["rule_set"]], "无写入", "—"), "warn")

    def details(self):
        plan = self.plan
        saved = self.app.draft.saved
        parts = [
            *self.context,
            "",
            "本次范围　" + self.scope,
            "留在草稿　" + (self.deferred or "无"),
            self.summary,
            *self.warnings,
        ]
        for sid in plan["selection"]:
            old, new = (p["rule_sets"].get(sid) for p in (saved, self.project))
            msg = _changes(old, new) if sid in plan["rule_sets"] else "规则内容不变"
            parts.extend(["", "规则集　" + self.labels[sid], msg])
            if new:
                parts.append(
                    f"版本 {new['revision']}，共 {len(new['rules'])} 条规则，默认走{egress.labels(self.project, True)[new['default']]}。"
                )
                if old and old["rules"] != new["rules"]:
                    parts.extend(
                        _rule_details(
                            old, new, egress.labels(saved, True), egress.labels(self.project, True)
                        )
                    )
                if old and old["domainStrategy"] != new["domainStrategy"]:
                    parts.append(
                        "域名策略由 " + old["domainStrategy"] + " 改为 " + new["domainStrategy"] + "。"
                    )
        old_names, new_names = egress.labels(saved), egress.labels(self.project)
        for key in sorted(old_names.keys() | new_names.keys()):
            if old_names.get(key) != new_names.get(key):
                parts.append("出口　" + old_names.get(key, "新增") + " → " + new_names.get(key, "移除"))
        for nid, refs in plan["node_refs"].items():
            node = self.project["nodes"].get(nid) or saved["nodes"][nid]
            names = [self.project["modes"][mid]["name"] for mid in refs]
            parts.extend(["", "基础节点　" + node["alias"], "引用组合　" + ("、".join(names) or "无")])
        for mid, (_, name, change, _, label, status, prior), _tag in self._rows():
            parts.extend(
                ["", "智能组合　" + name, "规则集　" + label, "生成影响　" + change, "副本　" + status]
            )
            current = self.project["modes"].get(mid)
            if current:
                details = plan["entries"][mid]
                if mid in plan.get("deferred", {}):
                    parts.append("待核对　" + variants.hold_notice(plan["deferred"][mid]))
                direction = "TUN 版" if details["native"] else "普通版"
                old_versions = plan["stamps"].get(mid, {})
                if old_versions.get("local_stamp"):
                    parts.append("原本地版本　" + variant_ui.stamp(old_versions["local_stamp"]))
                if mid in self.bound:
                    parts.append("当前绑定副本　" + variant_ui.stamp(old_versions.get("copy_stamp")))
                parts.append(f"入口　{direction} · " + ("有变化" if details["entry"] else "不变") +
                             "　　DNS　" + ("有变化" if details["dns"] else "不变"))
                if details["native"]:
                    v4, v6 = details["routes"]
                    parts.append(f"路由配置　IPv4 {v4}　·　IPv6 {v6}")
                    parts.append("原生保护优先。更新活动副本后，请在隔离环境重载并复核网卡。")
                previous = saved["modes"].get(mid, {}).get("selected", {})
                for tag in current["selected"]:
                    if (
                        current["selected"][tag] != previous.get(tag)
                        or current["selected"][tag] in plan["node_refs"]
                    ):
                        parts.extend(
                            [
                                "线路　" + new_names[tag] + "　" + editor.label(self.project, current, tag),
                                "明确引用　" + egress.impact(books.for_mode(self.project, mid), tag),
                                "按顺序匹配，实际命中请用试匹配核对。",
                            ]
                        )
                for tag in previous.keys() - current["selected"].keys():
                    parts.append("不再使用　" + old_names[tag])
            if prior != "—":
                parts.append("先前进度　" + prior)
            if mid in self.bound:
                parts.append("已授权的文件尾号　" + self.bound[mid]["file"][-13:])
        return "\n".join(parts)

    def render(self):
        sync(self.changes, list(self._rows()))
        action = "确认保存本地版本" if self.plan["creates_version"] else "完成核对，不新增版本"
        self.accept.configure(text=f"确认写入 {len(self.included)} 份副本" if self.included else action)

    def toggle(self, mid):
        if mid in self.plan["eligible"]:
            self.included.symmetric_difference_update([mid])
            self.render()
        return "break"

    def approve(self):
        self.app.draft._check()
        self.destroy()
        if not self.plan["creates_version"] and not self.included:
            self.app.notice(
                "未写入任何副本，待补写项仍保留。" if self.plan["eligible"] else "本次范围没有变更。"
            )
            return
        self.app.write_plan(self.plan, sorted(self.included))
