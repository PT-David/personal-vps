"""Manage named exits and the per-combination choice of actual base lines."""

import tkinter as tk
from copy import deepcopy
from tkinter import ttk

import books
import editor
import egress
import policy
from common import require
from toolbar import Value, divider, panel, tool
from widgets import (
    BORDER,
    INK,
    PAPER,
    Dialog,
    clear,
    combo,
    confirm,
    enable,
    entry,
    grid,
    hint,
    line,
    sync,
    text,
)


def routes(project, mode):
    """Required first, then any retained mappings from an older version of the rules."""
    view = books.view(project, mode["rule_set"])
    required = egress.required(view)
    return (
        *required,
        *(tag for tag in egress.labels(view) if tag in mode["selected"] and tag not in required),
    )


def protocols(p, mode):
    selected = mode["selected"]
    names = list(dict.fromkeys(editor.KINDS[p["nodes"][nid]["kind"]] for nid in selected.values()))
    if not names:
        return "—"
    if len(names) > 1:
        return f"混合 · {len(names)} 种"
    return names[0]


def line_details(project, mode):
    view = books.view(project, mode["rule_set"])
    labels = egress.labels(project)
    result = []
    for tag in routes(project, mode):
        entry = project["nodes"].get(mode["selected"].get(tag))
        hop = "开启" if entry and entry["kind"] == "HY2-hop" else "关闭" if entry else "未定"
        result.append((labels[tag], editor.label(view, mode, tag) + "　·　跳跃" + hop))
        result.append(("", egress.impact(view, tag)))
    if not result:
        result.append(("", "仅使用本机直连或阻断。"))
    elif issue := egress.problem(view, mode):
        result.append(("", issue))
    else:
        result.append(("", "列出明确引用。实际生效取决于先命中的规则，请用试匹配核对具体目标。"))
    return result


