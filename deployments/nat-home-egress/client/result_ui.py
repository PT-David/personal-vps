"""The two offline views share typography, form geometry and one scroll region."""

import tkinter as tk
from tkinter import ttk
from widgets import ACCENT, BG, BORDER, INK, MUTE, PAPER, SOFT, WARN, Dialog, button, clear, combo, entry

BLUE = "#e9f2ff"
BLUE_INK = "#174e89"
HEADER = BG
SCOPE = "只估算业务规则，不含 DNS 专用规则、TUN 前置保护、实际加载或公网出口。"


def label(parent, value, style="Text", color=INK, bg=PAPER, wrap=True):
    font = ttk.Style(parent).lookup(style + ".TLabel", "font")
    item = tk.Label(
        parent,
        text=value,
        anchor="w",
        justify="left",
        font=font,
        fg=color,
        bg=bg,
        borderwidth=0,
        highlightthickness=0,
        padx=0,
        pady=0,
    )
    if wrap:
        # Let the column determine width, then ask Tk to lay out all lines.
        item.configure(width=1, wraplength=340)

        def size(event):
            width = max(40, event.width - 2 - 2 * item.winfo_pixels(item["padx"]))
            if item.winfo_pixels(item["wraplength"]) != width:
                item.configure(wraplength=width)

        item.bind("<Configure>", size)
    return item


def paragraph(parent, value, style="Text", color=INK, top=4):
    item = label(parent, value, style, color)
    item.pack(fill="x", pady=(top, 1))
    return item


def rule(parent, gap=0):
    tk.Frame(parent, bg=BORDER, height=1).pack(fill="x", pady=gap)


def cell(table, row, col, value, style="Text", color=INK, bg=PAPER, span=1, pady=8):
    item = label(table, value, style, color, bg)
    item.configure(pady=pady)
    item.grid(row=row, column=col, columnspan=span, sticky="nsew", padx=0, pady=(0, 1))
    item.configure(padx=10)
    return item


def grid(parent, weights, top=0):
    table = tk.Frame(parent, bg=BORDER)
    table.pack(fill="x", pady=(top, 0))
    for i, weight in enumerate(weights):
        table.columnconfigure(i, weight=weight, uniform="field")
    return table


def detail(parent, title, body):
    paragraph(parent, title, "Strong", ACCENT, 12)
    paragraph(parent, body, "Body", INK, 3)


class Network(tk.StringVar):
    """Show standard acronyms in the form, keep matcher inputs lower case."""

    def set(self, value):
        super().set(value.upper())

    def get(self):
        return super().get().lower()


