"""Compact workbench controls. Commands, keyboard traversal and hints remain native ttk."""

from pathlib import Path
import tkinter as tk
from tkinter import ttk

from widgets import ACCENT, BG, INK, MUTE, PAPER, SOFT, button, hint

ICONS = (
    "add edit copy trash list save check more file info import export layers compare "
    "undo help links folder pulse route home sliders search up down"
).split()


def icon(widget, name, color=0):
    root = widget._root()
    if not hasattr(root, "_icons"):
        root._atlas = tk.PhotoImage(master=root, file=str(Path(__file__).with_name("images") / "tools.png"))
        root._icons = {}
    key = (name, color)
    if key not in root._icons:
        x, y = 20 * ICONS.index(name), 20 * color
        tile = tk.PhotoImage(master=root, width=20, height=20)
        tile.tk.call(str(tile), "copy", str(root._atlas), "-from", x, y, x + 20, y + 20)
        root._icons[key] = tile
    return root._icons[key]


def install(root):
    style = ttk.Style(root)
    style.configure("Strip.TFrame", background="#edf5f6")
    for name, fg, bg, hover in (
        ("Tool", INK, PAPER, "#eaf0f5"),
        ("Action", ACCENT, PAPER, SOFT),
        ("Remove", "#a12e28", PAPER, "#ffedeb"),
        ("Quiet", MUTE, BG, "#e2eaf0"),
        ("Check", ACCENT, "#edf5f6", "#dceeea"),
        ("Subtle", ACCENT, SOFT, "#d2ebe6"),
    ):
        key = name + ".TButton"
        style.configure(
            key,
            foreground=fg,
            background=bg,
            bordercolor=bg,
            lightcolor=bg,
            darkcolor=bg,
            padding=(7, 4),
            borderwidth=1,
            relief="flat",
            focusthickness=1,
            focuscolor="#185a91",
        )
        style.map(
            key,
            foreground=[("disabled", "#8694a3"), ("active", fg)],
            background=[("disabled", bg), ("pressed", "#d9e7ed"), ("active", hover)],
            bordercolor=[("disabled", bg), ("focus", "#185a91"), ("active", hover)],
            lightcolor=[("disabled", bg), ("active", hover)],
            darkcolor=[("disabled", bg), ("active", hover)],
        )
    style.configure("Bar.Primary.TButton", padding=(12, 5))
    style.configure("Strip.TLabel", foreground=INK, background="#edf5f6")
    style.configure(
        "Stamp.TLabel", foreground=MUTE, background="#edf5f6", font=style.lookup("Muted.TLabel", "font")
    )
    style.configure(
        "Pick.TLabel", foreground=ACCENT, background=PAPER, font=style.lookup("Strong.TLabel", "font")
    )
    style.configure(
        "Group.TLabel", foreground=INK, background=PAPER, font=style.lookup("Strong.TLabel", "font")
    )
    style.configure(
        "Summary.TLabel", foreground=MUTE, background=PAPER, font=style.lookup("Muted.TLabel", "font")
    )
    style.configure("Panel.Treeview", rowheight=32, borderwidth=0, relief="flat")
    style.configure("Panel.Treeview.Heading", background="#f2f5f9", padding=(6, 6), borderwidth=0)
    style.map("Panel.Treeview", background=[("selected", "#dff1ef")], foreground=[("selected", "#064f49")])

    # Keep the home panel row height, header and padding in both states.
    style.map("Caution.Panel.Treeview", background=[("selected", "#fff0d7")], foreground=[("selected", "#803d00")])

    # A flat tab strip rather than the platform theme's staggered tab borders.
    def swatch(bg, top):
        image = tk.PhotoImage(master=root, width=196, height=48)
        image.put(bg, to=(0, 0, 196, 48))
        image.put(top, to=(0, 0, 196, 3))
        return image

    root._tab_images = [swatch(BG, BG), swatch(PAPER, ACCENT), swatch("#e5edf3", "#e5edf3")]
    normal, selected, hover = root._tab_images
    if "Nav.tab" not in style.element_names():
        style.element_create(
            "Nav.tab",
            "image",
            normal,
            ("selected", selected),
            ("active", hover),
            # Preserve the requested size and the three-pixel selection line. The
            # original 2x2 centre tile caused thousands of draws per expose.
            border=(2, 3, 2, 2),
            width=6,
            height=7,
            sticky="nswe",
        )
    style.layout(
        "Nav.TNotebook.Tab",
        [
            (
                "Nav.tab",
                dict(
                    sticky="nswe",
                    children=[
                        (
                            "Notebook.padding",
                            dict(
                                sticky="nswe",
                                children=[
                                    (
                                        "Notebook.focus",
                                        dict(sticky="nswe", children=[("Notebook.label", dict(sticky=""))]),
                                    )
                                ],
                            ),
                        )
                    ],
                ),
            )
        ],
    )
    style.configure("Nav.TNotebook.Tab", padding=(17, 6), expand=(0, 0, 0, 0))
    style.map(
        "Nav.TNotebook.Tab",
        expand=[("selected", (0, 0, 0, 0))],
        foreground=[("selected", ACCENT), ("!selected", MUTE)],
    )
    style.layout("Nav.TNotebook", [("Notebook.client", dict(sticky="nsew"))])
    style.configure("Nav.TNotebook", borderwidth=0, lightcolor=PAPER, darkcolor=PAPER, bordercolor=PAPER)


