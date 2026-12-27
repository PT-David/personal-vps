"""User choices for independently edited rule sets, publication scope and Custom copies."""

import tkinter as tk

import books
import editor
import publish
from common import require
from widgets import Dialog, confirm, entry, grid, line, sync, text


def references(app):
    d = app.draft
    sid = d.sid
    rows = books.refs(d.project, sid)
    win = Dialog(app.root, "规则集引用", "references", 765, 430)
    text(win.body, d.labels()[sid], "Strong")
    text(win.body, f"共 {len(rows)} 个组合。修改这套规则时，下列组合会一起重新计算。", "Muted")
    table = grid(win.body, [("智能组合", 230), ("莱卡云", 210), ("家宽", 210)], key="used_by")
    sync(
        table,
        [
            (mid, (m["name"], editor.label(app.p, m, "LC"), editor.label(app.p, m, "HOME")), "")
            for mid, m in editor.display_modes(app.p)
            if mid in rows
        ],
    )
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
    value = tk.StringVar(
        value="" if action == "new" else book["name"] + (" 副本" if action == "copy" else "")
    )
    bar = line(win.body)
    text(bar, "规则集名称", "Text", "left")
    field = entry(bar, value, 34, "name", True)
    text(win.body, "同名规则集可用名称后的编号区分。", "Muted")

    def apply():
        if action == "rename":
            d.rename_set(value.get())
        else:
            d.add_set(value.get(), copy=action == "copy")
        win.destroy()
        app.book.reset_scope()
        app.edited("已保存规则集草稿。下一步可在首页新建组合，选择这套规则与两个基础节点。")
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


def scope(app):
    """Do not implicitly accept other sets' unfinished edits or old pending file changes."""
    d = app.draft
    groups, shared = d.pending()
    single = len(d.project["rule_sets"].keys() | d.saved["rule_sets"].keys()) == 1
    if single or (not shared and groups <= {d.sid}):
        return app.preview_scope({d.sid}, shared)
    win = Dialog(app.root, "选择本次发布范围", "scope", 860, 465)
    text(win.body, "只把勾选的草稿带入本地版本。其余继续保留，使用上次生成的内容。", "Body", wraplength=780)
    text(
        win.body,
        "点行勾选。共享节点有改动时，下一步会列出引用它的组合。仅补写上次副本可全部不勾选。",
        "Muted",
        wraplength=780,
    )
    table = grid(
        win.body, [("发布", 62), ("规则集或节点库", 210), ("草稿变更", 134), ("关联组合", 320)], "groups"
    )
    chosen = {d.sid} & groups
    if shared and not d.base:
        chosen.add("shared")
    labels = {**books.labels(d.saved), **d.labels()}
    rows = []
    for sid in sorted(groups, key=lambda k: labels[k]):
        old = d.saved["rule_sets"].get(sid)
        new = d.project["rule_sets"].get(sid)
        msg = "已移除" if not new else ("新建" if not old else "规则或组合变化")
        refs = [m["name"] for m in d.project["modes"].values() if m["rule_set"] == sid]
        rows.append((sid, labels[sid], msg, "、".join(refs) or "未引用"))
    if shared:
        nodes = d.project["nodes"]
        old = d.saved["nodes"]
        changed = [nid for nid in set(old) | set(nodes) if old.get(nid) != nodes.get(nid)]
        refs = editor.references(d.project, changed)
        rows.append(
            ("shared", "共享节点与安装设置", f"{len(changed)} 个节点变化", "、".join(refs) or "核对全局依赖")
        )

    def draw():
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

    def preview():
        win.destroy()
        app.preview_scope(chosen - {"shared"}, "shared" in chosen)

    table.bind("<ButtonRelease-1>", lambda e: toggle(table.identify_row(e.y)))
    table.bind("<space>", lambda e: toggle(table.focus()))
    draw()
    win.present("下一步 · 核对影响", preview)


