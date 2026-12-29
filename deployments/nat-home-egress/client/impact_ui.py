"""Read-only projections of edits, drafts and the last local generation."""

import tkinter as tk
from tkinter.scrolledtext import ScrolledText
from copy import deepcopy

import books
import comparison
import editor
import matcher
import policy
from common import Refused
from widgets import WARN, Dialog, button, combo, enable, entry, line, text, ACCENT, INK, SOFT


def _change(old, new, focus, view, previous, mode, prior, proposal):
    if not new.tag or (old and not old.tag):
        answers = []
        for prefix, item in (
            ("调整前" if proposal else "最近生成版", old),
            ("调整后" if proposal else "当前", new),
        ):
            if item is None:
                continue
            if item.tag is None:
                answers.append(prefix + "暂时无法确定，" + item.path[0].reason)
            else:
                answers.append(
                    prefix + (f"第 {item.number} 条已确定命中" if item.number else "使用默认出口")
                )
        return "。".join(answers) + "。"

    if focus in view["rule_ids"] and new.number:
        i = view["rule_ids"].index(focus)
        row = view["rules"][i]
        if not row["enabled"] or row.get("ruleType") == 2:
            return f"关注的第 {i + 1} 条已停用或仅用于 DNS，不参与业务匹配。"
        if i + 1 > new.number:
            verb = "已先命中，后面的规则不再参与" if new.tag else "可能先命中，后面的规则未必生效"
            return f"第 {new.number} 条{verb}。关注的是第 {i + 1} 条。"
    if not old:
        return "仅对当前配置作出预计。"
    if old.tag != new.tag:
        return "预计动作改变　" + editor.EXITS[old.tag] + " → " + editor.EXITS[new.tag] + "。"
    same = old.row_id == new.row_id
    reason = (
        "同一条规则先命中"
        if same and new.number
        else "仍使用默认出口"
        if same
        else "最先命中的规则或默认路径改变，出口相同"
    )
    if new.tag in policy.EXITS and previous and mode:
        delta = comparison.line_delta(prior, previous, view, mode, new.tag)
        if delta.changed:
            reason += "。" + delta.note
    return reason + "。"


