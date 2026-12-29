"""Scrollable, local-only observations and read-only rule impact. No persistent IP history."""

import tkinter as tk
from datetime import datetime
from tkinter import font, ttk

import books
import editor
import egress
import verify_windows as verify
from widgets import ACCENT, MUTE, PAPER, WARN, clear, hint, line


def fields(parent, title, key, content):
    from rules_ui import _details

    return _details(parent, title, key, content)


def remember(app, state, targets, stage):
    """Keep only a small in-memory journal. Do not retain echo addresses or profile data."""
    if stage not in ("establish", "compare"):
        return
    project = app.draft.saved
    mid = state["mid"]
    mode = project["modes"][mid]
    labels = egress.labels(project)
    label = "独立对照" if stage == "establish" else "当前组合"
    items = [
        (
            labels[tag],
            f"{editor.label(project, mode, tag)}　·　{domain or '未分配'}　·　"
            + state["sample" if stage == "establish" else "comparison"][tag],
        )
        for tag, domain in targets.items()
    ]
    app.validation_history.insert(
        0,
        [
            datetime.now().strftime("%m-%d %H:%M:%S") + "　" + mode["name"] + "　·　" + label,
            ("生成版本", state["version"][:12]),
            ("当时结果", state["summary"]),
            *items,
        ],
    )
    del app.validation_history[12:]


def history(win):
    records = win.app.validation_history
    return fields(
        win,
        "本次打开期间的核验记录",
        "network_history",
        [
            ("", "仅供追溯最近 12 次核验，不代表当前加载。关闭工作台后清除。"),
            *(row for record in records for row in record),
        ],
    )


def compact(value, width=170):
    face = font.nametofont("TkDefaultFont")
    if face.measure(value) <= width:
        return value
    # Preserve the start of the label plus the protocol or unique suffix.
    suffix = value.rfind("（")
    tail = value[suffix:] if suffix > 0 and len(value) - suffix <= 10 else value[-5:]
    head = value[: -len(tail) - 1][:12]
    while head and face.measure(head + "…" + tail) > width:
        head = head[:-1]
    return head + "…" + tail


