"""One compact conclusion. Drill down into the last local observation without rerunning it."""

import tkinter as tk
from tkinter import ttk

from inbound_check import MISMATCH, NA
from inbounds import ABSENT, NAMES, UNKNOWN
from widgets import ACCENT, BG, MUTE, PAPER, WARN, Dialog, button, hint, line, text


def footer(parent, app):
    style = ttk.Style(parent)
    name = "Evidence.TButton"
    style.configure(
        name,
        font=style.lookup("Hint.TLabel", "font"),
        foreground=ACCENT,
        background=BG,
        padding=(6, 0),
        relief="flat",
        borderwidth=0,
        focuscolor=ACCENT,
    )
    style.map(name, background=[("active", "#dcefeb")], foreground=[("active", "#004b43")])
    link = ttk.Button(parent, name="entries", width=0, style=name, command=lambda: show(app))
    return hint(link, "展开查看每个入口的嗅探、仅路由、文件与进程依据。只读，无网络请求。")


def show(app, parent=None):
    data = app.report.get("inboundCheck") if app.diagnostic_details else None
    if not data:
        app.notice("请先检查 v2rayN 当前节点。")
        return
    return Panel(app, parent or app.root, data)


def yes(value):
    return "开" if value else "关"


def ability(row, proto):
    if not isinstance(row, dict):
        return "—" if row == ABSENT else row
    if not row["enabled"] or proto not in row["protocols"]:
        return "关"
    if row["metadataOnly"]:
        return "仅读元数据"
    if proto == "QUIC" and not row.get("udp", True):
        return "UDP 关"
    return "有排除" if row["exclusions"] != ABSENT else "可读"


def explain(row):
    if not isinstance(row, dict):
        return (
            "运行文件未见此入口。请核对上方开关与文件版本。"
            if row == ABSENT
            else "当前入口证据不足，无法确认识别能力。"
        )
    if not row["enabled"]:
        return "嗅探已关。列表中的协议不会生效，传入的 IP 本身无法说明访问的网站。"
    if row["metadataOnly"]:
        return "仅读取元数据，无法从请求内容提取 TLS 域名或 HTTP Host。"
    if not row["routeOnly"]:
        return "仅路由关时仍可嗅探，识别出的域名可能替换原目标。工作台保留原设置。"
    return "仅路由开时，识别到的域名可用于分流，通常仍连接原目标。FakeDNS 还原地址时例外。"


SOURCES = (
    ("gui", "GUI 预期"),
    ("generated", "工作台生成版"),
    ("custom", "活动 Custom"),
    ("runtime", "运行文件"),
)