def show(book, parent=None, before=None, after=None, focus_id=None):
    app = book.app
    d = app.draft
    sid = d.sid
    mid = book.mid
    baseline = deepcopy(before if before is not None else app.p)
    proposed = deepcopy(after) if after is not None else None
    current = proposed if proposed is not None else baseline
    source = d.project["rule_sets"][sid]
    generated = d.saved["rule_sets"].get(sid) if d.base else None
    saved = deepcopy(books.view(d.saved, sid)) if generated else None

    def selected(p):
        item = p["modes"].get(mid)
        return item if item and item.get("rule_set") == sid else None

    mode = selected(current)
    dirty = source != generated or bool(mid and d.mode_dirty(mid))
    name = mode["name"] if mode else "未选组合"
    version = "草稿" if dirty else f"已生成 v{generated['revision']}"
    if not generated:
        version += " · 尚未生成"
    if d.warning:
        version += " · 另有不同步的草稿"
    selected_ids = book.tree.selection()
    if focus_id is None and len(selected_ids) == 1 and proposed is None:
        focus_id = selected_ids[0]

    win = Dialog(parent or app.root, "离线试匹配", "match", 832, 534)
    text(
        win.body,
        f"规则集「{d.labels()[sid]}」 · {version}　　组合「{name}」"
        + ("　 ·  调整预览，未保存" if proposed is not None else ""),
        "Strong",
        wraplength=775,
    )
    text(win.body, "仅离线估算业务路由。未模拟仅 DNS、TUN 前置保护，未核对真实加载或公网出口。", "Muted")
    issue = policy.generation_issue(current)
    win.check = tk.StringVar(win, issue or "未做完整生成校验。")
    text(win.body, win.check, "Warning" if issue else "Muted", wraplength=770)
    band = line(win.body, space=(8, 12))
    target = win.target = tk.StringVar(win)
    port = win.port = tk.StringVar(win, value="443")
    net = win.net = tk.StringVar(win, value="tcp")
    text(band, "域名或 IP", "Text", "left")
    field = entry(band, target, 25, "domain", True)
    text(band, "端口", "Text", "left")
    entry(band, port, 7, "port")
    combo(band, net, ("tcp", "udp"), 7, "net")
    headline = win.headline = tk.StringVar(win)
    summary = win.summary = tk.StringVar(win)
    bar = line(win.body, style="Bar", pad=9)
    caption = text(bar, headline, "Bar", wraplength=748)
    caption.configure(font="TkHeadingFont")
    text(win.body, summary, "Body", wraplength=770)
    details = win.body_text = ScrolledText(
        win.body,
        wrap="char",
        padx=10,
        pady=8,
        font="TkDefaultFont",
        height=5,
        width=48,
        relief="flat",
        fg=INK,
        highlightthickness=1,
        highlightbackground="#d9e3e9",
        spacing1=4,
        spacing3=3,
    )
    details.pack(fill="both", expand=True, pady=(5, 0))
    details.tag_configure("title", foreground=ACCENT, background=SOFT, spacing1=8, spacing3=5)
    details.configure(state="disabled")

    def locate():
        if not win.rid or win.rid not in app.p["rule_ids"]:
            return
        if not book.tree.exists(win.rid):
            book.clear_filter()
        book.tree.selection_set(win.rid)
        book.tree.focus(win.rid)
        book.tree.see(win.rid)
        book.tree.focus_set()
        win.destroy()

    win.locate = button(win.actions, "定位规则", locate, key="locate")
    button(win.actions, "常见问题", lambda: app.open_faq("试匹配", parent=win), "Link", "match_faq")

    def clear(*_):
        win.rid = None
        enable(win.locate, False)
        win.locate.configure(text="定位规则")
        details.configure(state="normal")
        details.delete("1.0", "end")
        details.configure(state="disabled")
        caption.configure(foreground=ACCENT)
        headline.set("")
        summary.set("请输入一个域名或单个 IPv4 / IPv6 地址。网段只能作为规则条件。")

    def display():
        clear()
        args = target.get(), port.get(), net.get()
        try:
            result = matcher.analyze(current, *args)
            conclusion = result.headline(current, mode)
        except Refused as e:
            caption.configure(foreground=WARN)
            headline.set(str(e))
            summary.set("暂时无法给出预测。请核对输入和整套规则。")
            return
        if result.tag is None:
            caption.configure(foreground=WARN)
        headline.set(conclusion if len(conclusion) <= 146 else conclusion[:143] + "…")
        details.configure(state="normal")
        # Show every outcome before the full reasoning. A long earlier table must
        # not push the previous or generated outcome hundreds of rows below it.
        reports = []

        def section(label, p, r, error=""):
            if r:
                report = r.describe(p, selected(p))
                reports.append((label, report.partition("\n")[2]))
                if work or len(conclusion) > 146:
                    details.insert("end", label + "　", "title")
                    details.insert("end", report.partition("\n")[0] + "\n")
            else:
                details.insert("end", label + "　" + error + "\n")

        earlier = None
        old_mode = None
        work = [("调整前 · " + version, baseline)] if proposed is not None else []
        if saved and dirty:
            work.append(
                (
                    f"最近生成 v{generated['revision']} · "
                    + (selected(saved)["name"] if selected(saved) else "未选组合，线路未定"),
                    saved,
                )
            )
        section("调整后 · 尚未保存" if proposed is not None else version, current, result)
        for index, (title, p) in enumerate(work):
            try:
                r = matcher.analyze(p, *args)
                section(title, p, r)
            except Refused as err:
                r = None
                section(title, p, r, str(err))
            if index == 0:
                earlier, old_mode = r, selected(p)
        for label, report in reports:
            details.insert("end", label + " · 匹配依据\n", "title")
            details.insert("end", report + "\n")
        details.configure(state="disabled")
        explanation = _change(
            earlier,
            result,
            focus_id,
            current,
            old_mode,
            mode,
            work[0][1] if work else None,
            proposed is not None,
        )
        rid = result.row_id
        if rid and rid in baseline["rule_ids"]:
            win.rid = rid
            number = baseline["rule_ids"].index(rid) + 1
            hidden = not book.tree.exists(rid)
            if parent:
                explanation += f" 返回原表后可{'清除筛选，' if hidden else ''}查看原第 {number} 条。"
                win.locate.configure(text=f"原第 {number} 条")
            else:
                win.locate.configure(text=("清除筛选并" if hidden else "") + f"定位第 {number} 条")
                enable(win.locate, True)
        elif rid:
            explanation += " 新行尚未保存。"
        summary.set(explanation)
        details.yview_moveto(0)

    for var in (target, port, net):
        var.trace_add("write", clear)
    clear()
    win.actions.children["cancel"].configure(text="返回")
    win.present("预览结果", display)
    field.bind("<Return>", lambda _: display())
    field.focus_set()
    return win
