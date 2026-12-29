"""Issue 13. Side-by-side view of in-memory configuration, independent of publication."""

import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

import comparison
import editor
import policy
from common import reason
from widgets import (
    ACCENT,
    BG,
    INK,
    MUTE,
    SOFT,
    WARN,
    Dialog,
    button,
    combo,
    entry,
    hint,
    line,
    text,
)


def column(frame, index):
    area = ScrolledText(
        frame,
        name="comparison_" + str(index),
        font="TkDefaultFont",
        relief="flat",
        wrap="word",
        width=32,
        height=8,
        padx=12,
        pady=8,
        spacing2=3,
        spacing3=4,
        bg=BG,
        fg=INK,
        exportselection=False,
    )
    area.grid(row=1, column=index, sticky="nsew", padx=(0, 6) if index == 0 else (6, 0))
    area.tag_configure("heading", foreground=ACCENT, font="TkHeadingFont", spacing1=4, spacing3=5)
    area.tag_configure("hit", foreground=ACCENT, background=SOFT, font="TkHeadingFont", spacing3=7)
    area.tag_configure("note", foreground=MUTE)
    area.tag_configure("warning", foreground=WARN)
    return area


def populate(area, side, result, expanded, links, changes, error):
    def write(content, style=""):
        area.insert("end", content + "\n", style)

    area.configure(state="normal")
    area.delete("1.0", "end")
    if error:
        write(error, "warning")
    if result and not expanded:
        write(result.headline(side.p, side.mode), "hit" if result.tag else "warning")
    if side:
        issue = policy.generation_issue(side.p)
        if issue:
            write(issue, "warning")
        write(side.title + "  ·  " + side.source, "heading")
        if not expanded:
            write(f"默认　{editor.EXITS[side.book['default']]}  ·  {side.book['domainStrategy']}")
            write(comparison.exceptions(side.rows, side.book["default"]))
            if side.mode:
                write(side.name, "heading")
                for link in side.lines:
                    write(link)
            write(side.status, "note")
            write("改规则影响　" + ("、".join(side.refs) or "暂无引用组合"))
        else:
            if result:
                write("同一目标的匹配依据", "heading")
                write(result.describe(side.p, side.mode))
            write("共享基础节点的影响", "heading")
            for scope in side.scope or ["选择具体组合后，才能核对各基础节点的引用范围。"]:
                write(scope)
            write("完整规则顺序", "heading")
            write("按唯一匹配条件对照。重复或无法可靠配对的条目，保留原序号，不推断来源。", "note")
            if not side.rows:
                write("本套暂无规则。", "warning")
            for i, row in enumerate(side.rows, 1):
                if i in links:
                    caption = f"对应另一侧第 {links[i]} 条 · {changes[i]}"
                else:
                    caption = "没有唯一对应项"
                write(caption, "heading")
                write(comparison.row_text(i, row))
    area.configure(state="disabled")
    area.yview_moveto(0)


