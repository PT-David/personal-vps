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
    style.configure("TButton", padding=(11, 6), borderwidth=1, relief="solid", focusthickness=1)
    for name, fg, bg, border, hover, pressed in (
        ("", INK, "#f2f6fa", "#9eafbd", "#deedea", "#c4dfda"),
        ("Primary", PAPER, ACCENT, "#00584e", "#00574e", "#003f39"),
        ("Link", "#006459", PAPER, PAPER, SOFT, "#cfe8e3"),
        ("Danger", "#972d24", "#fff2ef", "#ca8278", "#ffe1db", "#f8cdc6"),
        ("Warning", "#7a4100", "#fff6dd", "#c7944e", "#fce8b2", "#f6d691"),
    ):
        key = (name + "." if name else "") + "TButton"
        font_style = {"Primary": "bold", "Link": "underline"}.get(name, "normal")
        style.configure(
            key,
            foreground=fg,
            background=bg,
            bordercolor=border,
            lightcolor=border,
            darkcolor=border,
            font=(family, -14, font_style),
            focuscolor=PAPER if name == "Primary" else "#124e93",
        )
        outline = [("disabled", BORDER), ("focus", "#124e93"), ("active", fg)]
        style.map(
            key,
            background=[("disabled", "#e7edf1"), ("pressed", pressed), ("active", hover)],
            foreground=[("disabled", "#687886"), ("active", fg)],
            bordercolor=outline,
            lightcolor=outline,
            darkcolor=outline,
            relief=[("pressed", "sunken")],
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
        rowheight=28,
        background=PAPER,
        fieldbackground=PAPER,
        bordercolor=BORDER,
        foreground=INK,
        font=(family, -14),
    )
    style.map("Treeview", background=[("selected", "#ccebe6")], foreground=[("selected", "#063e3b")])
    style.map("Caution.Treeview", background=[("selected", "#fff0d7")], foreground=[("selected", "#803d00")])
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


# Names reused by another view (such as refresh) are matched by caption instead.
_HINTS = {
    "重新识别": "按内容重新核对导入副本。只读，结果见首页的副本状态，不会绑定或写入。",
    "check": "核对当前选择、入口嗅探、运行配置和本地监听。检查后点底部「查看入口」。不会切换节点或访问公网。",
    "primary": "按首页选中组合预览保存范围。待补写的副本请主动勾选，确认后在首页核对。",
    "save": "按正在编辑的规则集预览。核对受影响组合，待补写的副本需主动勾选。",
    "bind": "核实导入副本并授权今后更新。确认前请看记录和文件尾号，完成后到首页查看。",
    "解除绑定": "只撤销所选组合的写入权限，保留外部文件。完成后在首页核对副本状态。",
    "old_bindings": "核对当前生成版之外的写入授权。按来源、记录和尾号逐项检查，可单独解除。",
    "release_one": "只核对并解除这一项写入权限。确认后返回首页，外部文件保留。",
    "copy_path": "复制本地生成文件的路径。请在 v2rayN 手动导入，再回首页重新识别。",
    "repair": "检查上次中断的更新。确认后恢复更新前状态，完成后检查加载。",
    "restore": "只恢复所选组合的上次外部副本。需要手动重载，再回首页检查当前节点。",
    "rollback": "预览整版本地回退，外部副本不变。回退后在设置中检查可能遗留的授权。",
    "recover": "找回不同步的草稿，保留已生成版本和副本。请到规则页核对差异。",
    "discard": "放弃所有未发布草稿。只想撤销当前套的一步，请到规则页点撤销。",
    "diagnose": "检查本地项目、活动项、运行文件及监听，不请求公网。完成后点检查详情。",
    "checks": "查看最近一次本地检查的依据。没有结果时请先点只读诊断。",
    "history": "先核对可清数量和保留原因。可按组合筛查，另行确认后才清理。",
    "重新预览": "按所选范围和全库保留数量重新计算。下方显示可清数量和保留原因。不会删除文件。",
    "仅清理本次…": "再核对一次预览范围，确认后清理不可撤销。结果见设置页的存档栏。",
    "auto": "授权以后保存时按全库策略自动清理。这次只保存设置，开关状态见设置页。",
    "stop_auto": "关闭今后发布时的自动清理。存档保留，开关状态见设置页。",
    "past": "按历史归属查找旧存档。不会恢复组合，范围改变后请重新预览。",
    "常见问题": "在工作台内搜索操作说明。关闭帮助可继续编辑，草稿保留。",
    "help": "打开完整离线图解。查找某个按钮的用途，请用工作台内的常见问题。",
    "test": "先看加载和规则提示。仅主动点击联网按钮时才向指定回显站发起请求。",
}


