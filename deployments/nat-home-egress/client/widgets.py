"""Shared Tk controls for the Windows client. No profile data or filesystem access."""

import os
import tkinter as tk
import tkinter.font as fonts
from tkinter import ttk

INK = "#172d43"
MUTE = "#4d6176"
ACCENT = "#006b60"
BG = "#f1f5f8"
PAPER = "#ffffff"
SOFT = "#e6f4f1"
WARN = "#924900"
BORDER = "#d9e3e9"


def theme(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    family = "Microsoft YaHei UI" if os.name == "nt" else "Noto Sans CJK SC"
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont"):
        fonts.nametofont(name).configure(family=family, size=-14)
    root.option_add("*TCombobox*Listbox.font", "TkDefaultFont")
    root.configure(bg=BG)
    style.configure(
        ".", background=PAPER, foreground=INK, font=(family, -14), bordercolor=BORDER, focuscolor=ACCENT
    )
    style.configure("Card.TFrame", background=PAPER)
    style.configure("Bg.TFrame", background=BG)
    style.configure("Bar.TFrame", background=SOFT)
    for name, size, color, bold, bg in (
        ("Text", 14, INK, False, PAPER),
        ("Muted", 13, MUTE, False, PAPER),
        ("Body", 14, MUTE, False, PAPER),
        ("Heading", 19, INK, True, PAPER),
        ("Title", 22, INK, True, BG),
        ("Strong", 14, INK, True, PAPER),
        ("Accent", 14, ACCENT, True, PAPER),
        ("Warning", 13, WARN, False, PAPER),
        ("Bar", 14, ACCENT, False, SOFT),
        ("Status", 13, MUTE, False, BG),
        ("Hint", 13, ACCENT, True, BG),
    ):
        style.configure(
            name + ".TLabel",
            font=(family, -size, "bold" if bold else "normal"),
            foreground=color,
            background=bg,
        )
    style.configure(
        "TButton",
        padding=(11, 6),
        font=(family, -14),
        background=PAPER,
        borderwidth=1,
        relief="flat",
        lightcolor=BORDER,
        darkcolor=BORDER,
    )
    style.map(
        "TButton",
        background=[("disabled", "#f5f7f9"), ("pressed", "#dcece9"), ("active", "#eef8f6")],
        foreground=[("disabled", "#758494")],
    )
    for name, fg, bg, border, hover in (
        ("Primary", "white", ACCENT, ACCENT, "#00534c"),
        ("Link", ACCENT, PAPER, PAPER, SOFT),
        ("Danger", "#a23226", PAPER, BORDER, "#fff0ed"),
    ):
        style.configure(
            name + ".TButton",
            foreground=fg,
            background=bg,
            bordercolor=border,
            lightcolor=border,
            darkcolor=border,
            font=(family, -14, "bold" if name == "Primary" else "normal"),
        )
        style.map(
            name + ".TButton",
            background=[("disabled", "#e7edf1"), ("pressed", hover), ("active", hover)],
            foreground=[("disabled", "#708196"), ("active", fg)],
        )
    style.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 0, 0, 0))
    style.configure(
        "TNotebook.Tab",
        padding=(17, 8),
        background=BG,
        borderwidth=0,
        foreground=MUTE,
        font=(family, -14, "bold"),
    )
    style.map("TNotebook.Tab", background=[("selected", PAPER)], foreground=[("selected", ACCENT)])
    style.configure("TCombobox", padding=4, arrowsize=14, fieldbackground=PAPER, background=PAPER)
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", PAPER)],
        selectbackground=[("readonly", PAPER)],
        selectforeground=[("readonly", INK)],
    )
    style.configure("TEntry", padding=5, fieldbackground=PAPER)
    style.configure("TCheckbutton", background=PAPER)
    style.configure(
        "Treeview",
        rowheight=31,
        background=PAPER,
        fieldbackground=PAPER,
        bordercolor=BORDER,
        foreground=INK,
        font=(family, -14),
    )
    style.map("Treeview", background=[("selected", "#ccebe6")], foreground=[("selected", "#063e3b")])
    style.configure(
        "Treeview.Heading",
        background=BG,
        foreground=MUTE,
        padding=(5, 6),
        relief="flat",
        borderwidth=0,
        font=(family, -13, "bold"),
    )
    style.configure("TScrollbar", arrowsize=13, background="#e0e9ef", troughcolor="#f6f8fa")
    style.configure("TSeparator", background=BORDER)


