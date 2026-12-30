"""Read the bundled questions as plain text. No HTML rendering or URL handlers."""

import re
import tkinter as tk
import unicodedata
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from widgets import ACCENT, BORDER, INK, PAPER, SOFT, Dialog, button, entry, line, text


@dataclass
class Topic:
    label: str
    terms: list[str]
    title: str = ""
    body: str = ""
    links: list[str] = field(default_factory=list)


class Reader(HTMLParser):
    """Only collect text in the FAQ's summaries and paragraphs, plus local cross-references."""

    def __init__(self):
        super().__init__()
        self.data = {}
        self.current = None
        self.block = None

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == "details":
            terms = attr["data-terms"].split()
            self.current = self.data[attr["id"]] = Topic(attr.get("data-label", terms[0]), terms)
        elif self.current and tag in ("summary", "p"):
            self.block = tag
        elif self.current and tag == "a":
            ref = attr.get("href", "")
            if ref.startswith("#"):
                self.current.links.append(ref[1:])
            else:
                self.block = None  # End-of-paragraph illustration link belongs to the separate F1 guide.

    def handle_data(self, data):
        if self.block == "summary":
            self.current.title += data
        elif self.block == "p":
            self.current.body += data

    def handle_endtag(self, tag):
        if tag == "p" and self.current:
            self.current.body += "\n\n"
        if tag in ("summary", "p", "details"):
            self.block = None
        if tag == "details":
            self.current = None


def topics():
    parser = Reader()
    parser.feed(Path(__file__).with_name("faq.html").read_text(encoding="utf-8"))
    parser.close()
    return parser.data


def normalize(s):
    s = unicodedata.normalize("NFKC", s).casefold()
    s = re.sub(r"\(\s*(?:\d+|数量)\s*\)", "", s)
    return re.sub(r"[\s、,「」“”]+", "", s)


def lookup(items, query):
    query = query.rsplit("→", 1)[-1].strip()
    key = normalize(query)
    key = re.sub(r"\d+(?=份旧绑定|条$)", "n", key)
    if not key:
        return list(items)
    words = list(filter(None, map(normalize, query.split())))
    ranked = []
    for name, item in items.items():
        aliases = [normalize(v) for v in [item.label, *item.terms]]
        title = normalize(item.title)
        if key in aliases:
            rank = 0
        elif any(key in a for a in aliases):
            rank = 1
        elif key in title:
            rank = 2
        else:
            body = " ".join([*aliases, title, normalize(item.body)])
            if not all(word in body for word in words):
                continue
            rank = 3
        ranked.append((rank, name))
    return [name for _, name in sorted(ranked, key=lambda row: row[0])]


def _focused_child(owner):
    try:
        control = owner.focus_get()
        if control and control.winfo_toplevel() is owner:
            return control
    except (KeyError, tk.TclError):  # A combobox popdown may be outside Python's widget tree.
        return None
    return None


class Panel(Dialog):
    def __init__(self, app, owner, initial, items):
        self.previous = _focused_child(owner)
        super().__init__(owner, "常见问题", "faq_panel", 840, 520)
        self.minsize(605, 360)
        self.items = items
        self.actions.children["cancel"].pack_forget()
        text(self.actions, "按 F1 查看完整图解，按 Esc 返回原窗口", "Muted", "left")
        bar = line(self.body)
        text(bar, "搜索按钮或关键词", "Text", "left")
        self.query = tk.StringVar(self, initial)
        self.field = entry(bar, self.query, 22, "faq_search", True)
        self.field.configure(exportselection=False)
        button(bar, "清除", self.clear, key="faq_clear")
        self.total = tk.StringVar(self)
        text(bar, self.total, "Muted", "right")
        split = ttk.Frame(self.body)
        split.pack(fill="both", expand=True, pady=(8, 0))
        self.results = tk.Listbox(
            split,
            name="faq_results",
            exportselection=False,
            activestyle="dotbox",
            width=24,
            height=6,
            relief="flat",
            borderwidth=0,
            font="TkDefaultFont",
            bg=PAPER,
            fg=INK,
            selectbackground=SOFT,
            selectforeground=ACCENT,
            highlightbackground=BORDER,
        )
        scroll = ttk.Scrollbar(split, command=self.results.yview)
        self.results.configure(yscrollcommand=scroll.set)
        self.results.pack(side="left", fill="y")
        scroll.pack(side="left", fill="y", padx=(0, 10))
        detail = ttk.Frame(split)
        detail.pack(fill="both", expand=True)
        self.related = line(detail, side="bottom", space=(5, 0))
        self.answer = ScrolledText(
            detail,
            name="faq_answer",
            wrap="char",
            width=22,
            height=6,
            relief="flat",
            padx=8,
            pady=6,
            bg=PAPER,
            fg=INK,
            exportselection=False,
            font="TkDefaultFont",
            spacing2=4,
        )
        self.answer.tag_configure("title", font="TkHeadingFont", foreground=ACCENT, spacing3=7)
        self.answer.pack(fill="both", expand=True)
        self.results.bind("<<ListboxSelect>>", self.select)
        self.field.bind("<Down>", lambda e: self.move(1))
        self.field.bind("<Up>", lambda e: self.move(-1))
        self.field.bind("<Return>", lambda e: self.results.focus_set())
        self.bind("<Control-f>", lambda e: self.focus_search())
        self.bind("<F1>", lambda e: app.help_page())
        self.trace = self.query.trace_add("write", self.refresh)
        self.refresh()
        self.present("返回", self.destroy)
        self.focus_search()

    def focus_search(self):
        self.field.focus_set()
        self.field.selection_range(0, "end")
        return "break"

    def clear(self):
        self.query.set("")
        self.focus_search()

    def refresh(self, *_):
        self.matches = lookup(self.items, self.query.get())
        self.total.set(f"{len(self.matches)} / {len(self.items)} 题")
        self.results.delete(0, "end")
        for key in self.matches:
            self.results.insert("end", "  " + self.items[key].label)
        self.move(0)

    def move(self, step):
        if self.matches:
            pos = (self.results.curselection() or (0,))[0]
            pos = min(len(self.matches) - 1, max(0, pos + step))
            self.results.selection_clear(0, "end")
            self.results.selection_set(pos)
            self.results.activate(pos)
            self.results.see(pos)
        self.select()
        return "break"

    def select(self, event=None):
        for widget in self.related.winfo_children():
            widget.destroy()
        selected = self.results.curselection()
        topic = self.items[self.matches[selected[0]]] if selected else None
        self.answer.configure(state="normal")
        self.answer.delete("1.0", "end")
        if topic:
            self.answer.insert("end", topic.title + "\n", "title")
            self.answer.insert("end", topic.body.strip())
            for ref in topic.links:
                label = self.items[ref].label
                button(self.related, "→ " + label, lambda v=label: self.query.set(v), "Link")
        else:
            self.answer.insert("end", "没有找到相关问题。试试按钮原名，或清除搜索查看全部问题。")
        self.answer.configure(state="disabled")
        self.answer.yview_moveto(0)

    def destroy(self):
        self.query.trace_remove("write", self.trace)
        # Return focus while this modal still owns it, as in Tk's RestoreFocusGrab.
        # On X11, destroying first can hand focus to the desktop under the pointer.
        if self.previous and self.previous.winfo_exists() and _focused_child(self):
            self.previous.focus_set()
        super().destroy()
        self.query = self.total = None  # Release Tcl variables on the owning thread.


def show(app, query="", parent=None):
    return Panel(app, parent or app.root, query, topics())