class ResultWindow(Dialog):
    """Keep the target, main conclusion and return actions in view when reading details."""

    def __init__(self, app, parent, title, key, action, run):
        super().__init__(parent, title, key, 900, 580)
        self.app = app
        self.minsize(670, 465)
        self.body.configure(padding=(24, 12, 24, 10))
        self.actions.pack_configure(pady=(9, 0))
        self.actions.children["cancel"].configure(text="返回")
        # This window supplies its own title row and primary action in the search form.
        for w in self.body.winfo_children():
            if w != self.actions:
                w.destroy()
        top = tk.Frame(self.body, bg=PAPER)
        top.pack(fill="x", pady=(0, 10))
        label(top, title, "Heading", wrap=False).pack(side="left")
        label(top, "离线估算", "Strong", ACCENT, wrap=False).pack(side="right")
        box = ttk.Frame(self.body, style="Bg.TFrame", padding=(12, 10, 5, 10))
        box.pack(fill="x")
        self.target = tk.StringVar(self)
        self.port = tk.StringVar(self, "443")
        self.network = self.net = Network(self, "TCP")

        def field(caption):
            label(box, caption, "Strong", INK, BG, False).pack(side="left", padx=(0, 8))

        field("域名或 IP")
        self.field = entry(box, self.target, 16, "domain" if key == "match" else "target", True)
        self.field.configure(exportselection=False)
        field("网络")
        self.network_box = combo(
            box, self.network, ("TCP", "UDP"), 5, "net" if key == "match" else "network"
        )
        field("端口")
        self.port_entry = entry(box, self.port, 6, "port")
        self.run = button(box, action, run, "Primary", "ok" if key == "match" else "compare_target")
        for edit in (self.field, self.port_entry):
            edit.bind("<Return>", lambda e: run())
        self.title_text = tk.StringVar(self)
        self.answer = tk.Frame(self.body, bg=PAPER)
        self.answer.pack(fill="x", pady=(12, 11))
        self.title_label = label(self.answer, "", "Title")
        self.title_label.configure(textvariable=self.title_text)
        self.title_label.pack(side="left", expand=True, fill="x")
        self.badge = label(self.answer, "", "Strong", ACCENT, SOFT, False)
        self.badge.configure(padx=10, pady=4)
        self.expanded = False
        self.canvas = tk.Canvas(
            self.body,
            bg=PAPER,
            bd=0,
            highlightthickness=0,
            takefocus=True,
            height=50,
            width=50,
            yscrollincrement=20,
        )
        self.scrollbar = ttk.Scrollbar(self.body, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._scrollset)
        self.canvas.pack(fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=PAPER)
        self.panel = self.canvas.create_window((0, 0), anchor="nw", window=self.inner)
        self.inner.bind("<Configure>", self._bounds)
        self.canvas.bind(
            "<Configure>", lambda e: self.canvas.itemconfigure(self.panel, width=max(1, e.width - 2))
        )
        self.canvas.bind(
            "<FocusIn>", lambda e: self.canvas.configure(highlightthickness=1, highlightcolor=ACCENT)
        )
        self.canvas.bind("<FocusOut>", lambda e: self.canvas.configure(highlightthickness=0))
        self.bind("<MouseWheel>", self._wheel, add="+")
        for sequence, n in (("<Button-4>", -3), ("<Button-5>", 3)):
            self.bind(sequence, lambda e, step=n: self._move(step, "units"))
        for sequence, n in (("<Prior>", -1), ("<Next>", 1)):
            self.bind(sequence, lambda e, step=n: self._move(step, "pages"))
        for keyname, n in (("<Up>", -1), ("<Down>", 1)):
            self.canvas.bind(keyname, lambda e, step=n: self._move(step, "units"))
        self.canvas.bind("<Home>", lambda e: self.canvas.yview_moveto(0))
        self.canvas.bind("<End>", lambda e: self.canvas.yview_moveto(1))
        self.status = tk.Frame(self.body, bg=PAPER)
        self.status.pack(fill="x", before=self.canvas, side="bottom")
        rule(self.status)
        self.check = tk.StringVar(self)
        self.note = label(self.status, "", "Muted", MUTE)
        self.note.configure(textvariable=self.check)
        self.note.pack(fill="x", pady=(7, 0))
        self.more = tk.Frame(self.inner, bg=PAPER)
        self.details = button(self.actions, "展开详情", self.toggle, key="details")
        button(
            self.actions,
            "常见问题",
            lambda: app.open_faq("试匹配" if key == "match" else "比较规则 / 组合", parent=self),
            "Link",
            key + "_faq",
        )

    def ready(self):
        self.fit()
        self.deiconify()
        self.lift()
        self.grab_set()
        self.field.focus_set()
        return self

    def _scrollset(self, start, end):
        self.scrollbar.set(start, end)
        if float(start) > 0 or float(end) < 1:
            if not self.scrollbar.winfo_manager():
                self.scrollbar.pack(side="right", fill="y", before=self.canvas)
        elif self.scrollbar.winfo_manager():
            self.scrollbar.pack_forget()

    def _bounds(self, e):
        self.canvas.configure(scrollregion=(0, 0, e.width, e.height))

    def _move(self, step, what):
        self.canvas.yview_scroll(step, what)
        return "break"

    def _wheel(self, e):
        return self._move(-3 if e.delta > 0 else 3, "units")

    def result(self, title, stamp="", warn=False, issue=""):
        self.title_text.set(title)
        self.title_label.configure(fg=WARN if warn else INK)
        if stamp:
            self.badge.configure(text=stamp)
            self.badge.pack(side="right", padx=(12, 0), before=self.title_label)
        else:
            self.badge.configure(text="")
            self.badge.pack_forget()
        self.check.set((issue or "未做完整生成校验。") + " " + SCOPE)
        self.note.configure(fg=WARN if issue else MUTE)

    def set_more(self, caption):
        self.expand_caption = caption
        self.expanded = False
        self.details.configure(text=caption)
        self.more.pack_forget()
        clear(self.more)
        self.canvas.yview_moveto(0)

    def toggle(self):
        self.expanded = not self.expanded
        if self.expanded:
            if not self.more.winfo_children():
                self.show_more()
            self.more.pack(fill="x", pady=(8, 10))
            self.details.configure(text="收起详情")
            self.update_idletasks()
            limit = max(1, self.inner.winfo_height())
            self.canvas.yview_moveto(max(0, self.more.winfo_y() - 10) / limit)
        else:
            self.more.pack_forget()
            self.details.configure(text=self.expand_caption)
            self.canvas.yview_moveto(0)