def line(parent, space=4, style="Card", side="top", pad=0):
    w = ttk.Frame(parent, padding=pad, style=style + ".TFrame")
    w.pack(fill="x", side=side, pady=space)
    return w


def text(parent, msg, style="Text", side=None, fill=None, **kw):
    opt = {"textvariable": msg} if isinstance(msg, tk.Variable) else {"text": msg}
    label = ttk.Label(parent, style=style + ".TLabel", anchor="w", justify="left", **opt, **kw)
    if side:
        label.pack(side=side, fill=fill or "none", expand=bool(fill), padx=(0, 8))
    else:
        label.pack(fill="x", anchor="w", pady=3)
    return label


def button(parent, caption, command, style=None, key=None, right=False):
    opts = {"name": key} if key else {}
    w = ttk.Button(
        parent,
        text=caption,
        command=command,
        width=0,
        style=(style + "." if style else "") + "TButton",
        **opts,
    )
    w.pack(side="right" if right else "left", padx=(6, 0) if right else (0, 6))
    return w


def combo(parent, var, options, width=18, key=None, fn=None):
    w = ttk.Combobox(
        parent,
        values=list(options),
        textvariable=var,
        width=width,
        state="readonly",
        **({"name": key} if key else {}),
    )
    w.pack(side="left", padx=(0, 8))
    if fn:
        w.bind("<<ComboboxSelected>>", lambda e: fn())
    return w


def entry(parent, var, width=25, key=None, expand=False):
    w = ttk.Entry(parent, textvariable=var, width=width, **({"name": key} if key else {}))
    w.pack(side="left", padx=(0, 8), fill="x" if expand else "none", expand=expand)
    return w


def enable(w, value):
    w.state(["!disabled" if value else "disabled"])


def clear(parent):
    for w in parent.winfo_children():
        w.destroy()


def grid(parent, columns, key="table", many=False, height=5):
    frame = ttk.Frame(parent)
    frame.pack(fill="both", expand=True, pady=5)
    t = ttk.Treeview(
        frame,
        name=key,
        columns=[str(i) for i in range(len(columns))],
        show="headings",
        selectmode="extended" if many else "browse",
        height=height,
    )
    y = ttk.Scrollbar(frame, orient="vertical", command=t.yview)
    x = ttk.Scrollbar(frame, orient="horizontal", command=t.xview)
    t.configure(yscrollcommand=y.set, xscrollcommand=x.set)
    for n, (title, width) in enumerate(columns):
        t.heading(str(n), text=title, anchor="w")
        t.column(str(n), minwidth=min(75, width), width=width, stretch=(width >= 95), anchor="w")
    t.tag_configure("even", background="#f7f9fb")
    t.tag_configure("warn", foreground=WARN)
    t.tag_configure("muted", foreground="#6e8193")
    t.tag_configure("good", foreground=ACCENT)
    t.grid(column=0, row=0, sticky="nsew")
    y.grid(column=1, row=0, sticky="ns")
    x.grid(column=0, row=1, sticky="ew")
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(0, weight=1)
    cell_hint(t)
    if many:

        def select_all(event):
            t.selection_set(t.get_children())
            return "break"

        t.bind("<Control-a>", select_all)
        t.bind("<Control-A>", select_all)
    return t