class ExitManager(Dialog):
    def __init__(self, app):
        super().__init__(app.root, "管理出口", "exits", 818, 520)
        self.app = app
        self.minsize(705, 455)
        bar = line(self.body, space=(10, 9))
        text(bar, "出口名称", "Strong", "left")
        self.name = tk.StringVar(self)
        self.field = entry(bar, self.name, 25, "exit_name", True)
        self.field.bind("<Return>", lambda _: self.add())
        self.new = tool(bar, "新增出口", self.add, "Primary", "add_exit", glyph="add")
        self.trace = self.name.trace_add("write", lambda *_: enable(self.new, self.name.get().strip()))
        enable(self.new, False)
        self.actions.children["cancel"].pack_forget()
        text(self.actions, "变更保存到本地草稿，可在节点库撤销。", "Muted", "left")
        bar = line(self.body, space=0, pad=(0, 2))
        self.count = Value(bar, "Summary")
        self.count.pack(side="left", fill="x", expand=True)
        self.edit = tool(bar, "改名", self.rename, key="rename_exit", glyph="edit")
        divider(bar)
        self.drop = tool(bar, "移除", self.remove, "Danger", "remove_exit", glyph="trash")
        self.table = grid(
            self.body,
            [("出口名称", 272), ("基础节点", 105), ("组合", 98), ("规则引用", 125), ("来源", 100)],
            key="exits",
            height=4,
        )
        panel(self.table, (0,))
        self.table.bind("<<TreeviewSelect>>", self.change)
        self.table.bind("<Return>", lambda _: self.rename())
        self.table.bind("<Double-1>", lambda e: self.rename() if self.table.identify_row(e.y) else None)
        text(self.body, "使用位置", "Strong")
        box = ttk.Frame(self.body)
        box.pack(fill="x", pady=(0, 3))
        self.details = tk.Text(
            box,
            wrap="char",
            width=50,
            height=4,
            spacing3=3,
            font="TkDefaultFont",
            padx=10,
            pady=5,
            bg="#f4f7fa",
            fg=INK,
            relief="flat",
            borderwidth=0,
        )
        scroll = ttk.Scrollbar(box, orient="vertical", command=self.details.yview)
        self.details.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.details.pack(fill="x", expand=True)
        self.refresh("LC")
        self.present("完成", self.destroy)
        self.field.focus_set()

    def destroy(self):
        self.name.trace_remove("write", self.trace)
        super().destroy()

    def selected(self):
        return next(iter(self.table.selection()), None)

    def refresh(self, tag=None):
        p = self.app.draft.project
        labels = egress.labels(p)
        self.count.show(f"{len(labels)} 个出口　　{len(p['nodes'])} 条基础线路")
        rows = []
        for key, label in labels.items():
            nodes = sum(n["exit"] == key for n in p["nodes"].values())
            mapped = sum(key in m["selected"] for m in p["modes"].values())
            rules = sum(
                int(group["default"] == key) + sum(r["outboundTag"] == key for r in group["rules"])
                for group in p["rule_sets"].values()
            )
            rows.append(
                (key, (label, nodes, mapped, rules, "内置" if key in policy.EXITS else "自定义"), "")
            )
        sync(self.table, rows, [tag or next(iter(labels))], reveal=True)
        self.change()

    def change(self, *_):
        tag = self.selected()
        enable(self.edit, tag)
        references = egress.refs(self.app.draft.project, tag) if tag else []
        enable(self.drop, tag and tag not in policy.EXITS and not references)
        if tag in policy.EXITS:
            detail = "内置出口可改名，已有引用保留。"
        elif references:
            detail = "请先移除以下引用，再移除出口。"
        else:
            detail = "暂无引用。到节点库添加节点时，在「分配出口」中选择此项。"
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        if tag:
            self.details.insert("end", "\n".join([detail, *references]))
        self.details.configure(state="disabled")

    def apply(self, p, message, tag=None):
        self.app.draft._edit(p, self.app.draft.sid)
        self.app.edited(message)
        self.refresh(tag)

    def add(self):
        p = deepcopy(self.app.draft.project)
        tag = egress.add(p, self.name.get())
        self.apply(p, "出口已添加，请为它分配基础节点。", tag)
        self.name.set("")
        self.field.focus_set()

    def rename(self):
        tag = self.selected()
        if not tag:
            return
        new = tk.StringVar(self, value=egress.labels(self.app.p)[tag])
        win = Dialog(self, "修改出口名称", "rename_exit", 485)
        field = entry(line(win.body), new, 22, "name", True)
        text(win.body, "已引用此出口的节点、规则和组合将沿用同一编号。", "Muted")

        def done():
            p = deepcopy(self.app.draft.project)
            egress.rename(p, tag, new.get())
            self.apply(p, "出口名称已更新，已有引用不变。", tag)
            win.destroy()

        win.present("确认修改", done)
        field.focus_set()
        field.selection_range(0, "end")
        field.bind("<Return>", lambda _: done())

    def remove(self):
        tag = self.selected()
        require(tag, "请先选择出口")

        def done():
            p = deepcopy(self.app.draft.project)
            egress.remove(p, tag)
            self.apply(p, "已移除未引用的出口。")

        confirm(
            self,
            "移除出口",
            "移除未被引用的出口「" + egress.labels(self.app.p)[tag] + "」？",
            "确认移除",
            done,
            True,
        )