class Rows:
    """Use native read-only entries for explicit Ctrl+C, including on Windows."""

    def __init__(self, win):
        self.win = win
        head = line(win.body, style="Bar", space=(4, 0), pad=(9, 4, 26, 4))
        for i, label in enumerate(("出口与回显站", "① 独立对照 IP", "② 主 mixed 实测 IP", "本次观测")):
            head.columnconfigure(i, weight=1, uniform="col")
            ttk.Label(head, text=label, style="Bar.TLabel").grid(row=0, column=i, sticky="w")
        frame = ttk.Frame(win.body)
        frame.pack(fill="both", expand=True)
        c = self.canvas = tk.Canvas(
            frame, bg=PAPER, highlightthickness=0, width=200, height=124, yscrollincrement=5
        )
        scroll = ttk.Scrollbar(frame, orient="vertical", command=c.yview)
        scroll.pack(side="right", fill="y")
        c.pack(fill="both", expand=True)
        c.configure(yscrollcommand=scroll.set)
        self.body = ttk.Frame(c)
        self.slot = c.create_window(0, 0, window=self.body, anchor="nw")
        c.bind("<Configure>", lambda e: c.itemconfigure(self.slot, width=e.width))
        self.body.bind("<Configure>", lambda _: c.configure(scrollregion=c.bbox("all")))
        style = ttk.Style(win)
        style.configure("IP.TEntry", padding=(4, 1))
        style.configure(
            "Station.Link.TButton", anchor="w", padding=(0, 0), font=style.lookup("Accent.TLabel", "font")
        )
        self.bind_scroll(c)
        self.labels = {}

    def bind_scroll(self, widget):
        for event, delta in (("<Button-4>", -3), ("<Button-5>", 3), ("<MouseWheel>", 0)):

            def scroll(e, step=delta):
                self.canvas.yview_scroll(step or (-3 if e.delta > 0 else 3), "units")
                return "break"

            widget.bind(event, scroll, add="+")

    def focus(self, row):
        c = self.canvas
        top, bottom = row.winfo_y(), row.winfo_y() + row.winfo_height()
        height = max(self.body.winfo_height(), 1)
        if top < c.canvasy(0):
            c.yview_moveto(max(0, (top - 10) / height))
        elif bottom > c.canvasy(c.winfo_height()):
            c.yview_moveto((bottom - c.winfo_height() + 12) / height)

    def configure(self, targets, tags, mode):
        clear(self.body)
        self.labels = {}
        self.buttons = {}
        self.canvas.yview_moveto(0)
        win = self.win
        win.values = {
            key: {tag: tk.StringVar(win, value="待检查") for tag in targets}
            for key in ("sample", "comparison")
        }
        win.ips = {key: {tag: tk.StringVar(win) for tag in targets} for key in win.values}
        for tag, domain in targets.items():
            row = line(self.body, pad=(9, 3), space=0)
            for i in range(4):
                row.columnconfigure(i, weight=1, uniform="col")
            name = self.buttons[tag] = ttk.Button(
                row,
                text=compact(tags[tag]),
                style="Station.Link.TButton",
                width=0,
                command=lambda k=tag: self.impact(k),
            )
            name.grid(row=0, column=0, sticky="w", padx=(0, 4))
            hint(name, tags[tag] + "　·　查看基础线路、跳跃与关联规则")
            site = ttk.Label(row, text=domain or "未分配检测站", style="Muted.TLabel")
            site.grid(row=1, column=0, sticky="w")
            for col, field in enumerate(win.values, 1):
                e = ttk.Entry(
                    row,
                    textvariable=win.ips[field][tag],
                    width=16,
                    state="readonly",
                    style="IP.TEntry",
                    font="TkTextFont",
                    exportselection=False,
                )
                e.grid(row=0, column=col, sticky="w", padx=(0, 4))
                e.bind("<ButtonRelease-1>", lambda ev: ev.widget.selection_range(0, tk.END))
                e.bind("<FocusIn>", lambda ev, r=row: self.focus(r), add="+")
                if field == "sample":
                    ttk.Label(row, textvariable=win.values[field][tag], style="Muted.TLabel").grid(
                        row=1, column=1, sticky="w"
                    )
            alias = editor.label(win.app.draft.saved, mode, tag)
            brief = compact(alias, 184)
            hint(ttk.Label(row, text=brief, style="Muted.TLabel"), alias).grid(row=1, column=2, sticky="w")
            outcome = self.labels[tag] = ttk.Label(
                row, textvariable=win.values["comparison"][tag], style="Strong.TLabel", wraplength=172
            )
            outcome.grid(row=0, column=3, rowspan=2, sticky="w")
            name.bind("<FocusIn>", lambda e, r=row: self.focus(r), add="+")
            for widget in [row, *row.winfo_children()]:
                self.bind_scroll(widget)
            ttk.Frame(self.body, style="Strip.TFrame", height=1).pack(fill="x")
        buttons = list(self.buttons.values())

        def jump(index):
            buttons[max(0, min(index, len(buttons) - 1))].focus_set()
            return "break"

        for i, button in enumerate(buttons):
            for event, offset in (("<Up>", -1), ("<Down>", 1), ("<Prior>", -4), ("<Next>", 4)):
                button.bind(event, lambda e, j=i + offset: jump(j))
            button.bind("<Home>", lambda e: jump(0))
            button.bind("<End>", lambda e: jump(-1 + len(buttons)))

    def reveal(self, tag):
        row = self.labels[tag].master
        row.update_idletasks()
        self.focus(row)

    def styles(self):
        for tag, widget in self.labels.items():
            value = self.win.values["comparison"][tag].get()
            color = (
                ACCENT
                if value == verify.MATCH
                else WARN
                if value
                in (
                    verify.CHANGED,
                    verify.BLOCKED,
                    verify.FAILED,
                    verify.SAME,
                    verify.NO_SAMPLE,
                    verify.NO_STATION,
                    verify.UNPROVEN,
                )
                else MUTE
            )
            widget.configure(foreground=color)

    def impact(self, tag):
        win = self.win
        if win.app.busy:
            return
        p = win.app.draft.saved
        mid = win.model()["mid"]
        mode = p["modes"][mid]
        view = books.for_mode(p, mid)
        node = p["nodes"][mode["selected"][tag]]
        result = win.values["comparison"][tag].get()
        reasons = []
        if win.state_info and tag in win.state_info["protected"]:
            reasons = [
                ("本机主 mixed", verify.NO_PROOF + "。"),
                ("原生 TUN 保护", verify.guard_reason(win.state_info["guardRows"][tag]) + "。请保留保护规则。"),
                ("范围", "独立对照只使用单条线路。当前组合与真实 TUN 接管均未核实。"),
            ]
        fields(
            win,
            "线路与影响范围",
            "exit_detail",
            [
                win.tags[tag],
                ("组合", mode["name"]),
                ("基础节点", node["alias"]),
                ("协议", editor.KINDS[node["kind"]]),
                ("端口跳跃", "开启" if node["kind"] == "HY2-hop" else "关闭"),
                ("检测站", win.targets[tag] or "未分配"),
                ("观测", result),
                *reasons,
                "引用此出口的规则",
                ("", egress.impact(view, tag)),
                ("", "只列出明确引用。条件可能重叠，首条命中优先。请用试匹配核对具体网站。"),
            ],
        )