def cell_hint(table):
    """Make clipped cells readable even on a small screen, without changing column widths."""
    active, job, popup = None, None, None

    def hide(*_):
        nonlocal active, job, popup
        active = None
        if job:
            table.after_cancel(job)
            job = None
        if popup:
            popup.destroy()
            popup = None

    def show(row, col):
        nonlocal job, popup
        job = None
        if not table.winfo_viewable() or not table.exists(row):
            return
        rect = table.bbox(row, col)
        if not rect:
            return
        x, y, width, height = rect
        val = str(table.item(row, "values")[int(col[1:]) - 1])
        font = fonts.nametofont("TkDefaultFont")
        if font.measure(val) + 14 <= width and x >= 0 and x + width <= table.winfo_width():
            return
        popup = tk.Toplevel(table)
        popup.withdraw()
        popup.overrideredirect(True)
        popup.transient(table.winfo_toplevel())
        tk.Label(
            popup,
            text=val[:1000],
            bg=INK,
            fg=PAPER,
            font="TkDefaultFont",
            wraplength=520,
            justify="left",
            padx=10,
            pady=6,
        ).pack()
        popup.update_idletasks()
        left = max(0, min(table.winfo_screenwidth() - popup.winfo_reqwidth() - 5, table.winfo_rootx() + x))
        top = table.winfo_rooty() + y + height + 3
        if top + popup.winfo_reqheight() > table.winfo_screenheight() - 50:
            top = max(0, table.winfo_rooty() + y - popup.winfo_reqheight() - 3)
        popup.geometry(f"+{left}+{top}")
        popup.deiconify()
        popup.lift()

    def hover(e):
        nonlocal active, job
        row, col = table.identify_row(e.y), table.identify_column(e.x)
        if active == (row, col):
            return
        hide()
        if row and col and col != "#0":
            active = row, col
            job = table.after(460, show, row, col)

    table.bind("<Motion>", hover, add="+")
    for event in ("<Leave>", "<Unmap>", "<Button>", "<MouseWheel>", "<Key>", "<Destroy>"):
        table.bind(event, hide, add="+")


def sync(t, records, select=None, reveal=False):
    """Update by ID, leaving selection and both scroll positions intact whenever possible."""
    records = list(records)
    keys = [key for key, _, _ in records]
    new = set(keys)
    old = t.get_children()
    y = t.yview()[0] if old else 0
    x = t.xview()[0] if old else 0
    selected = t.selection() if select is None else select
    focus = t.focus()
    obsolete = [k for k in old if k not in new]
    if obsolete:
        t.delete(*obsolete)
    for i, (k, vals, tag) in enumerate(records):
        tags = [tag] if tag else []
        if i % 2:
            tags.insert(0, "even")
        if t.exists(k):
            t.item(k, values=tuple(vals), tags=tags)
        else:
            t.insert("", "end", iid=k, values=tuple(vals), tags=tags)
    if t.get_children() != tuple(keys):
        t.set_children("", *keys)
    selected = [k for k in selected if k in new]
    if tuple(selected) != t.selection():
        t.selection_set(selected)
    if selected:
        t.focus(focus if focus in selected else selected[0])
    t.yview_moveto(y)
    t.xview_moveto(x)
    if reveal and selected:
        t.see(selected[0])


class Dialog(tk.Toplevel):
    def __init__(self, parent, title, key="dialog", width=650, height=None):
        super().__init__(parent, name=key, bg=PAPER)
        self.withdraw()
        self.transient(parent)
        self.title(title)
        self.parent = parent
        self.body = ttk.Frame(self, padding=18)
        self.body.pack(fill="both", expand=True)
        self.actions = line(self.body, space=(12, 0), side="bottom")
        button(self.actions, "取消", self.destroy, key="cancel", right=True)
        text(self.body, title, "Heading")
        self.width = width
        self.height = height
        self.bind("<Escape>", lambda e: self.destroy() if e.widget.winfo_toplevel() == self else None)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def present(self, caption, command):
        self.accept = button(self.actions, caption, command, "Primary", "ok", True)
        self.update_idletasks()
        self.fit()
        self.deiconify()
        self.grab_set()
        self.lift()
        self.focus_set()
        return self

    def fit(self):
        self.update_idletasks()
        w = min(self.winfo_screenwidth() - 28, max(self.width, self.winfo_reqwidth()))
        h = min(self.winfo_screenheight() - 85, self.height or self.winfo_reqheight())
        left = max(
            0,
            min(
                self.winfo_screenwidth() - w,
                (self.parent.winfo_width() - w) // 2 + self.parent.winfo_rootx(),
            ),
        )
        top = max(
            8,
            min(
                self.winfo_screenheight() - h - 65,
                (self.parent.winfo_height() - h) // 2 + self.parent.winfo_rooty(),
            ),
        )
        self.geometry(f"{w}x{h}+{left}+{top}")

    def destroy(self):
        # Restore the parent modal grab after a nested prompt closes.
        parent = self.parent
        super().destroy()
        if isinstance(parent, Dialog) and parent.winfo_exists():
            parent.grab_set()
            parent.lift()


def confirm(parent, title, body, action, done, warning=False):
    dialog = Dialog(parent, title, "confirm")
    text(dialog.body, body, "Warning" if warning else "Body", wraplength=594)

    def yes():
        dialog.destroy()
        done()

    return dialog.present(action, yes)