class ModeEditor(Dialog):
    EMPTY = "请选择基础节点"
    UNUSED = "不使用此出口"

    def __init__(self, app, action, mid):
        self.app = app
        self.action = action
        self.mid = mid
        p = app.draft.project
        self.original = p["modes"].get(mid, {})
        super().__init__(
            app.root,
            {"edit": "编辑智能节点组合", "new": "新建自定义组合", "copy": "复制组合"}[action],
            "mode_edit",
            806,
            568,
        )
        self.minsize(668, 450)
        self.name = tk.StringVar(
            self,
            value=policy.copy_name(p["modes"], self.original["name"])
            if action == "copy"
            else self.original.get("name", ""),
        )
        labels = app.draft.labels()
        self.sets = {label: sid for sid, label in labels.items()}
        self.ref = tk.StringVar(self, value=labels[self.original.get("rule_set", app.draft.sid)])
        bar = line(self.body, space=(12, 4))
        text(bar, "组合名称", "Text", "left", width=10)
        self.name_entry = entry(bar, self.name, 32, "name", True)
        if action == "new":
            text(bar, "留空自动命名", "Muted", "left")
        bar = line(self.body)
        text(bar, "引用规则集", "Text", "left", width=10)
        self.set_field = combo(bar, self.ref, self.sets, 30, "rule_set")
        self.set_field.pack_configure(expand=True, fill="x")
        text(bar, "共用时保留各站去向", "Muted", "left")
        bar = line(self.body, space=(7, 5))
        self.count = tk.StringVar(self)
        text(bar, self.count, "Strong", "left")
        self.vless = tool(bar, "全部改用 VLESS", self.all_vless, "Subtle", "vless", True, glyph="route")
        hint(self.vless, "只选择各出口下唯一的 VLESS。多条候选需要手动选择，缺少线路时仍可留草稿。")
        self.notice = Value(self.body, "Summary")
        self.notice.pack(side="bottom", fill="x", pady=(8, 0))
        self.form = ttk.Frame(self.body)
        self.form.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(
            self.form, highlightthickness=0, borderwidth=0, width=1, height=1, background=PAPER
        )
        self.scroll = ttk.Scrollbar(self.form, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.canvas.pack(side="left", expand=True, fill="both")
        self.area = ttk.Frame(self.canvas)
        self.window = self.canvas.create_window(0, 0, anchor="nw", window=self.area)
        self.canvas.bind("<Configure>", self.fit_form)
        self.area.bind("<Configure>", self.fit_form)
        for event, d in (("<MouseWheel>", 0), ("<Button-4>", -1), ("<Button-5>", 1)):
            self.bind(event, lambda ev, step=d: self.wheel(ev, step), add="+")
        self.vars = {}
        self.traces = {}
        self.trace = self.ref.trace_add("write", self.populate)
        self.present("确认组合", self.finish)
        self.populate()
        self.name_entry.focus_set()
        if action == "copy":
            self.name_entry.selection_range(0, "end")

    def destroy(self):
        self.ref.trace_remove("write", self.trace)
        for key, trace in self.traces.items():
            self.vars[key].trace_remove("write", trace)
        super().destroy()

    def fit_form(self, *_):
        width = self.canvas.winfo_width()
        self.canvas.itemconfigure(self.window, width=width)
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        if self.area.winfo_reqheight() > self.canvas.winfo_height():
            if not self.scroll.winfo_manager():
                self.scroll.pack(side="right", fill="y")
        else:
            self.scroll.pack_forget()

    def wheel(self, event, delta):
        self.canvas.yview_scroll(delta or (-1 if event.delta > 0 else 1), "units")
        return "break"

    def reveal(self, field):
        top = field.winfo_rooty() - self.canvas.winfo_rooty()
        extra = top + field.winfo_height() + 9 - self.canvas.winfo_height()
        move = top - 9 if top < 0 else max(extra, 0)
        if move:
            self.canvas.yview_moveto((self.canvas.canvasy(0) + move) / max(1, self.area.winfo_height()))

    def populate(self, *_):
        p = self.app.draft.project
        sid = self.sets[self.ref.get()]
        self.view = books.view(p, sid)
        self.required = egress.required(self.view)
        labels = egress.labels(p)
        original = self.original.get("selected", {})
        tags = routes(p, dict(rule_set=sid, selected=original))
        uses = egress.uses(self.view)
        self.unavailable = {}
        self.count.set(f"线路分配　{len(self.required)} 个必需出口")
        self.picks = {}
        self.options = {}
        self.status = {}
        clear(self.area)
        self.area.columnconfigure(0, weight=2, uniform="pair")
        self.area.columnconfigure(1, weight=4, uniform="pair")
        self.area.columnconfigure(2, weight=1, uniform="pair")
        for i, tag in enumerate(tags):
            opts = {
                n["alias"] + "　" + editor.KINDS[n["kind"]]: nid
                for nid, n in p["nodes"].items()
                if n["exit"] == tag
            }
            optional = tag not in self.required
            empty = self.UNUSED if optional else self.EMPTY
            current = self.vars.get(tag)
            initial = next((label for label, n in opts.items() if n == original.get(tag)), None)
            if not initial and self.action == "new" and len(opts) == 1:
                initial = next(iter(opts))
            if current:
                # Preserve explicit clears as well as positive choices across a
                # temporary rule-set switch, including a change in optionality.
                initial = current.get() if current.get() in opts else empty
                current.trace_remove("write", self.traces[tag])
            self.options[tag] = opts
            var = self.vars[tag] = tk.StringVar(self, value=initial or empty)
            self.traces[tag] = var.trace_add("write", self.update_status)
            desc = ttk.Frame(self.area)
            desc.grid(row=i * 2, column=0, sticky="nsew", padx=(4, 8), pady=5)
            info = Value(desc, "Group")
            info.pack(fill="x")
            info.show(labels[tag])
            owners = uses.get(tag, ())
            sub = Value(desc, "Summary")
            sub.pack(fill="x")
            sub.show("、".join(owners) if owners else ("已保留，可取消" if optional else "规则关联"))
            pick = self.picks[tag] = ttk.Combobox(
                self.area,
                name=tag.lower(),
                textvariable=var,
                values=[empty, *opts],
                width=1,
                state="readonly",
            )
            pick.grid(row=i * 2, column=1, sticky="ew", padx=5, pady=5)
            pick.bind("<FocusIn>", lambda ev: self.reveal(ev.widget), add="+")
            # Changing a candidate by the mouse wheel is easy to miss when scrolling a long list.
            for event, d in (("<MouseWheel>", 0), ("<Button-4>", -1), ("<Button-5>", 1)):
                pick.bind(event, lambda ev, step=d: self.wheel(ev, step))
            status = self.status[tag] = ttk.Label(self.area, style="Accent.TLabel", anchor="center", width=1)
            status.grid(row=i * 2, column=2, sticky="ew", padx=4)
            tk.Frame(self.area, bg=BORDER, height=1).grid(row=i * 2 + 1, column=0, columnspan=3, sticky="ew")
        if not tags:
            text(self.area, "当前规则仅使用本机直连或阻断，无需选择代理线路。", "Muted")
        self.canvas.yview_moveto(0)
        self.update_status()

    def chosen(self):
        return {
            tag: opts[self.vars[tag].get()]
            for tag, opts in self.options.items()
            if self.vars[tag].get() in opts
        }

    def all_vless(self):
        p = self.app.p
        self.unavailable = {}
        for tag, opts in self.options.items():
            selected = opts.get(self.vars[tag].get())
            if selected and p["nodes"][selected]["kind"] == "VLESS":
                continue
            if not selected and tag not in self.required:
                continue
            options = [label for label, nid in opts.items() if p["nodes"][nid]["kind"] == "VLESS"]
            if len(options) == 1:
                self.vars[tag].set(options[0])
            elif tag in self.required:
                self.unavailable[tag] = "请选择 VLESS" if options else "无 VLESS"
                self.vars[tag].set(self.EMPTY)
            else:
                self.vars[tag].set(self.UNUSED)
        self.update_status()
        if self.unavailable:
            self.picks[next(iter(self.unavailable))].focus_set()

    def update_status(self, *_):
        p = self.app.p
        chosen = self.chosen()
        missing = []
        labels = egress.labels(p)
        for tag, opts in self.options.items():
            if tag in chosen:
                node = p["nodes"][chosen[tag]]
                style = "Accent.TLabel"
                status = {"VLESS": "TCP", "HY2": "UDP · 固定", "HY2-hop": "UDP · 跳跃"}[node["kind"]]
                self.unavailable.pop(tag, None)
                hint(self.picks[tag], self.vars[tag].get())
            elif tag not in self.required:
                style, status = "Muted.TLabel", "未使用"
            else:
                missing.append(labels[tag])
                style, status = "Warning.TLabel", self.unavailable.get(tag, "待选择" if opts else "缺少节点")
            if tag not in chosen:
                hint(self.picks[tag], "")
            self.status[tag].configure(style=style, text=status)
        self.notice.configure(style="Warning.TLabel" if missing else "Summary.TLabel")
        if missing:
            advice = (
                "请选择或添加 VLESS 节点。" if self.unavailable else "请选基础节点，缺少时先到节点库添加。"
            )
            self.notice.show("、".join(missing) + " 尚未分配线路。" + advice + "补齐后才能生成。")
        else:
            self.notice.show("按出口独立选线，换协议不修改网站规则。")
        self.accept.configure(text="保留草稿" if missing else "确认组合")
        enable(self.vless, self.options)

    def finish(self):
        draft = deepcopy(self.app.p)
        sid = self.sets[self.ref.get()]
        chosen = self.chosen()
        title = self.name.get().strip()
        if not title and self.action == "new":
            title = policy.suggest_mode_name(draft, self.app.draft.project["rule_sets"][sid]["name"], chosen)
        focus = policy.put_mode(
            draft, title, chosen, self.mid if self.action == "edit" else None, rule_set=sid
        )
        missing = [egress.labels(draft)[tag] for tag in self.required if tag not in chosen]
        self.app.commit(
            draft,
            "缺少线路　" + "、".join(missing) if missing else "组合已保存到草稿。请保存并更新后手动重载。",
        )
        self.destroy()
        self.app.guide()
        self.app.paint_home(focus)
        self.app.book.choose(sid, focus)
