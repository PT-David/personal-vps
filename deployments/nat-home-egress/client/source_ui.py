"""Read-only source review. A separate confirmation is required to refresh a local draft."""

from tkinter.scrolledtext import ScrolledText

import egress
import nodes
from common import require
from toolbar import panel
from widgets import Dialog, WARN, button, confirm, enable, grid, line, sync, text


def confirmation(parent, body, done):
    """Keep the full list and warning accessible for a node referenced by many modes."""
    if len(body) <= 300 and body.count("\n") <= 7:
        return confirm(parent, "核对节点变化", body, "确认更新", done, True)
    win = Dialog(parent, "核对节点变化", "confirm", 790, 470)
    box = win.contents = ScrolledText(
        win.body, height=8, width=60, font="TkDefaultFont", relief="flat", wrap="char", foreground=WARN
    )
    box.insert("1.0", body)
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
        app.refresh_nodes([(k, project["nodes"][k]["source"]) for k in keys], win)

    win.present("核对并刷新所选", refresh)
    win.actions.children["cancel"].configure(text="关闭")
    table.bind("<<TreeviewSelect>>", selected)
    table.bind("<Return>", lambda _: details())
    sync(table, rows, [rows[0][0]] if rows else [])
    selected()
    table.focus_set()
    return win