class Compare(Dialog):
    def __init__(self, book):
        self.app = book.app
        self.choices = comparison.choices(self.app.draft.project)
        super().__init__(self.app.root, "比较规则集与组合", "compare", 922, 618)
        self.minsize(750, 490)
        self.actions.children["cancel"].pack_forget()
        self.expanded = False
        self.results = ()
        self.testing = False
        self.details = button(self.actions, "展开详情", self.toggle, key="details")
        hint(self.details, "按完整规则表查看两侧的顺序、启停、匹配依据和共享节点影响。")
        text(
            self.actions,
            "仅离线估算业务路由。未做完整生成校验，未模拟仅 DNS、TUN 前置保护或核对真实加载和出口。",
            "Muted",
            "left",
            wraplength=490,
        )
        bar = line(self.body)
        text(bar, "域名或目标 IP", "Text", "left")
        self.target = tk.StringVar(self)
        self.port = tk.StringVar(self, "443")
        self.network = tk.StringVar(self, "tcp")
        self.field = entry(bar, self.target, 18, "target", True)
        self.field.configure(exportselection=False)
        text(bar, "端口", "Text", "left")
        port = entry(bar, self.port, 6, "port")
        combo(bar, self.network, ["tcp", "udp"], 5, "network")
        self.run = button(bar, "比较同一目标", self.evaluate, key="compare_target")
        button(bar, "清空", lambda: self.target.set(""), "Link", "clear_target")
        for widget in (self.field, port):
            widget.bind("<Return>", lambda e: self.evaluate())
        self.summary = tk.StringVar(self)
        self.reason = tk.StringVar(self)
        text(self.body, self.summary, "Accent", wraplength=690)
        self.description = text(self.body, self.reason, "Body", wraplength=690)
        panel = ttk.Frame(self.body)
        panel.pack(fill="both", expand=True)
        panel.rowconfigure(1, weight=1)
        panel.columnconfigure((0, 1), weight=1, uniform="compare")
        first = (self.app.draft.sid, book.mid)
        a = next((name for name, pair in self.choices.items() if pair == first), next(iter(self.choices)))
        b = next(
            (
                name
                for name, (sid, mid) in self.choices.items()
                if sid != first[0] and bool(mid) == bool(first[1])
            ),
            next((name for name in self.choices if name != a), a),
        )
        self.left, self.right = tk.StringVar(self, a), tk.StringVar(self, b)
        for i, v in enumerate((self.left, self.right)):
            header = ttk.Frame(panel)
            header.grid(row=0, column=i, sticky="ew", pady=(4, 8), padx=(0, 6) if i == 0 else (6, 0))
            text(header, "AB"[i], "Strong", "left")
            select = combo(header, v, self.choices, 27, "compare_" + "ab"[i])
            select.pack_configure(fill="x", expand=True, padx=0)
        self.columns = [column(panel, i) for i in range(2)]
        self.traces = [
            (var, var.trace_add("write", callback))
            for var, callback in (
                (self.target, self.clear),
                (self.port, self.clear),
                (self.network, self.clear),
                (self.left, self.refresh),
                (self.right, self.refresh),
            )
        ]
        self.refresh()
        self.present("返回", self.destroy)
        self.field.focus_set()

    def clear(self, *_):
        if self.testing:
            self.testing = False
            self.refresh()

    def toggle(self):
        self.expanded = not self.expanded
        self.details.configure(text="收起详情" if self.expanded else "展开详情")
        self.refresh()

    def evaluate(self):
        self.testing = True
        self.refresh()

    def refresh(self, *_):
        self.results = ()
        self.description.configure(style="Body.TLabel")
        try:
            sides = [
                comparison.Side(self.app.draft, self.choices[v.get()], self.app.scanned, self.app.codes)
                for v in (self.left, self.right)
            ]
            diff = comparison.difference(sides[0].book, sides[1].book)
            self.summary.set(comparison.summary(*sides, diff))
        except (KeyError, ValueError, IndexError, TypeError) as exc:
            self.summary.set("暂时无法比较")
            self.reason.set(reason(exc))
            for column in self.columns:
                populate(column, None, None, False, {}, {}, reason(exc))
            return
        errors = ["", ""]
        message = "可选填同一域名、IPv4 或 IPv6，点「比较同一目标」查看两侧预计的首条命中。"
        results = [None, None]
        if self.testing:
            for i, side in enumerate(sides):
                try:
                    results[i] = side.assess(self.target.get(), self.port.get(), self.network.get())
                except (ValueError, KeyError, TypeError, IndexError) as exc:
                    errors[i] = reason(exc)
            if any(errors):
                message = "无法完整比较，请核对下方提示。"
                self.description.configure(style="Warning.TLabel")
            else:
                message = comparison.explain(*sides, *results)
                self.results = tuple(results)
        self.reason.set(message)
        for i, area in enumerate(self.columns):
            links = {v: k for k, v in diff.links.items()} if i else diff.links
            changes = {v: diff.changes[k] for k, v in diff.links.items()} if i else diff.changes
            populate(area, sides[i], results[i], self.expanded, links, changes, errors[i])

    def destroy(self):
        for var, trace in self.traces:
            var.trace_remove("write", trace)
        super().destroy()


def show(book):
    return Compare(book)
