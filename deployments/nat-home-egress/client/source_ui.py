"""Read-only source review. A separate confirmation is required to refresh a local draft."""

from tkinter.scrolledtext import ScrolledText

import egress
import nodes
from common import require
from toolbar import panel
from widgets import (
    ACCENT,
    INK,
    MUTE,
    PAPER,
    SOFT,
    WARN,
    Dialog,
    button,
    confirm,
    enable,
    grid,
    line,
    sync,
    text,
)


def confirmation(parent, changes, done):
    """Keep safety prompts visible even while scrolling a long list of affected modes."""
    reasons = {category for _, _, _, categories, _ in changes for category in categories}
    sensitive = reasons.intersection({"认证或证书 / REALITY", "入口地址", "入口端口", "来源标识"})
    note = "仅刷新本地草稿，保留原出口和组合。"
    if sensitive:
        note += "请先独立核实入口、身份与证书。"
    if any("继承全局" in v for v in reasons):
        note += "继承值随 v2rayN 全局带宽设置变化。"
    lines = [
        "　".join((alias, exit_name, "、".join(modes) or "未引用", kind, "、".join(categories)))
        for alias, exit_name, kind, categories, modes in changes
    ]
    body = "\n".join(lines) + "\n\n" + note
    if len(body) <= 300 and len(changes) <= 3 and all(len(entry[-1]) <= 3 for entry in changes):
        return confirm(parent, "核对节点变化", body, "确认更新", done, True)
    win = Dialog(parent, "核对节点变化", "confirm", 790, 470)
    win.reminder = text(win.body, note, "Warning" if sensitive else "Muted", wraplength=716)
    box = win.contents = ScrolledText(
        win.body,
        height=8,
        width=60,
        font="TkDefaultFont",
        relief="flat",
        wrap="char",
        background=PAPER,
        foreground=INK,
        spacing3=3,
        padx=6,
        pady=4,
    )
    box.tag_configure(
        "source", background=SOFT, foreground=ACCENT, font="TkHeadingFont", spacing1=6, spacing3=6
    )
    box.tag_configure("reason", foreground=WARN, spacing1=5)
    box.tag_configure("count", foreground=MUTE, spacing1=5)
    box.tag_configure("mode", lmargin1=12, lmargin2=36)
    for alias, exit_name, kind, categories, modes in changes:
        box.insert("end", f"{alias}　·　{exit_name}　·　{kind}\n", "source")
        box.insert("end", "、".join(categories) + "\n", "reason")
        box.insert("end", f"影响 {len(modes)} 个组合\n" if modes else "暂无引用\n", "count")
        for i, name in enumerate(modes, 1):
            box.insert("end", f"{i}.  {name}\n", "mode")
    box.configure(state="disabled")
    box.pack(fill="both", expand=True, pady=6)

    def accept():
        win.destroy()
        done()

    win.present("确认更新", accept)
    box.focus_set()
    return win


def review(app, parent=None):
    app.draft._check()
    project = app.draft.project
    require(project.get("location"), "请先定位 v2rayN")
    diff = nodes.audit(project)
    labels = egress.labels(project)
    win = Dialog(parent or app.root, "源节点变化", "source_changes", 895, 455)
    win.minsize(740, 380)
    active = {k for k, v in app.codes.items() if v in ("ready", "source")}
    affected = {mid for change in diff for mid in change["modes"]}
    summary = (
        f"{len(diff)} 个节点有变化　·　涉及 {len(affected)} 个组合" if diff else "草稿中的节点与当前来源一致"
    )
    if diff and active and not app.draft.dirty:
        summary += "　·　" + ("当前组合需核实" if affected & active else "当前组合未受影响")
    text(win.body, summary, "Strong")
    text(win.body, "按草稿中的线路核对。选中可更新的行，再核对变更并确认。未确认前不改文件。", "Muted")
    foot = line(win.body, side="bottom", space=(2, 0))
    detail = win.detail = text(foot, "", "Body", wraplength=660)
    text(foot, "刷新只改草稿。保存并更新后，活动副本需在 v2rayN 重启服务。", "Muted")
    table = win.table = grid(
        win.body,
        [("本地别名", 136), ("出口", 104), ("变化类别", 348), ("影响组合", 182)],
        "sources",
        many=True,
        height=4,
    )
    panel(table)
    rows, ready = [], set()
    for change in diff:
        nid = change["node"]
        item = project["nodes"][nid]
        modes = "、".join(project["modes"][k]["name"] for k in change["modes"]) or "未引用"
        categories = change["categories"]
        if not any(
            x in ("来源缺失或无法读取", "传输字段未适配", "无法转换", "节点参数无法转换") for x in categories
        ):
            ready.add(nid)
        category = "、".join(categories)
        for mode in ("继承全局", "节点指定", "Finalmask"):
            category = category.replace(f"上行带宽（{mode}）、下行带宽（{mode}）", f"上下行带宽（{mode}）")
        rows.append(
            (nid, (item["alias"], labels[item["exit"]], category, modes), "warn" if nid not in ready else "")
        )

    def details():
        from rules_ui import _details

        items = []
        for k in table.selection():
            alias, name, reason, modes = table.item(k, "values")
            items.extend([alias, ("出口", name), ("变化类别", reason), ("影响组合", modes)])
        if items:
            _details(win, "源节点变化详情", "source_details", items)

    more = button(win.actions, "查看详情", details, "Link", "source_details")

    def selected(*_):
        keys = table.selection()
        message = "没有需要刷新的节点。" if not diff else "可按 Ctrl 或 Shift 多选。"
        if keys:
            values = table.item(keys[0], "values")
            prefix = "该来源无法直接刷新，请在节点库核对或替换。" if keys[0] not in ready else ""
            message = prefix + "　".join(values) if len(keys) == 1 else f"已选择 {len(keys)} 个源节点"
        if len(message) > 80 or len(keys) > 1:
            more.pack(side="left", padx=(0, 6))
        else:
            more.pack_forget()
        detail.configure(text=message if len(message) <= 80 else message[:65] + "…")
        enable(win.accept, keys and set(keys) <= ready)

    def refresh():
        require(project is app.draft.project, "草稿已变，请重新打开")
        keys = table.selection()
        require(keys and set(keys) <= ready, "请选择可刷新的行")
        app.refresh_nodes([(k, project["nodes"][k]["source"]) for k in keys], win, selection=table.selection)

    win.present("核对并刷新所选", refresh)
    win.actions.children["cancel"].configure(text="关闭")
    table.bind("<<TreeviewSelect>>", selected)
    table.bind("<Return>", lambda _: details())
    sync(table, rows, [rows[0][0]] if rows else [])
    selected()
    table.focus_set()
    return win