class Review(Dialog):
    def __init__(self, app, plan):
        super().__init__(app.root, "保存并更新智能节点", "publish", 955, 570)
        self.app = app
        self.plan = plan
        d = app.draft
        self.project = d.candidate(plan["selection"], plan["shared"])
        self.bound = publish.managed(app.folder)
        labels = {**books.labels(d.saved), **d.labels()}
        chosen = "、".join(labels[k] for k in plan["selection"])
        if plan["shared"]:
            chosen += ("、" if chosen else "") + "共享节点与设置"
        text(self.body, "本次范围　" + (chosen or "仅核对已生成版本"), "Strong", wraplength=890)
        diff = plan["rules"]
        impact = (
            f"规则共 {diff['before']} → {diff['after']} 条　 ·　 本次配置变化 {len(plan['changed'])} 个　 ·　 "
            f"此前待补写 {len(plan['backlog'])} 个　 ·　 移除组合 {len(plan['removed'])} 个"
        )
        text(self.body, impact, "Body")
        self.referenced = set().union(*plan["node_refs"].values())
        if self.referenced:
            text(
                self.body, f"共享节点变更涉及 {len(self.referenced)} 个组合，见下表「节点引用」列。", "Muted"
            )
        risk = "、".join(editor.EXITS[k] for k in diff["removed_protection"])
        if risk:
            text(self.body, "部分规则集已移除或停用原有保护类别　" + risk + "。请核对。", "Warning")
        if any(
            editor.warnings(books.view(self.project, sid))
            for sid in plan["selection"]
            if sid in self.project["rule_sets"]
        ):
            text(self.body, "所选规则集有需留意的匹配项，可返回规则页查看。", "Warning")
        text(
            self.body,
            "点行选择要写入的副本。未勾选的变更只生成到本机，以后可以补写。仅在更新活动副本后才需要在 v2rayN 手动重启服务。",
            "Muted",
            wraplength=875,
        )
        self.included = set(plan["eligible"]) - set(plan["backlog"])
        if not plan["creates_version"]:
            self.included = set(plan["eligible"])
        self.changes = grid(
            self.body,
            [
                ("写入", 52),
                ("智能组合", 167),
                ("生成影响", 112),
                ("节点引用", 78),
                ("规则集", 156),
                ("v2rayN 副本", 143),
                ("文件尾号", 121),
            ],
            "changes",
        )
        self.changes.bind("<ButtonRelease-1>", lambda e: self.toggle(self.changes.identify_row(e.y)))
        self.changes.bind("<space>", lambda e: self.toggle(self.changes.focus()))
        self.present("确认保存", self.approve)
        self.render()

    def render(self):
        plan = self.plan
        labels = books.labels(self.project)
        rows = []
        for mid, m in editor.display_modes(self.project):
            allowed = mid in plan["eligible"]
            picked = mid in self.included
            change = "此前待更新" if mid in plan["backlog"] else "配置不变"
            if mid in plan["changed"]:
                change = "本次变更" + (" · 曾欠更新" if mid in plan["outstanding"] else "")
            status = (
                "本次写入"
                if picked
                else "暂不写入"
                if allowed
                else "已一致"
                if mid in self.bound
                else "未绑定"
            )
            sid = m["rule_set"]
            rev = self.project["rule_sets"][sid]["revision"]
            rows.append(
                (
                    mid,
                    (
                        "✓" if picked else "□" if allowed else "—",
                        m["name"],
                        change,
                        "涉及" if mid in self.referenced else "—",
                        labels[sid] + f" · v{rev}",
                        status,
                        self.bound[mid]["file"][-13:] if mid in self.bound else "—",
                    ),
                    "good" if picked else "warn" if allowed else "",
                )
            )
        for mid in plan["removed"]:
            m = self.app.draft.saved["modes"][mid]
            rows.append((mid, ("—", m["name"], "本次移除", "—", "—", "无写入", "—"), "warn"))
        sync(self.changes, rows)
        action = "确认保存本地版本" if plan["creates_version"] else "完成核对 · 不新增版本"
        self.accept.configure(text=f"确认更新 {len(self.included)} 个智能节点" if self.included else action)

    def toggle(self, mid):
        if mid in self.plan["eligible"]:
            self.included.symmetric_difference_update([mid])
            self.render()

    def approve(self):
        self.app.draft._check()
        self.destroy()
        self.app.write_plan(self.plan, sorted(self.included))