class Panel(Dialog):
    def __init__(self, app, parent, data):
        self.data = data
        self.previous = parent.focus_get()
        super().__init__(parent, "入口与域名识别", "inbound_details", 910)
        self.actions.children["cancel"].pack_forget()
        button(self.actions, "嗅探常见问题", lambda: app.open_faq("嗅探", self), "Link", "sniff_faq")
        button(self.actions, "复制脱敏诊断", lambda: self.copy_report(app), "Link", "copy_check")
        self.receipt = text(self.actions, "", "Muted", "left")
        # Content remains reachable on a short desktop or after resizing.
        area = ttk.Frame(self.body)
        area.pack(fill="both", expand=True)
        canvas = self.canvas = tk.Canvas(area, bg=PAPER, bd=0, highlightthickness=0, width=840, height=1)
        scroll = ttk.Scrollbar(area, command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        inner = ttk.Frame(canvas)
        frame = canvas.create_window(0, 0, window=inner, anchor="nw")

        def resize(*_):
            canvas.itemconfigure(frame, width=canvas.winfo_width())
            canvas.configure(scrollregion=canvas.bbox("all"))
            if inner.winfo_reqheight() > canvas.winfo_height():
                if not scroll.winfo_manager():
                    scroll.pack(side="right", fill="y")
            else:
                scroll.pack_forget()
                canvas.yview_moveto(0)

        canvas.bind("<Configure>", resize)
        inner.bind("<Configure>", resize)
        self.bind("<MouseWheel>", lambda e: canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        self.bind("<Prior>", lambda _: canvas.yview_scroll(-1, "pages"))
        self.bind("<Next>", lambda _: canvas.yview_scroll(1, "pages"))
        self.bind("<Button-4>", lambda _: canvas.yview_scroll(-1, "units"))
        self.bind("<Button-5>", lambda _: canvas.yview_scroll(1, "units"))
        alert = bool(data.get("switch", {}).get("label")) or any(term in data["summary"] for term in ("前置", "不一致", "核对", "未核实", "变化"))
        banner = line(inner, style="Bar" if not alert else "Bg", space=(5, 0), pad=(12, 8))
        color, bg = (WARN, BG) if alert else (ACCENT, "#e6f4f1")
        ttk.Label(banner, text=data["summary"], foreground=color, background=bg, style="Strong.TLabel").pack(
            side="left"
        )
        ttk.Label(
            banner, text="本机检查　" + app.last_check, background=bg, foreground=MUTE, style="Muted.TLabel"
        ).pack(side="right")
        text(inner, data["action"], "Body", wraplength=794)
        evidence = line(inner, space=(7, 10))
        for i, (label, value) in enumerate(
            (
                ("GUI 中的 TUN", data["guiTun"]),
                ("GUI 仅路由", data["guiRouteOnly"]),
                ("活动副本的原生 TUN", data["native"]["custom"]),
                ("运行文件的原生 TUN", data["native"]["runtime"]),
                ("同源核心", data["front"]),
            )
        ):
            evidence.columnconfigure(i, weight=1, uniform="source")
            ttk.Label(evidence, text=label, style="Muted.TLabel").grid(row=0, column=i, sticky="w")
            ttk.Label(evidence, text=value, style="Strong.TLabel").grid(
                row=1, column=i, sticky="w", pady=(2, 0)
            )

        proof = data.get("families")
        if proof and ("有" in data["native"].values() or data["guiTun"] == "原生"
                      or proof["device"] == "见在用"):
            text(inner, proof["system"], "Body", wraplength=790)
            text(inner, "xray_tun 网卡　" + proof["device"] + "　·　名称和状态不能证明接管", "Muted")
            for key, label in (("custom", "活动副本"), ("runtime", "运行文件")):
                v4, v6 = proof[key]
                text(inner, f"{label}路由配置　IPv4 {v4}　·　IPv6 {v6}", "Body")
        # Select a row with mouse or keyboard. No network or disk access on selection.
        tags = [k for k in NAMES if k == "socks" or any(isinstance(data[src][k], dict) for src, _ in SOURCES)]
        table = self.entries = ttk.Treeview(
            inner,
            name="inbounds",
            show="headings",
            height=len(tags),
            columns=tuple(map(str, range(7))),
            selectmode="browse",
        )
        for i, label in enumerate(("运行入口", "嗅探", "TLS", "HTTP", "QUIC", "仅路由", "监听进程")):
            table.heading(str(i), text=label, anchor="w")
            table.column(str(i), width=(134, 105, 95, 95, 102, 105, 127)[i], minwidth=78, anchor="w")
        table.pack(fill="x", pady=(2, 8))
        for tag in tags:
            row = data["runtime"][tag]
            enabled = yes(row["enabled"]) if isinstance(row, dict) else "无入口" if row == ABSENT else UNKNOWN
            route = yes(row["routeOnly"]) if isinstance(row, dict) else "—"
            owner = data["owners"][tag] if row != ABSENT else "—"
            table.insert(
                "",
                "end",
                iid=tag,
                values=(
                    NAMES[tag],
                    enabled,
                    ability(row, "TLS"),
                    ability(row, "HTTP"),
                    ability(row, "QUIC"),
                    route,
                    owner,
                ),
            )
        self.caption = tk.StringVar(self)
        self.note = tk.StringVar(self)
        head = line(inner, space=(6, 4))
        text(head, self.caption, "Strong", "left")
        text(head, "选中上方入口可查看对应设置", "Muted", "right")
        self.grid_rows = line(inner, space=(1, 6))
        for i, (label, size) in enumerate(
            zip(
                ("来源", "嗅探", "目标协议", "仅路由", "仅元数据", "排除项", "FakeDNS"),
                (120, 56, 198, 68, 80, 128, 150),
                strict=True,
            )
        ):
            self.grid_rows.columnconfigure(i, weight=1, minsize=size)
            ttk.Label(self.grid_rows, text=label, style="Muted.TLabel").grid(
                row=0, column=i, sticky="w", pady=2
            )
        self.cells = [
            [ttk.Label(self.grid_rows, style="Text.TLabel", anchor="w") for _ in range(7)] for _ in SOURCES
        ]
        for i, row in enumerate(self.cells, 1):
            for j, cell in enumerate(row):
                cell.grid(row=i, column=j, sticky="ew", pady=0, ipady=2)
                if i % 2:
                    cell.configure(background="#f6f8fa")
        pair = line(inner, space=(3, 4))
        for key, label in (("generatedMatch", "生成版与副本"), ("runtimeMatch", "副本与运行文件")):
            text(pair, label, "Muted", "left")
            text(pair, data[key], "Warning" if data[key] == MISMATCH else "Strong", "left").pack_configure(
                padx=(0, 24)
            )
        text(inner, self.note, "Body", wraplength=805)
        text(
            inner,
            "可读仅表示配置允许识别。只给 IP 时的实际 TLS 分流、DNS 和 TUN 接管均未核实。",
            "Muted",
            wraplength=805,
        )
        table.bind("<<TreeviewSelect>>", self.select)
        initial = "tun" if "tun" in tags and "TUN" in data["summary"] else "socks"
        table.selection_set(initial)
        table.focus(initial)
        self.select()
        self.update_idletasks()
        canvas.configure(height=inner.winfo_reqheight() + 2)
        self.present("返回", self.destroy)
        self.minsize(min(880, self.winfo_width()), min(415, self.winfo_height()))
        table.focus_set()

    def select(self, *_):
        if not self.entries.selection():
            return
        key = self.entries.selection()[0]
        self.caption.set(NAMES[key] + "的继承对照")
        note = explain(self.data["runtime"][key])
        if self.data["guiTun"] == "原生" and key in ("socks", "tun") and self.data["guiRouteOnly"] == "关":
            note = "原生 TUN 和主入口共用嗅探设置，预期仅路由开。第二入口和独立 LAN 仍按 GUI 设置。"
        self.note.set(note)
        for cells, (src, title) in zip(self.cells, SOURCES, strict=True):
            raw = self.data[src][key]
            if isinstance(raw, dict):
                fields = (
                    yes(raw["enabled"]),
                    " / ".join(raw["protocols"]) or "无",
                    yes(raw["routeOnly"]),
                    yes(raw["metadataOnly"]),
                    raw["exclusions"].replace("排除", ""),
                )
            else:
                fields = ("无入口" if raw == ABSENT else raw, "—", "—", "—", "—")
            for cell, value in zip(cells, (title, *fields, self.data[src]["fake"]), strict=True):
                cell.configure(
                    text=value,
                    foreground=WARN
                    if value in (MISMATCH, UNKNOWN, "无入口")
                    else MUTE
                    if value in ("—", NA)
                    else "#172d43",
                )

    def copy_report(self, app):
        app.copy_report()
        self.receipt.configure(text="已复制脱敏结果")

    def destroy(self):
        if self.previous and self.previous.winfo_exists() and self.focus_get():
            self.previous.focus_set()
        super().destroy()
        # The dialog can remain in a widget cycle across the next background check.
        self.caption = self.note = None