class _Hints:
    """One non-focusing overlay per interpreter. Never resolve a Tcl-only grab as a Python widget."""

    def __init__(self, root):
        self.root = root
        self.owner = self.job = self.popup = self.key = None
        for pattern in ("<Escape>", "<ButtonPress>", "<MouseWheel>", "<FocusOut>"):
            root.bind_all(pattern, lambda e: self.hide(), add="+")

    def hide(self, owner=None):
        if owner is not None and self.owner is not owner:
            return
        self.owner = self.key = None
        if self.job is not None:
            self.root.after_cancel(self.job)
            self.job = None
        if self.popup is not None:
            self.popup.destroy()
            self.popup = None

    def schedule(self, w, key=None):
        self.hide()
        self.owner, self.key = w, key
        self.job = self.root.after(450, self.show, w, key)

    def show(self, w, key):
        self.job = None
        if self.owner is not w or not w.winfo_viewable():
            return
        win = w.winfo_toplevel()
        grab = str(w.tk.call("grab", "current", w._w))
        if grab and grab != win._w:
            return
        content = getattr(w, "_hint_text", "")
        x = w.winfo_rootx() - win.winfo_rootx()
        y = w.winfo_rooty() - win.winfo_rooty()
        height = w.winfo_height()
        if content and not key and isinstance(w, ttk.Treeview) and w.focus():
            rect = w.bbox(w.focus())
            if rect:
                y += rect[1]
                height = rect[3]
        if key:
            row, col = key
            rect = w.bbox(row, col) if w.exists(row) else None
            if not rect:
                return
            left, top, width, height = rect
            value = getattr(w, "full_cells", {}).get((row, col), str(w.set(row, col)))
            if (
                left < 0
                or left + width > w.winfo_width()
                or fonts.nametofont("TkDefaultFont", root=w).measure(value) + 14 > width
            ):
                content = value[:1000]
            x += left
            y += top
        if not content:
            return
        # place() does not affect the window size, keyboard focus or modal grabs.
        overlay = self.popup = tk.Label(
            win,
            name="quick_hint",
            text=content,
            bg=INK,
            fg=PAPER,
            padx=10,
            pady=6,
            font="TkDefaultFont",
            wraplength=max(80, min(450, win.winfo_width() - 36)),
            justify="left",
            takefocus=False,
        )
        overlay.update_idletasks()
        if self.popup is not overlay:
            return
        wide, high = overlay.winfo_reqwidth(), overlay.winfo_reqheight()
        x = max(4, min(win.winfo_width() - wide - 4, x))
        if y + height + high + 7 <= win.winfo_height():
            y += height + 3
        elif y >= high + 7:
            y -= high + 3
        else:
            self.hide()
            return
        overlay.place(x=x, y=y)
        overlay.lift()


def _tips(widget):
    root = widget._root()
    if not hasattr(root, "_hints"):
        root._hints = _Hints(root)
    return root._hints


def hint(widget, text):
    """Attach a short explanation. Focus and pointer use the same wording."""
    tips = _tips(widget)
    if not hasattr(widget, "_hint_text"):
        for event in ("<Enter>", "<FocusIn>"):
            widget.bind(event, lambda e: tips.schedule(widget), add="+")
        for event in ("<Leave>", "<Unmap>", "<Destroy>", "<ButtonPress>", "<Key>"):
            widget.bind(event, lambda e: tips.hide(widget), add="+")
    widget._hint_text = text
    return widget


def button(parent, caption, command, style=None, key=None, right=False):
    if key in ("delete", "unbind", "unbind_home", "release_one") or (
        key == "ok"
        and caption.startswith(
            ("删除", "移除", "清空", "仅清理", "确认清理", "确认从项目移除", "放弃", "解除", "确认解除")
        )
    ):
        style = "Danger"
    elif key in ("repair", "rollback", "restore", "old_bindings", "auto") or caption in (
        "确认恢复",
        "回退本地版本",
        "恢复草稿",
    ):
        style = "Warning"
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
    explanation = _HINTS.get(caption) or _HINTS.get(key)
    if explanation:
        hint(w, explanation)
    return w


def combo(parent, var, options, width=18, key=None, fn=None):
    w = ttk.Combobox(
        parent,
        values=list(options),
        textvariable=var,
        width=width,
        state="readonly",
        postcommand=_tips(parent).hide,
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
    """Show clipped cells without making another window or stealing focus."""
    tips = _tips(table)
    hint(table, "")

    def hover(e):
        row, col = table.identify_row(e.y), table.identify_column(e.x)
        key = (row, col) if row and col and col != "#0" else None
        # Windows can dispatch Enter *after* Motion. FocusIn or the generic
        # Enter handler may have replaced the pending cell with a generic hint.
        if tips.owner is not table or tips.key != key:
            tips.schedule(table, key)

    table.bind("<Enter>", hover, add="+")
    table.bind("<Motion>", hover, add="+")


def sync(t, records, select=None, reveal=False):
    """Update by ID, leaving selection and both scroll positions intact whenever possible."""
    _tips(t).hide(t)
    records = list(records)
    unchanged = getattr(t, "_rows", None) == records
    keys = [key for key, _, _ in records]
    new = set(keys)
    old = t.get_children()
    y = t.yview()[0] if old else 0
    x = t.xview()[0] if old else 0
    selected = t.selection() if select is None else select
    focus = t.focus()
    if unchanged and tuple(keys) == old:
        keep = [k for k in selected if k in new]
        if tuple(keep) != t.selection():
            t.selection_set(keep)
            if keep:
                t.focus(focus if focus in keep else keep[0])
        if reveal and keep:
            t.see(keep[0])
        if hasattr(t, "shorten"):
            t.fit_columns()
        return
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
    if hasattr(t, "shorten"):
        t.shorten(records)
    t._rows = records


class Dialog(tk.Toplevel):
    def __init__(self, parent, title, key="dialog", width=650, height=None):
        _tips(parent).hide()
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
        _tips(self).hide()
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
