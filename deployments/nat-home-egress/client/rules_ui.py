"""Rule table with visible-only operations. Previewing a mode never edits a project."""

import json
import tkinter as tk
from copy import deepcopy
from tkinter import ttk

import compare_ui
import editor
import egress
import impact_ui
import matcher
import policy
import probes
import workbench_ui
from toolbar import divider, tool, panel as style_table
from common import Refused, decode, require
from setup_ui import Importer, rule_targets
from widgets import (
    ACCENT,
    INK,
    MUTE,
    PAPER,
    SOFT,
    Dialog,
    button,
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

SCOPES = {0: "路由及 DNS", 1: "仅路由", 2: "仅 DNS"}
STRATEGIES = {
    "AsIs": "按现有目标匹配，不为路由主动解析域名。",
    "IPIfNonMatch": "未匹配时再尝试解析域名，按 IP 重新匹配。",
    "IPOnDemand": "匹配到需要 IP 的条件时尝试解析域名。",
}
CONDITIONS = {
    "domain": "域名",
    "ip": "IP 或网段",
    "process": "进程",
    "protocol": "协议",
    "inboundTag": "入站",
    "network": "网络",
    "port": "端口",
}


def _short(value, width):
    return value if len(value) <= width else value[: width - 1] + "…"


class _RuleDialog(Dialog):
    """Restore the originating field while this modal still owns focus."""

    def __init__(self, parent, *args):
        self.previous = self._focused(parent)
        super().__init__(parent, *args)

    @staticmethod
    def _focused(owner):
        try:
            field = owner.focus_get()
            if field and field.winfo_toplevel() is owner:
                return field
        except (KeyError, tk.TclError):
            pass

    def destroy(self):
        if self.previous and self.previous.winfo_exists() and self._focused(self):
            self.previous.focus_set()
        super().destroy()


def _details(parent, title, key, lines):
    win = _RuleDialog(parent, title, key, 690, 490)
    panel = ttk.Frame(win.body)
    panel.pack(fill="both", expand=True)
    win.contents = tk.Text(
        panel,
        name="contents",
        width=60,
        height=12,
        wrap="char",
        font="TkDefaultFont",
        padx=8,
        pady=2,
        spacing3=5,
        relief="flat",
        background=PAPER,
        foreground=INK,
        tabs=(114,),
    )
    scroll = ttk.Scrollbar(panel, orient="vertical", command=win.contents.yview)
    scroll.pack(side="right", fill="y")
    win.contents.configure(yscrollcommand=scroll.set)
    win.contents.pack(fill="both", expand=True)
    win.contents.tag_configure(
        "section", background=SOFT, foreground=ACCENT, font="TkHeadingFont", spacing1=8, spacing3=8
    )
    win.contents.tag_configure("row", lmargin2=114, spacing1=3)
    win.contents.tag_configure("field", foreground=MUTE)
    win.contents.tag_configure("note", foreground=MUTE, spacing1=4)
    for item in lines:
        if isinstance(item, str):
            win.contents.insert("end", item + "\n", "section")
            continue
        label, value = item
        if label:
            win.contents.insert("end", label + "\t", ("row", "field"))
            win.contents.insert("end", value + "\n", "row")
        else:
            win.contents.insert("end", value + "\n", "note")
    win.contents.configure(state="disabled")
    win.actions.children["cancel"].pack_forget()
    win.present("关闭", win.destroy)
    win.contents.focus_set()
    return win


class RuleBook:
    def __init__(self, app, panel):
        self.app = app
        self.query = tk.StringVar()
        self.group = tk.StringVar(value="全部出口")
        self.mode = tk.StringVar()
        self.version = tk.StringVar()
        self.usage = tk.StringVar()
        self.msg = tk.StringVar()
        self.selected = tk.StringVar()
        self.detail = tk.StringVar()
        self.alert = tk.StringVar()
        self.destination = tk.StringVar(value="批量改出口")
        self.mid = None
        self.issues = {}
        self.search_rows = None
        self.reveal = None
        top = line(panel, space=1)
        self.generate = tool(top, "保存并更新", app.generate, "Primary", "save", True, glyph="save")
        text(top, "规则集", "Strong", "left", width=8)
        self.chosen = tk.StringVar()
        self.sets = combo(top, self.chosen, (), 15, "sets", self.select_set)
        self.sets.pack_configure(fill="x", expand=True, padx=(0, 12))
        tool(top, "新建规则集", lambda: workbench_ui.edit_set(app, "new"), key="new_set", glyph="add")
        tool(top, "独立复制", lambda: workbench_ui.edit_set(app, "copy"), key="copy_set", glyph="copy")
        tool(top, "改名", lambda: workbench_ui.edit_set(app, "rename"), "Link", "rename_set")
        tool(top, "查看引用", lambda: workbench_ui.references(app), "Link", "refs")
        divider(top)
        tool(top, "删除规则集", lambda: workbench_ui.drop_set(app), "Danger", "drop_set")
        summary = line(panel, space=(0, 4))
        tool(summary, "规则集详情", self.set_details, "Inline.Link", "set_details", True)
        for field in (self.version, self.usage, self.msg):
            text(summary, field, "Muted", "left").pack_configure(padx=(0, 24))
        ttk.Separator(panel).pack(fill="x", pady=(0, 6))
        bar = line(panel, space=1)
        text(bar, "预览组合", "Strong", "left", width=8)
        self.modes = combo(bar, self.mode, (), 12, "mode", self.set_mode)
        self.modes.pack_configure(fill="x", expand=True, padx=(0, 12))
        hint(
            tool(bar, "试匹配", self.match, "Subtle", key="match", glyph="search"),
            "输入域名或 IP，离线查看哪个条件会先命中。",
        )
        hint(
            tool(bar, "比较规则 / 组合", self.compare, "Action", key="compare", glyph="compare"),
            "并排核对两套规则或两个组合，比较同一目标的预计出口与线路。",
        )
        divider(bar)
        text(bar, "搜索", "Muted", "left")
        entry(bar, self.query, 8, "query", True)
        self.filter_box = combo(bar, self.group, (), 11, "filter")
        tool(bar, "清除筛选", self.clear_filter, "Action", key="clear")
        actions = line(panel, space=(5, 0))
        self.add_btn = tool(actions, "新增规则", self.edit, "Action", key="add", glyph="add")
        self.edit_btn = tool(actions, "编辑", lambda: self.edit(True), key="edit", glyph="edit")
        self.move_btn = tool(actions, "移动到第 N 条", self.move_to, key="move_to")
        self.undo_btn = tool(actions, "撤销", self.undo, key="undo", glyph="undo")
        divider(actions)
        self.import_btn = tool(actions, "从 v2rayN 导入", self.import_rules, key="import", glyph="import")
        self.clip_btn = tool(actions, "剪贴板导入", lambda: self.import_rules(True), key="paste")
        self.export_btn = tool(actions, "导出规则", self.export, key="export", glyph="export")
        tool(actions, "默认出口和策略", self.defaults, "Link", "default", True)
        bottom = line(panel, side="bottom", space=0)
        self.note = text(bottom, self.detail, "Body")
        self.note.pack_configure(pady=0)
        controls = line(panel, side="bottom", space=1)
        self.batch_buttons = []
        for title, action in (("启用", "enable"), ("停用", "disable")):
            self.batch_buttons.append(tool(controls, title, lambda a=action: self.batch(a), key=action))
        self.exit_box = combo(controls, self.destination, (), 12, "dest", lambda: self.batch("exit"))
        divider(controls)
        for title, action in (
            ("置顶", "top"),
            ("上移", "up"),
            ("下移", "down"),
            ("置底", "bottom"),
            ("删除", "delete"),
        ):
            if action == "delete":
                divider(controls)
            self.batch_buttons.append(
                tool(
                    controls,
                    title,
                    lambda a=action: self.batch(a),
                    "Danger" if action == "delete" else None,
                    action,
                    glyph={"up": "up", "down": "down", "delete": "trash"}.get(action),
                )
            )
        self.delete_btn = self.batch_buttons[-1]
        self.more_btn = tool(controls, "更多", self.more, "Link", "more_rules", True)
        foot = line(panel, space=1, side="bottom")
        self.detail_btn = tool(foot, "规则详情", self.details, "Inline.Link", "rule_details", True)
        text(foot, self.selected, "Muted", "left", fill="x")
        self.select_all = tool(foot, "全选可见", "", "Inline.Link", "all", True)

        self.tree = grid(
            panel,
            [
                ("序号", 55),
                ("状态", 75),
                ("规则名", 122),
                ("目标与条件", 179),
                ("目标出口", 107),
                ("预计使用的线路", 210),
                ("来源", 114),
            ],
            key="rules",
            many=True,
            height=5,
        )
        self.tree.configure(displaycolumns=[str(i) for i in range(6)])
        style_table(self.tree)
        self.tree.bind("<Return>", lambda e: self.details())
        self.select_all.configure(command=lambda: self.tree.selection_set(self.tree.get_children()))
        self.tree.bind("<<TreeviewSelect>>", self.selection)
        self.tree.bind("<Double-1>", lambda e: self.edit(True) if len(self.tree.selection()) == 1 else None)
        self.tree.bind("<Delete>", lambda e: self.batch("delete") if self.tree.selection() else None)
        self.tree.bind("<Control-z>", lambda e: self.undo() if self.app.draft.history else None)
        for var in self.query, self.group:
            var.trace_add("write", lambda *_: self.paint())

    def select_set(self):
        sid = self.set_ids.get(self.chosen.get())
        if sid:
            self.choose(sid)

    def reset_scope(self):
        self.mid = None
        self.last = []
        self.reveal = None
        self.position = {}
        self.search_rows = None

    def choose(self, sid, mid=None):
        self.app.draft.select(sid)
        self.reset_scope()
        self.mid = mid
        self.app.refresh()
        self.clear_filter()
        self.app.notice("已切换规则集。")

    def clear_filter(self):
        self.query.set("")
        self.group.set("全部出口")
        if self.reveal and self.tree.exists(self.reveal):
            self.tree.selection_set(self.reveal)
            self.tree.focus(self.reveal)
            self.tree.see(self.reveal)
        self.reveal = None

    def set_mode(self):
        self.mid = self.options.get(self.mode.get())
        self.paint()

    def refresh(self, select=None):
        p = self.app.p
        d = self.app.draft
        self.set_ids = {label: sid for sid, label in d.labels().items()}
        self.chosen.set(d.labels()[d.sid])
        self.sets.configure(values=list(self.set_ids))
        self.options = {m["name"]: k for k, m in editor.display_modes(p) if m["rule_set"] == d.sid}
        if self.mid not in self.options.values():
            self.mid = next(iter(self.options.values()), None)
        self.modes.configure(values=list(self.options))
        self.mode.set(p["modes"][self.mid]["name"] if self.mid else "尚未创建组合")
        enable(self.modes, self.mid)
        # Preserve the selected ID across a rename; never follow a reused label.
        previous = getattr(self, "tags", {}).get(self.group.get())
        self.exits = egress.labels(p, True)
        self.tags = {name: tag for tag, name in self.exits.items()}
        self.filter_box.configure(values=("全部出口", *self.tags, "需留意"))
        self.exit_box.configure(values=list(self.tags))
        self.issues = editor.warnings(p)
        self.search_rows = None
        self.position = {k: i for i, k in enumerate(p["rule_ids"])}
        if previous and self.group.get() != self.exits.get(previous):
            self.group.set(self.exits.get(previous, "全部出口"))
        published = d.saved["rule_sets"].get(d.sid) if d.base else None
        revision = f"已生成第 {published['revision']} 版" if published else "未生成"
        if d.sid in d.pending()[0]:
            revision += "，有草稿"
        self.version.set(revision)
        self.usage.set(f"{len(self.options)} 个智能节点使用")
        self.msg.set(_short(f"未匹配时走{self.exits[p['default']]}", 30))
        self.generate.configure(text="保存并更新" if d.base else "保存并生成")
        enable(self.generate, self.app.needed() == 5)
        enable(self.import_btn, p.get("location"))
        enable(self.export_btn, p["rules"])
        enable(self.undo_btn, self.app.draft.history)
        self.paint(select)

    def paint(self, select=None):
        p = self.app.p
        word = self.query.get().strip().casefold()
        group = self.group.get()
        # A search changes membership, not the expensive labels and searchable strings.
        # Project edits and a different inspection mode both invalidate the projection.
        cache = self.search_rows
        if not cache or cache[0] is not self.app.draft.project or cache[1] != self.mid:
            mode = p["modes"].get(self.mid)
            entries = []
            for j, (k, r) in enumerate(zip(p["rule_ids"], p["rules"], strict=True), 1):
                tag = r["outboundTag"]
                origin = p["origins"][k]
                src = origin["kind"] + ("（已编辑）" if origin.get("edited") else "")
                actual = editor.label(p, mode, tag)
                if not r["enabled"]:
                    actual = "已停用"
                elif r.get("ruleType") == 2:
                    actual = "仅 DNS"
                status = "需留意" if j in self.issues else "启用" if r["enabled"] else "停用"
                vals = (j, status, r.get("remarks") or "未命名", rule_targets(r), self.exits[tag], actual, src)
                row = (k, vals, "muted" if not r["enabled"] else "warn" if j in self.issues else "")
                entries.append((j, tag, " ".join(map(str, vals)).casefold(), row))
            self.search_rows = self.app.draft.project, self.mid, entries
        rows = [
            row for j, tag, haystack, row in self.search_rows[2]
            if (group != "需留意" or j in self.issues)
            and (group not in self.tags or tag == self.tags[group])
            and word in haystack
        ]
        sync(self.tree, rows, select)
        self.selection()

    def selection(self, *_):
        p = self.app.p
        ids = self.tree.selection()
        visible = self.tree.get_children()
        enable(self.more_btn, visible)
        enable(self.select_all, visible)
        enable(self.edit_btn, len(ids) == 1)
        enable(self.move_btn, len(ids) == 1)
        enable(self.detail_btn, len(ids) == 1)
        for w in self.batch_buttons + [self.exit_box]:
            enable(w, ids)
        self.delete_btn.configure(text=f"删除所选规则（{len(ids)}）")
        self.selected.set(
            f"已选 {len(ids)} 条　　显示 {len(visible)} 条，共 {len(p['rules'])} 条"
            + (f"　　{len(self.issues)} 条需留意" if self.issues else "")
        )
        self.alert.set("")
        if not ids:
            if not p["rules"]:
                self.detail.set("请导入已有规则或新增规则。没有业务规则的组合不能生成。")
            elif not self.mid:
                self.detail.set("这套规则还没有组合。请回首页新建组合，为所需出口选择基础线路。")
            else:
                self.detail.set("按原顺序匹配。按 Enter 查看详情，Ctrl+A 只选可见行。")
            if self.issues:
                n = next(iter(self.issues))
                self.alert.set(f"第 {n} 条需核对。按「需留意」筛选，选中该行查看原因。")
        elif len(ids) > 1:
            self.detail.set(editor.impact(p, ids))
        elif ids[0] in self.position:
            k = ids[0]
            j = self.position[k]
            row = p["rules"][j]
            summary = "目标为" + self.exits[row["outboundTag"]] + "。"
            original = p["origins"][k].get("original")
            if original and original not in (row["outboundTag"], self.exits[row["outboundTag"]]):
                summary += f"原出站为{original}。"
            self.detail.set(_short(summary, 34) + " 按 Enter 查看规则详情。")
            if j + 1 in self.issues:
                self.alert.set(_short(self.issues[j + 1], 54))
        if self.alert.get():
            self.note.configure(textvariable=self.alert, style="Warning.TLabel")
        else:
            self.note.configure(textvariable=self.detail, style="Body.TLabel")

    def more(self):
        visible = self.tree.get_children()
        win = _RuleDialog(self.app.root, "更多规则操作", "more_rules")
        text(
            win.body,
            f"仅清空当前规则集可见的 {len(visible)} 条规则。"
            f"另有 {len(self.app.p['rules']) - len(visible)} 条隐藏规则保持原样。"
            "清空后需要重新确认草稿。没有业务规则的组合无法生成。",
            "Warning",
            wraplength=565,
        )

        def clear_visible():
            win.destroy()
            require(visible == self.tree.get_children(), "当前筛选结果已变化，请核对可见规则后重试")
            self.batch("clear")

        win.clear_btn = button(
            win.actions, f"清空可见规则（{len(visible)}）", clear_visible, "Danger", "clear_rows"
        )
        win.actions.children["cancel"].pack_forget()
        win.present("返回", win.destroy)
        win.accept.focus_set()

    def set_details(self):
        d = self.app.draft
        p = self.app.p
        source = p.get("last_import")
        lines = [
            "规则集",
            ("规则集名称", d.labels()[d.sid]),
            ("生成状态", self.version.get()),
            ("默认出口", self.exits[p["default"]]),
            ("域名策略", p["domainStrategy"]),
            ("", STRATEGIES[p["domainStrategy"]]),
        ]
        if source:
            lines.extend(("导入记录", ("最近导入", source["name"]), ("导入时间", source["utc"] + " UTC")))
        lines.append("引用这套规则的组合")
        lines.append(("使用情况", self.usage.get()))
        lines.extend((f"组合 {i}", name) for i, name in enumerate(self.options, 1))
        lines.append(
            (
                "",
                "共用同一套规则的组合会一起收到规则变更。只想改一个组合时，先独立复制，再到首页编辑组合并改绑。",
            )
        )
        _details(self.app.root, "规则集详情", "set_details", lines)

    def details(self):
        ids = self.tree.selection()
        if len(ids) != 1 or ids[0] not in self.position:
            return
        p = self.app.p
        rid = ids[0]
        j = self.position[rid]
        row = p["rules"][j]
        info = p["origins"][rid]
        lines = [
            "规则与出口",
            ("规则集", self.chosen.get()),
            ("名称", row.get("remarks") or "未命名"),
            ("状态", "启用" if row["enabled"] else "停用"),
            ("适用范围", SCOPES[row.get("ruleType", 0)]),
            ("目标出口", self.exits[row["outboundTag"]]),
            ("预览组合", self.mode.get()),
            ("预计使用", self.tree.item(rid, "values")[5]),
            "匹配条件",
        ]
        if j + 1 in self.issues:
            lines.append(("需留意", self.issues[j + 1]))
        if sum(bool(row.get(key)) for key in ("domain", "ip", "process")) > 1:
            lines.append(("", "域名、IP 和进程分开匹配。每个分支都须满足本行其他限制。"))
        for key, title in CONDITIONS.items():
            value = row.get(key)
            if value:
                lines.append((title, "\n\t".join(value) if isinstance(value, list) else value))
        lines.extend(("导入与来源", ("来源", info["kind"])))
        if info.get("source"):
            lines.append(("原规则集", info["source"]))
        if info.get("number") and info["number"] != j + 1:
            lines.append(("导入前位置", f"第 {info['number']} 条"))
        if info.get("name") and info["name"] != row.get("remarks"):
            lines.append(("原名", info["name"]))
        if info.get("original") and info["original"] not in (
            row["outboundTag"],
            self.exits[row["outboundTag"]],
        ):
            lines.append(("原出站", info["original"]))
        if info.get("mapped") and info["mapped"] != row["outboundTag"]:
            lines.append(("最初对应", self.exits.get(info["mapped"], "旧出口已移除")))
        if info.get("utc"):
            lines.append(("记录时间", info["utc"] + " UTC"))
        _details(self.app.root, f"第 {j + 1} 条规则详情", "rule_details", lines)

    def undo(self):
        self.app.undo()
        self.paint([k for k in getattr(self, "last", []) if k in self.position])

    def _impact_button(self, win, before, propose):
        """Read form controls on demand. Never expose the pending save to the preview."""

        def preview():
            after, key = propose()
            impact_ui.show(self, parent=win, before=deepcopy(before), after=deepcopy(after), focus_id=key)

        hint(
            button(win.actions, "试匹配前后", preview, key="preview_impact"),
            "离线比较本次修改前后同一目标的预计去向。关闭后可继续编辑，草稿保持原样。",
        )

    def batch(self, action):
        visible = self.tree.get_children()
        ids = visible if action == "clear" else self.tree.selection()
        require(ids, "请先选择可见规则")
        p = self.app.p
        draft = deepcopy(p)
        target = self.tags.get(self.destination.get())
        self.destination.set("批量改出口")
        editor.batch(draft, ids, visible, "delete" if action == "clear" else action, target)
        if draft == p:
            self.app.notice("所选规则未发生变化。")
            return
        move = action in ("top", "bottom", "up", "down")

        def apply():
            require(p == self.app.p, "规则已变化，请返回列表重新核对。")
            self.last = list(ids)
            self.app.commit(draft, "已保存本地草稿，原规则未修改。可点撤销。", rule_ids=ids)
            if move and self.tree.selection():
                self.tree.see(self.tree.selection()[0])

        effects = editor.impact(p, ids)
        rows = [p["rules"][self.position[rid]] for rid in ids]
        prior = {r["outboundTag"] for r in rows}
        full = any(map(editor.catchall, rows))
        protected = bool(prior & {"block", "direct"} or full)
        moving_past_block = move and any(
            r["enabled"] and r["outboundTag"] == "block" for r in draft["rules"]
        )
        verb = {
            "delete": "删除",
            "clear": "清空可见范围",
            "enable": "启用",
            "disable": "停用",
            "exit": "改为" + self.exits.get(target, ""),
            "top": "置顶",
            "bottom": "置底",
            "up": "上移",
            "down": "下移",
        }[action]
        msg = (
            f"仅对当前规则集的 {len(ids)} 条可见规则执行「{verb}」。隐藏的 {len(p['rule_ids']) - len(visible)} 条不参与。\n"
            + effects
        )
        if target == "direct":
            msg += "\n命中所选条件的流量将绕过代理。请确认只包含允许本机直连的目标。"
        if "block" in prior or moving_past_block:
            msg += "\n如果其他规则先匹配，阻断可能失效。请核对阻断范围和顺序。"
        if "direct" in prior and target != "direct":
            msg += "\n本机直连范围可能变化。请核对哪些目标仍需直连。"
        if full:
            msg += "\n全匹配影响其余未命中的流量。请核对例外规则和默认出口。"
        if any("full:" + host in r.get("domain", []) for host in probes.HOSTS for r in rows):
            msg += "\n所选条件含对照域名。若更改其出口或优先级，内置对照可能不可用。"
        msg += "\n本次仅修改本地草稿，可撤销。"
        dialog = confirm(
            self.app.root, "确认批量操作", msg, "确认" + verb, apply, protected or moving_past_block
        )
        self._impact_button(dialog, p, lambda: (draft, ids[0] if len(ids) == 1 else None))

    @staticmethod
    def _neighbors(rows, index, short=False):
        def label(i):
            row = rows[i]
            name = row.get("remarks") or "未命名"
            if short:
                name = _short(name.replace("\n", " "), 10)
            # In the final table the following row has moved down one place.
            number = i + 1 + (i >= index)
            return f"第 {number} 条「{name}」"

        prev = label(index - 1) if index else "表头"
        following = label(index) if index < len(rows) else "表尾"
        return f"前面　{prev}　　后面　{following}"

    def _position(self, win, p, rid=None):
        rows = list(p["rules"])
        selected = self.tree.selection()
        if rid:
            start = self.position[rid]
            rows.pop(start)
        else:
            start = editor.insertion(p)
        limit = len(rows) + 1
        linebar = line(win.body, space=0)
        text(linebar, "移动到" if rid else "插入位置", "Strong", "left")
        number = tk.StringVar(win, value=str(start + 1))
        auto = f"自动推荐（第 {start + 1} 条）"
        choice = tk.StringVar(win, value="指定序号" if rid else auto)
        options = {auto: start, "指定序号": None}
        if not rid and len(selected) == 1:
            anchor = self.position[selected[0]]
            options.update({"所选规则之前": anchor, "所选规则之后": anchor + 1})

        def chosen():
            index = options[choice.get()]
            if index is not None:
                number.set(str(index + 1))
            else:
                field.focus_set()
                field.selection_range(0, "end")

        if not rid:
            combo(linebar, choice, options, 21, "position_mode", chosen)
        text(linebar, "第", "Text", "left")
        field = entry(linebar, number, 6, "position")
        hint = "条。按全表计数，含停用和隐藏行。"
        if not rid and len(selected) > 1:
            hint = "条。多选时按全表编号，不设锚点。"
        text(linebar, hint, "Muted", "left")
        win.neighbors = tk.StringVar(win)
        detail = text(win.body, win.neighbors, "Muted")

        def update(*_):
            if not rid and choice.get() != "指定序号" and number.get() != str(options[choice.get()] + 1):
                choice.set("指定序号")
            try:
                index = editor.position_index(number.get(), limit)
            except Refused as exc:
                win.neighbors.set(str(exc))
                detail.configure(style="Warning.TLabel")
                return
            win.neighbors.set(self._neighbors(rows, index, True))
            detail.configure(style="Muted.TLabel")

        number.trace_add("write", update)
        update()

        def position():
            return editor.position_index(number.get(), limit), choice.get() != auto

        return position

    def _review_position(self, win, p, draft, key, finish, manual):
        notes = editor.position_notes(p, draft, key)
        moving = key in p["rule_ids"]
        rows = list(draft["rules"])
        index = draft["rule_ids"].index(key)
        row = rows.pop(index)
        neighbors = self._neighbors(rows, index)
        if not manual and not notes and neighbors == self._neighbors(rows, index, True):
            finish()
            return
        source = f"原第 {self.position[key] + 1} 条" if moving else "新增规则"
        lines = [
            f"{source}「{row.get('remarks') or '未命名'}」排在完整规则集第 {index + 1} 条。",
            neighbors,
            "编号包含停用和隐藏的行。其余规则的相对顺序保持不变。",
            *notes,
            "只写入这套规则的本地草稿。可撤销，不会更新外部副本。",
        ]
        preview = Dialog(win, "核对规则位置", "position_preview", 680, 425)
        self.app.read_list(preview, "\n\n".join(lines))

        def accept():
            preview.destroy()
            finish()

        self._impact_button(preview, p, lambda: (draft, key))
        preview.present("确认移动" if moving else "确认插入", accept)

    def _store_edit(self, win, p, draft, key):
        require(p == self.app.p, "规则已变化，请返回列表重新核对。")
        self.last = [key]
        self.reveal = None
        self.app.commit(draft, "规则已保存到本地草稿。可在本页右上角预览并确认更新。", rule_ids=[key])
        win.destroy()
        if self.tree.exists(key):
            self.tree.see(key)
            self.tree.focus(key)
        else:
            self.reveal = key
            self.app.notice(
                f"已保存为第 {self.position[key] + 1} 条。该条不符合当前筛选，点「清除筛选」可定位。"
            )

    def move_to(self):
        ids = self.tree.selection()
        require(len(ids) == 1, "请先选中一条规则。")
        rid = ids[0]
        p = self.app.p
        win = Dialog(self.app.root, "移动到第 N 条", "move_rule", 700)
        old = self.position[rid]
        text(
            win.body,
            f"原第 {old + 1} 条「{_short(p['rules'][old].get('remarks') or '未命名', 32)}」。输入移动后的最终编号。",
            "Body",
            wraplength=640,
        )
        position = self._position(win, p, rid)

        def propose():
            index, _ = position()
            require(index != old, "已在此位置，请更改序号或取消。")
            draft = deepcopy(p)
            editor.move_rule(draft, rid, index)
            return draft, rid

        def save():
            draft, _ = propose()
            self._review_position(win, p, draft, rid, lambda: self._store_edit(win, p, draft, rid), True)

        self._impact_button(win, p, propose)
        win.present("预览移动", save)

    def edit(self, existing=False):
        p = self.app.p
        rid = self.tree.selection()[0] if existing else None
        choice = p["modes"].get(self.mid)
        initial = "HOME" if not choice or "HOME" in choice["selected"] else p["default"]
        old = p["rules"][self.position[rid]] if existing else dict(enabled=True, outboundTag=initial)
        win = Dialog(self.app.root, "编辑本工具规则" if rid else "新增本工具规则", "rule_edit", width=700)

        def row(label, in_panel=None):
            bar = line(in_panel or win.body, space=0)
            text(bar, label, "Text", "left", width=15)
            return bar

        name = tk.StringVar(value=old.get("remarks", ""))
        enabled = tk.BooleanVar(value=old["enabled"])
        dest = tk.StringVar(value=self.exits[old["outboundTag"]])
        entry(row("规则名称"), name, 34, "name", True)
        main = row("目标出口")
        combo(main, dest, self.exits.values(), 18, "exit")
        ttk.Checkbutton(main, text="启用", variable=enabled, name="enabled").pack(side="left")
        text(
            win.body,
            "每行一个域名。精确匹配用 full:example.org，包含子域用 domain:example.org。",
            "Muted",
        )
        domains = tk.Text(
            win.body,
            name="domains",
            height=3,
            width=65,
            relief="solid",
            borderwidth=1,
            undo=True,
            wrap="none",
            font="TkDefaultFont",
        )
        domains.insert("1.0", "\n".join(old.get("domain", [])))
        domains.pack(fill="x", pady=4)
        ip_row = row("IP / 网段")
        position = None if rid else self._position(win, p)
        keys = ("ip", "process", "inboundTag", "protocol", "network", "port")
        summary = tk.StringVar()
        basis = deepcopy(old)
        scopes = SCOPES
        scope = tk.StringVar(value=scopes[old.get("ruleType", 0)])
        advanced = ttk.Frame(win.body)
        vals = {}

        def toggle():
            if advanced.winfo_manager():
                advanced.pack_forget()
                domains.configure(height=3)
            else:
                advanced.pack(fill="x")
                domains.configure(height=2 if rid else 1)
            win.fit()

        tools = line(win.body, space=1)
        button(tools, "展开 / 收起高级匹配", toggle, "Inline.Link", "advanced")
        text(tools, summary, "Muted", "left")
        scope_row = row("适用范围", advanced)
        combo(scope_row, scope, scopes.values(), 16, "scope")
        button(scope_row, "单条规则 JSON", lambda: edit_json(), "Inline.Link", "json", True)
        for k, label in zip(keys, ("IP / 网段", "进程", "入站标签", "协议")):
            initial = old.get(k, "")
            if isinstance(initial, list):
                initial = " | ".join(initial)
            vals[k] = tk.StringVar(value=initial)
            field = entry(ip_row if k == "ip" else row(label, advanced), vals[k], 30, k, True)
            if k == "ip":
                hint(field, "可填 IPv4、IPv6 或 CIDR 网段。域名、IP 和进程分别匹配，共用端口和网络限制。")
        text(ip_row, "多项用 空格 | 空格 分隔", "Muted", "left")
        transport = row("网络", advanced)
        vals["network"] = tk.StringVar(value=old.get("network", ""))
        vals["port"] = tk.StringVar(value=old.get("port", ""))
        entry(transport, vals["network"], 12, "network")
        text(transport, "端口", "Text", "left")
        entry(transport, vals["port"], 16, "port", True)
        text(advanced, "IP、进程、入站和协议可用空格 | 空格分隔多项。保持不动会保留原字段。", "Muted")

        def read_form():
            r = deepcopy(basis)
            for key, v in (
                ("remarks", name.get()),
                ("enabled", enabled.get()),
                ("outboundTag", self.tags[dest.get()]),
                ("ruleType", next(k for k, v in scopes.items() if v == scope.get())),
            ):
                if basis.get(key, 0 if key == "ruleType" else "") != v:
                    r[key] = v
            lines = [v.strip() for v in domains.get("1.0", "end-1c").splitlines() if v.strip()]
            if lines != basis.get("domain", []):
                r["domain"] = lines
            for k, var in vals.items():
                val = var.get().strip()
                if k in policy.ARRAYS:
                    original = basis.get(k, [])
                    if val == " | ".join(original):
                        continue
                    r[k] = [v.strip() for v in val.split(" | ") if v.strip()]
                elif basis.get(k, "") != val:
                    r[k] = val
            return r

        def describe(*_):
            active = [
                label
                for k, label in zip(keys, ("IP", "进程", "入站", "协议", "网络", "端口"))
                if vals[k].get()
            ]
            summary.set("，".join([scope.get(), *active]))

        for v in [scope, *vals.values()]:
            v.trace_add("write", describe)
        describe()

        def edit_json():
            popup = Dialog(win, "高级编辑，仅修改这一条本地规则", "raw_rule", 740)
            text(
                popup.body,
                "请保留原编号。应用后会回到普通表单，仍需保存到草稿。规则可能含私人域名，请勿外传。",
                "Muted",
                wraplength=665,
            )
            area = tk.Text(
                popup.body,
                name="data",
                width=76,
                height=16,
                wrap="word",
                undo=True,
                relief="solid",
                borderwidth=1,
            )
            area.insert("1.0", json.dumps(read_form(), indent=2, ensure_ascii=False))
            area.pack(fill="both", expand=True, pady=4)

            def apply():
                nonlocal basis
                try:
                    parsed = decode(area.get("1.0", "end-1c"))
                except json.JSONDecodeError as exc:
                    raise Refused(f"第 {exc.lineno} 行第 {exc.colno} 列的 JSON 无效，请检查标点") from None
                row = policy.normalize([parsed])[0]
                require(row.get("id") == old.get("id"), "请保留这条规则原来的编号")
                require(row.get("outboundTag") in self.exits, "该出口不属于本工具，请通过表单选择")
                basis = row
                name.set(row.get("remarks", ""))
                enabled.set(row["enabled"])
                dest.set(self.exits[row["outboundTag"]])
                scope.set(scopes[row.get("ruleType", 0)])
                domains.delete("1.0", "end")
                domains.insert("1.0", "\n".join(row.get("domain", [])))
                for k, v in vals.items():
                    v.set(" | ".join(row.get(k, [])) if k in policy.ARRAYS else row.get(k, ""))
                popup.destroy()

            popup.present("应用到表单", apply)

        def propose():
            r = read_form()
            if old.get("ip") != r.get("ip"):
                matcher.validate_ips(r.get("ip", []))
            require(
                any(r.get(k) for k in (*policy.ARRAYS, "network", "port")), "请至少填写一种有效的匹配条件"
            )
            draft = deepcopy(p)
            index, manual = position() if position else (None, False)
            key = editor.edit_rule(draft, r, rid, index=index)
            return draft, key, manual

        def save():
            draft, key, manual = propose()

            def finish():
                self._store_edit(win, p, draft, key)

            if not rid:
                self._review_position(win, p, draft, key, finish, manual)
                return
            r = draft["rules"][self.position[rid]]
            if old != r and (old["outboundTag"] in ("block", "direct") or editor.catchall(old)):
                tag = old["outboundTag"]
                if tag == "block":
                    note = "原先阻断的连接可能被放行。请核对修改后的阻断范围。"
                elif tag == "direct":
                    note = "命中直连的流量会绕过代理。请核对哪些目标仍需直连。"
                else:
                    note = "原先的全匹配规则影响其余未命中的流量。请核对例外规则和默认出口。"
                dialog = confirm(
                    win,
                    "核对保护规则",
                    f"第 {self.position[rid] + 1} 条原出口为{self.exits[tag]}。{note}本次仅修改本地草稿。",
                    "确认更改",
                    finish,
                    True,
                )
                self._impact_button(dialog, p, lambda: (draft, key))
            else:
                finish()

        self._impact_button(win, p, lambda: propose()[:2])
        win.present("保存到草稿", save)

    def import_rules(self, clipboard=False):
        data = None
        if clipboard:
            try:
                data = decode(self.app.root.clipboard_get())
            except (tk.TclError, ValueError):
                raise Refused("未读到可用的规则 JSON。请先复制规则数组或本工具的完整规则导出") from None
        win = Dialog(self.app.root, "预览导入到本地的规则", "import_rules", 925, 610)
        try:
            self.importer = Importer(self.app, win.body, win, data)
        except Exception:
            win.destroy()
            raise

    def export(self):
        self.app.copy(json.dumps(policy.export_rules(self.app.p), ensure_ascii=False, indent=2))
        self.app.notice("已复制全部规则与默认策略，不含节点。规则可能含私人域名，请勿公开。")

    def defaults(self):
        p = self.app.p
        win = Dialog(self.app.root, "默认出口和域名策略", "defaults")
        d = tk.StringVar(value=self.exits[p["default"]])
        s = tk.StringVar(value=p["domainStrategy"])
        text(
            win.body,
            "规则从上往下匹配，均未命中时才走默认出口。全匹配规则可能遮挡默认出口。",
            "Body",
            wraplength=570,
        )
        bar = line(win.body)
        combo(bar, d, self.exits.values(), 18, "exit")
        combo(bar, s, policy.STRATEGIES, 19, "strategy")
        notes = tk.StringVar(value=STRATEGIES[s.get()])
        s.trace_add("write", lambda *_: notes.set(STRATEGIES.get(s.get(), "")))
        text(win.body, notes, "Muted", wraplength=555)
        text(win.body, "本机直连会绕过代理。请先核对阻断、直连和防漏要求。", "Warning")

        def propose():
            draft = deepcopy(p)
            draft.update(default=self.tags[d.get()], domainStrategy=s.get())
            return draft, None

        def done():
            require(p == self.app.p, "规则已变化，请返回列表重新核对。")
            draft, _ = propose()
            self.app.commit(draft, "已修改本工具的默认出口和域名策略。")
            win.destroy()

        self._impact_button(win, p, propose)
        win.present("确认保存到草稿", done)

    def match(self):
        impact_ui.show(self)

    def compare(self):
        compare_ui.show(self)