def tool(parent, caption, command, style=None, key=None, right=False, *, glyph=None):
    w = button(parent, caption, command, style, key, right)
    if style == "Primary":
        name, color = "Bar.Primary", 2
    elif key in ("delete", "drop_set", "discard") or style == "Danger":
        name, color = "Remove", 3
    elif style in ("Link", "Inline.Link", "Action", "Check", "Subtle"):
        name, color = style if style in ("Check", "Subtle") else "Action", 1
    else:
        name, color = style or "Tool", 0
    w.configure(style=name + ".TButton")
    if glyph:
        w.configure(compound="left", image=(icon(w, glyph, color), "disabled", icon(w, glyph, 4)))
    w.pack_configure(padx=(3, 0) if right else (0, 3))
    return w


def divider(parent):
    ttk.Separator(parent, orient="vertical").pack(side="left", pady=7, fill="y", padx=(6, 9))


def _font_key(widget, font):
    call = widget.tk.call
    return (call("tk", "scaling"), call("font", "actual", font, "-displayof", widget._w))


class Value(ttk.Label):
    """Fit one line without changing the underlying value. Full text is also in details."""

    def __init__(self, parent, style="Group"):
        super().__init__(parent, width=1, anchor="w", style=style + ".TLabel")
        self.face = ttk.Style(parent).lookup(style + ".TLabel", "font")
        self.value = ""
        self.bind("<Configure>", self.fit)
        hint(self, "")

    def measure(self, text):
        # Tk Font(font=...) converts negative pixel sizes to rounded point sizes.
        return int(self.tk.call("font", "measure", self.face, "-displayof", self._w, text))

    def show(self, value):
        self.value = value
        self.fit()

    def fit(self, _=None):
        value = self.value
        limit = self.winfo_width() - 6
        if limit < 3:
            return
        key = (value, limit, _font_key(self, self.face))
        if key == getattr(self, "_fit_key", None):
            return
        self._fit_key = key
        self._hint_text = ""
        if self.measure(value) > limit:
            self._hint_text = value
            end = value[-7:] if limit > 225 else value[-3:] if limit > 120 else ""
            prefix = value[: -len(end)] if end else value
            lo, hi = 0, len(prefix)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if self.measure(prefix[:mid] + "…" + end) <= limit:
                    lo = mid
                else:
                    hi = mid - 1
            value = prefix[:lo] + "…" + end
        if self.cget("text") != value:
            self.configure(text=value)


def panel(tree, columns=()):
    """Keep data IDs unchanged and avoid sliced characters in the two name columns."""
    tree.configure(style="Panel.Treeview")
    for control in tree.master.winfo_children():
        if not isinstance(control, ttk.Scrollbar):
            continue

        def scroll(a, b, bar=control):
            bar.set(a, b)
            needed = float(a) > 0 or float(b) < 1
            if needed and not bar.winfo_manager():
                bar.grid()
            elif not needed and bar.winfo_manager():
                bar.grid_remove()

        key = "yscrollcommand" if str(control.cget("orient")) == "vertical" else "xscrollcommand"
        tree.configure(**{key: scroll})
    if not columns:
        return
    tree.full_cells = {}
    cells, layout = {}, None
    pending = None

    def shorten_to(value, width):
        def measure(label):
            return int(tree.tk.call("font", "measure", "TkDefaultFont", label))

        if measure(value) <= width:
            return value
        lo, hi = 0, len(value)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if measure(value[:mid] + "…") <= width:
                lo = mid
            else:
                hi = mid - 1
        return value[:lo] + "…"

    def fit(_=None, *, data=False):
        nonlocal cells, layout
        if not tree.winfo_ismapped():
            return
        widths = {"#" + str(i + 1): tree.column("#" + str(i + 1), "width") - 16 for i in columns}
        metrics = _font_key(tree, "TkDefaultFont")
        if not data and layout == (widths, metrics):
            return
        next_cells = {}
        for key, value in tree.full_cells.items():
            row, col = key
            stamp = value, widths[col], metrics
            cached = cells.get(key)
            visible = cached[1] if cached and cached[0] == stamp else shorten_to(value, widths[col])
            if tree.set(row, col) != visible:
                tree.set(row, col, visible)
            next_cells[key] = stamp, visible
        # Bound the cache to the current table, never to the number of names or resizes.
        cells, layout = next_cells, (widths, metrics)

    def resized(_):
        nonlocal pending
        if pending is None:
            pending = tree.after_idle(finish)

    def finish():
        nonlocal pending
        pending = None
        fit()

    def shorten(records):
        nonlocal layout
        tree.full_cells = {
            (row, "#" + str(i + 1)): str(values[i]) for row, values, _ in records for i in columns
        }
        layout = None
        fit(data=True)

    tree.shorten = shorten
    tree.fit_columns = fit
    for event in ("<Map>", "<Configure>", "<<ThemeChanged>>"):
        tree.bind(event, resized, add="+")
    tree.bind("<ButtonRelease-1>", resized, add="+")
    tree.bind("<Destroy>", lambda _: tree.after_cancel(pending) if pending else None, add="+")
