"""Two guided pages, also used by the everyday Add/Replace and Import commands."""

import tkinter as tk
from tkinter import ttk
from copy import deepcopy

import editor
import egress
import hy2_core
import node_jobs
import nodes
import policy
import sources
from common import Refused, decode, digest, reason, require
from toolbar import divider, panel, tool
from widgets import Dialog, button, clear, combo, confirm, enable, entry, grid, line, sync, text

EXITS = editor.EXITS
KINDS = editor.KINDS
LABELS = {v: k for k, v in EXITS.items()}


def rule_targets(row):
    fields = [
        (k, sep)
        for k, sep in (
            ("domain", ""),
            ("ip", ""),
            ("process", "进程 "),
            ("protocol", "协议 "),
            ("inboundTag", "入站 "),
            ("network", ""),
            ("port", "端口 "),
        )
        if row.get(k)
    ]
    return "　".join(sep + ("、".join(row[k]) if isinstance(row[k], list) else row[k]) for k, sep in fields)


def kind_of(row):
    if row["ConfigType"] == 5:
        return "VLESS"
    try:
        fm = decode(row["Finalmask"] or "{}")
        return "跳跃 HY2" if any(v.get("type") == "udphop" for v in fm.get("udp", [])) else "固定 HY2"
    except (TypeError, ValueError, AttributeError):
        return "HY2　待核对"


def unique_name(alias, used):
    name = alias.strip()
    suffix = 2
    while name.casefold() in used:
        name = alias + " (" + str(suffix) + ")"
        suffix += 1
    used.add(name.casefold())
    return name


class NodePicker:
    def guess(self, alias):
        # A renamed built-in exit can mean something else to this user.
        tag = editor.propose(alias)
        return tag if tag and self.labels[tag] == egress.BUILTIN[tag] else ""

    def __init__(self, app, parent, dialog=None, nid=None, *, profiles=None):
        self.app, self.dialog, self.nid = app, dialog, nid
        self.parent = parent
        self.old = app.p["nodes"].get(nid)
        self.groups = {}
        self.new_groups = set()
        self.labels = egress.labels(app.p)
        self.existing = {n["source"]: k for k, n in app.p["nodes"].items() if n["source"]}
        if profiles is None:
            profiles = sources.profiles(app.data())
        self.options = {r["IndexId"]: r for r in profiles}
        self.names = {}
        used = {n["alias"].casefold() for n in app.p["nodes"].values()}
        for i, r in self.options.items():
            name = (r.get("Remarks") or "").strip() or kind_of(r) + " 节点"
            self.names[i] = (
                app.p["nodes"][self.existing[i]]["alias"] if i in self.existing else unique_name(name, used)
            )
        self.suggestions = {
            k: self.guess(r.get("Remarks") or "") for k, r in self.options.items() if k not in self.existing
        }
        row = line(parent)
        text(row, "v2rayN 本地节点库　只读", "Strong", "left")
        text(
            row,
            "可按 Ctrl 或 Shift 多选。只添加已分组的节点。"
            if not nid
            else "新节点会接替原节点在组合中的位置。",
            "Muted",
            "left",
        )
        tool(row, "从剪贴板识别一个节点", self.clipboard, "Action", "paste", True, glyph="import")
        self.find = tk.StringVar()
        search = line(parent)
        text(search, "查找", "Body", "left")
        entry(search, self.find, 17, "find")
        self.find.trace_add("write", lambda *_: self.paint())
        if not nid:
            self.suggest = tool(search, "采用分组建议", self.use_suggestions, "Action", "suggest")
            divider(search)
            self.assign_bar = ttk.Frame(search)
            self.assign_bar.pack(side="left", fill="x", expand=True)
            self.assign_controls()
        bottom = line(parent, side="bottom")
        self.count = tk.StringVar()
        text(bottom, self.count, "Accent", "left", fill="x")
        if dialog:
            self.accept = dialog.present("确认替换" if nid else "确认添加", self.done).accept
        else:
            self.accept = button(bottom, "确认分组并继续", self.done, "Primary", "next", True)
        text(
            line(parent, side="bottom"),
            "分组建议仅依据备注。请核实节点身份、证书和出口后再确认。不会切换或修改原节点。",
            "Muted",
        )
        self.tree = grid(
            parent,
            [("原节点 / 本地别名", 260), ("协议", 140), ("备注建议", 152), ("确认分组", 186)],
            key="candidates",
            many=not nid,
            height=6,
        )
        panel(self.tree)
        self.tree.bind("<<TreeviewSelect>>", self.selection)
        self.paint()

    def assign_controls(self):
        bar = self.assign_bar
        clear(bar)
        self.labels = egress.labels(self.app.p)
        self.assign = []
        if self.labels == egress.BUILTIN:
            for key, label in (("LC", "分到莱卡云"), ("HOME", "分到家宽")):
                self.assign.append(
                    tool(bar, label, lambda k=key: self.assign_group(k), "Subtle", key.lower())
                )
        else:
            self.target = tk.StringVar(bar, value="分配出口…")
            self.destinations = {v: k for k, v in self.labels.items()}

            def apply():
                self.assign_group(self.destinations[self.target.get()])
                self.target.set("分配出口…")

            self.dest = combo(bar, self.target, self.destinations, 25, "group", apply)
            self.assign.append(self.dest)
        self.assign.append(tool(bar, "不添加", lambda: self.assign_group(""), key="skip"))
        tool(bar, "新增出口", self.new_exit, "Action", "new_exit", True, glyph="add")

    def new_exit(self):
        win = Dialog(self.dialog or self.app.root, "新增出口", "new_exit", 480)
        name = tk.StringVar(win)
        field = entry(line(win.body), name, 22, "name", True)
        text(
            win.body,
            "新增出口先存入草稿。取消添加节点时空出口仍保留，可在「管理出口」移除。",
            "Muted",
            wraplength=432,
        )

        def add():
            draft = deepcopy(self.app.draft.project)
            key = egress.add(draft, name.get())
            self.app.draft._edit(draft, self.app.draft.sid)
            self.new_groups.add(key)
            self.app.edited("空出口已保留在草稿。取消添加节点后可在「管理出口」移除。")
            win.destroy()
            self.assign_controls()
            self.assign_group(key)

        win.present("新增出口", add)
        field.focus_set()
        field.bind("<Return>", lambda _: add())

    def paint(self):
        words = self.find.get().strip().casefold()
        lines = []
        for i, r in self.options.items():
            hint = self.suggestions.get(i, "")
            assigned = self.groups.get(i, "")
            if i in self.existing:
                assigned = self.app.p["nodes"][self.existing[i]]["exit"]
            elif self.nid:
                assigned = self.old["exit"]
            state = self.labels.get(assigned, "不添加")
            if i in self.existing:
                state += "　已添加"
            vals = self.names[i], kind_of(r), self.labels.get(hint, "请手动分组"), state
            if words in " ".join(vals).casefold():
                lines.append((i, vals, "muted" if i in self.existing else "good" if assigned else ""))
        sync(self.tree, lines)
        self.selection()

    def selection(self, *_):
        selected = self.tree.selection()
        if self.nid:
            ok = len(selected) == 1 and self.existing.get(selected[0], self.nid) == self.nid
            self.count.set("将保留别名和组合关联" if ok else "请选一个未被其他条目使用的原节点")
            enable(self.accept, ok)
            return
        for b in self.assign:
            enable(b, any(i not in self.existing for i in selected))
        enable(self.suggest, any(self.suggestions.get(i) for i in self.tree.get_children()))
        hidden = len(self.groups.keys() - set(self.tree.get_children()))
        if not self.options:
            msg = "未找到 VLESS 或 HY2。请核对安装位置，或先在 v2rayN 导入节点。"
        elif not self.groups:
            msg = (
                "先选中节点并分组，或采用可见行的建议。"
                if not self.existing
                else "已添加的原节点请到节点库刷新。"
            )
        else:
            msg = f"待添加 {len(self.groups)} 条　涉及 {len(set(self.groups.values()))} 个出口"
            if hidden:
                msg += f"　含筛选外 {hidden} 条，请清除搜索核对"
        self.count.set(msg)
        enable(self.accept, self.groups and not hidden)

    def assign_group(self, tag):
        for i in self.tree.selection():
            if i not in self.existing:
                if tag:
                    self.groups[i] = tag
                else:
                    self.groups.pop(i, None)
        self.paint()

    def use_suggestions(self):
        for i in self.tree.get_children():
            if self.suggestions.get(i) and i not in self.groups:
                self.groups[i] = self.suggestions[i]
        self.paint()

    def done(self):
        if self.app.busy:
            return
        if self.nid:
            source = self.tree.selection()[0]
            self.app.refresh_nodes([(self.nid, source)], self.dialog, selection=self.tree.selection)
            return
        require(self.groups, "请先分组")
        groups = self.groups.copy()
        request = node_jobs.Request(self.app, self.tree, lambda: groups == self.groups)
        draft = deepcopy(self.app.p)
        data = self.app.data()
        options, names = self.options, self.names
        added, evidence, failed = [], [], []
        tip = "新增出口已保留在草稿，可在管理出口中移除。" if self.new_groups else "原草稿未改动。"

        def prepare():
            raw = sources.profiles(data, groups)
            settings = sources.app_settings(data)
            checked = False
            for j, (source, tag) in enumerate(groups.items()):
                row = raw[source]
                try:
                    require(
                        all(row.get(k) == v for k, v in options[source].items()),
                        "选择期间节点库已改变，请重新打开添加页面",
                    )
                    if not checked:
                        checked = nodes.check_adapter(draft["location"], [row])
                    item = nodes.candidate(
                        nodes.from_profile(row, settings, evidence=evidence), tag, names[source], source
                    )
                    added.append(nodes.put(draft, item, confirmed=True))
                except Exception as exc:
                    failed.append(source)
                    if isinstance(exc, hy2_core.Blocked):
                        raise hy2_core.Blocked(exc.result, f"第 {j + 1} 个节点未添加。", tip) from None
                    raise Refused(
                        f"第 {j + 1} 个节点未添加。{reason(exc)}。请返回节点选择页核对原节点。"
                        "本次分组未写入。" + tip
                    ) from None
            return raw, settings

        try:
            result = request.run(prepare)
        except Exception:
            if failed and self.tree.exists(failed[0]):
                self.tree.selection_set(failed[0])
                self.tree.see(failed[0])
            raise
        if result is None:
            return
        raw, settings = result

        def check():
            require(
                sources.profiles_unchanged(data, raw, settings),
                "确认期间原节点或 v2rayN 设置已变，请重新打开添加页面。原草稿未改动。",
            )

        note = f"已添加 {len(raw)} 个原节点的本地引用。"
        if len(raw) == 1 and evidence:
            note += "HY2 使用 Xray　·　" + evidence[0].basis
        if not request.commit(draft, check, note, added):
            return
        self.app.hy2_checked = evidence
        if self.dialog:
            self.dialog.destroy()
        else:
            self.app.guide()

    def clipboard(self):
        try:
            value = self.app.root.clipboard_get()
        except tk.TclError:
            raise Refused("剪贴板没有文本。请先在 v2rayN 复制一条原节点的分享链接") from None
        data, location = self.app.data(), self.app.p["location"]

        def read():
            return nodes.read_text(value, sources.app_settings(data), data, location=location)

        request = node_jobs.Request(self.app, self.tree)
        info = request.run(read)
        if info is None:
            return
        win = Dialog(
            self.dialog or self.app.root, "确认替换节点" if self.old else "确认添加节点", "paste_preview"
        )
        text(win.body, "已识别　" + info["form"] + "。" + KINDS[info["kind"]], "Accent")
        text(win.body, info["note"], "Body", wraplength=590)
        raw = info["alias"] or KINDS[info["kind"]] + " 节点"
        used = {n["alias"].casefold() for n in self.app.p["nodes"].values()}
        alias = tk.StringVar(value=self.old["alias"] if self.old else unique_name(raw, used))
        labels = egress.labels(self.app.p)
        by_name = {label: key for key, label in labels.items()}
        guessed = labels.get(self.guess(raw), "")
        tag = tk.StringVar(value=labels[self.old["exit"]] if self.old else guessed)
        bar = line(win.body)
        text(bar, "本地别名", "Text", "left")
        entry(bar, alias, 30, "alias", True)
        bar = line(win.body)
        text(bar, "所属出口", "Text", "left")
        choice = combo(bar, tag, by_name, 30, "group")
        if self.old:
            enable(choice, False)
            item = nodes.candidate(info["outbound"], self.old["exit"], self.old["alias"])
            text(
                win.body,
                "将替换来源　" + raw + "。" + ("、".join(nodes.changes(self.old, item)) or "参数相同"),
                "Warning",
                wraplength=590,
            )
            if self.old["source"]:
                text(
                    win.body,
                    "原来的节点库关联将解除，之后不再跟随该原节点刷新。原节点和组合编号保留。",
                    "Warning",
                    wraplength=590,
                )
        text(
            win.body,
            "只保存这次复制的内容。链接不能证明出口身份，请在本机核实证书和归属后再确认。",
            "Body",
            wraplength=590,
        )

        def accept():
            require(tag.get() in by_name, "请选择原节点的真实出口")
            chosen, name = tag.get(), alias.get()
            confirm = node_jobs.Request(self.app, win, lambda: tag.get() == chosen and alias.get() == name)
            if not request.current() or self.app.busy:
                return

            def check():
                if info["kind"].startswith("HY2"):
                    require(read() == info, "核对期间来源改变，请重新复制并导入")

            draft = deepcopy(self.app.p)
            item = nodes.candidate(info["outbound"], by_name[chosen], name)
            nid = nodes.put(draft, item, self.nid, True)
            if not confirm.commit(draft, check, "已按剪贴板内容保存本地节点。", [nid]):
                return
            win.destroy()
            if self.dialog:
                self.dialog.destroy()
            else:
                self.app.guide()

        win.present("确认替换" if self.nid else "确认添加", accept)


class Importer:
    def __init__(self, app, parent, dialog=None, clipboard=None, prefill=None):
        self.app, self.parent, self.dialog = app, parent, dialog
        self.clipboard = clipboard
        self.original = digest(app.p)
        self.sid = app.draft.sid
        self.options = {}
        self.mode = tk.StringVar(value="替换全部本地规则")
        self.source = tk.StringVar()
        self.exits = egress.labels(app.p, True)
        self.tags = {name: tag for tag, name in self.exits.items()}
        self.target = tk.StringVar()
        self.msg = tk.StringVar()
        self.detail = tk.StringVar()
        self.rows = []
        self.strategy = None
        self.data = None
        self.mapping = {}
        self.sources = {}
        self.current_tag = None
        self.legacy = getattr(app, "migration_names", {})
        bar = line(parent)
        if clipboard is None:
            opts = sources.routes(app.data())
            self.options = {
                f"{j + 1}　{r['Remarks']}（{r['RuleNum']} 条）" + ("　当前" if r["IsActive"] else ""): r
                for j, r in enumerate(opts)
            }
            text(bar, "v2rayN 原规则（只读）", "Strong", "left")
            combo(bar, self.source, self.options, 32, "source", self.load)
            default = next((k for k, v in self.options.items() if prefill and v["Id"] == prefill), None)
            default = default or next(
                (k for k, v in self.options.items() if v["RuleNum"] and v["IsActive"]), None
            )
            self.source.set(default or next((k for k, v in self.options.items() if v["RuleNum"]), ""))
        else:
            text(bar, "剪贴板规则　仅导入本工具", "Strong", "left")
        if app.p["rules"]:
            combo(bar, self.mode, ("替换全部本地规则", "追加到本地末尾"), 17, "operation", self.paint)
        self.info = tk.StringVar()
        self.show_rows = tool(bar, "查看原规则", self.details, "Link", "originals", True)
        text(line(parent, space=2), self.info, "Muted", wraplength=820)
        bottom = line(parent, side="bottom")
        text(bottom, self.msg, "Accent", "left", fill="x", wraplength=625)
        if dialog:
            self.accept = dialog.present("确认导入", self.done).accept
        else:
            self.accept = button(bottom, "确认导入并继续", self.done, "Primary", "next", True)
        extra = line(parent, side="bottom")
        text(extra, self.detail, "Warning", wraplength=830)
        self.assign = line(parent, side="bottom")
        self.map_hint = tk.StringVar()
        text(self.assign, self.map_hint, "Body", "left")
        combo(self.assign, self.target, self.tags, 24, "dest")
        self.map_button = button(self.assign, "应用映射", self.assign_tag, key="map")
        self.tree = grid(
            parent,
            [("涉及规则", 80), ("位置", 120), ("原出站", 170), ("本地出口", 142), ("当前组合线路", 248)],
            key="preview",
            height=5,
        )
        self.tree.bind("<<TreeviewSelect>>", self.selected)
        panel(self.tree)
        self.load()

    def load(self):
        try:
            self.mapping = {}
            self.sources = {}
            self.current_tag = None
            self.target.set("")
            if self.clipboard is not None:
                self.data = self.clipboard
                self.strategy = self.app.p["domainStrategy"]
                self.name = "剪贴板"
                self.ident = None
            else:
                require(
                    self.source.get() in self.options,
                    "没有可读取的规则集。可以在分流规则页新建，或从剪贴板导入",
                )
                source = self.options[self.source.get()]
                self.ident = source["Id"]
                self.name = source["Remarks"]
                self.data, self.strategy = sources.routes(self.app.data(), self.ident)
            self.rows, self.removed = policy.import_plan(self.data, self.legacy)
            self.logical = isinstance(self.data, dict)
            self.fixed = policy.fixed_tags(self.app.p, self.logical, self.data)
            self.originals = self.data.get("exits", {}) if self.logical else {}
            require(
                (not self.logical or self.data["default"].strip())
                and all(
                    isinstance(r.get("outboundTag"), str) and r["outboundTag"].strip() for r in self.rows
                ),
                "原规则中有缺失的出站，请检查原始规则集",
            )
            self.paint()
        except Exception as exc:
            self.rows = []
            self.info.set("")
            enable(self.show_rows, False)
            sync(self.tree, [])
            self.msg.set("未能导入。" + reason(exc))
            self.detail.set("请改选原有的正常规则集。原件未改动。")
            enable(self.accept, False)
            enable(self.map_button, False)

    def details(self):
        if not self.rows:
            return
        win = Dialog(self.dialog or self.app.root, "原规则与出口映射", "originals", 875, 495)
        table = grid(
            win.body,
            [("#", 55), ("规则", 150), ("原出站", 124), ("本地出口", 130), ("条件", 303)],
            "originals",
        )
        panel(table)
        links = {**self.fixed, **self.mapping}
        items = []
        for i, row in enumerate(self.rows):
            tag = row["outboundTag"]
            label = ("" if row["enabled"] else "停　") + row.get("remarks", "")
            items.append(
                (
                    str(i),
                    (i + 1, label, tag, self.exits.get(links.get(tag), "待指定"), rule_targets(row)),
                    "",
                )
            )
        sync(table, items)
        win.actions.children["cancel"].pack_forget()
        win.present("返回", win.destroy)
        table.focus_set()

    def suggested(self, tag):
        if not self.ident or tag in self.fixed or tag in self.mapping:
            return None
        # Only suggest an explicit mapping from this very source. Never infer a region from a label.
        links = {
            origin.get("mapped")
            for origin in self.app.p.get("origins", {}).values()
            if origin.get("source_id") == self.ident
            and origin.get("original") == tag
            and not origin.get("edited")
        }
        return next(iter(links)) if len(links) == 1 and links <= self.exits.keys() else None

    def selected(self, *_):
        selection = self.tree.selection()
        tag = self.sources.get(selection[0]) if selection and self.rows else None
        suggested = self.suggested(tag) if tag else None
        if tag != self.current_tag:
            self.target.set(self.exits.get(self.mapping.get(tag, suggested), ""))
        self.current_tag = tag
        count = len(self.groups.get(tag, [])) if tag else 0
        hint = "上次映射，需确认" if suggested else "统一指定出口"
        self.map_hint.set(f"{count} 条规则　{hint}" if tag not in self.fixed else "内置映射，无需分配")
        enable(self.map_button, self.current_tag and self.current_tag not in self.fixed)

    def assign_tag(self):
        require(self.current_tag and self.current_tag not in self.fixed, "请选择需要映射的出站")
        require(self.target.get() in self.tags, "请明确选择这个出站的逻辑出口。锁定某一协议的规则请取消导入")
        self.mapping[self.current_tag] = self.tags[self.target.get()]
        self.paint()

    def build(self):
        return editor.imported(
            self.app.p,
            self.data,
            self.name,
            self.strategy,
            {key: self.mapping[key] for key in self.sources.values() if key in self.mapping},
            self.mode.get().startswith("替换"),
            self.legacy,
            self.ident,
        )[0]

    def paint(self):
        if not self.rows:
            return
        labels = {**self.fixed, **self.mapping}
        missing = []
        rendered = []
        self.sources = {}

        def append(key, number, name, tag, conditions):
            self.sources[key] = tag
            source = tag
            if tag in self.originals:
                # Names are descriptive only. Keep a visible hint that this
                # project's "Japan" can differ from the imported "Japan".
                source = f"[{tag[-6:]}] {self.originals[tag]}"
            mapped = labels.get(tag)
            if not mapped:
                missing.append(key)
            values = (number, name, source, self.exits.get(mapped, "请选择出口"), conditions)
            rendered.append((key, values, "" if mapped else "warn"))

        self.groups = {}
        for j, r in enumerate(self.rows):
            self.groups.setdefault(r["outboundTag"], []).append(j)
        enable(self.show_rows, True)
        current = self.app.p["modes"].get(self.app.book.mid)
        if current and current.get("rule_set") != self.sid:
            current = None

        def route(tag):
            if tag not in labels:
                return "待指定"
            dest = labels[tag]
            if dest in egress.ACTIONS:
                return self.exits[dest]
            return editor.label(self.app.p, current, dest) if current else "创建组合时选线路"

        chosen = "当前组合「" + current["name"] + "」" if current else "未选组合"
        self.info.set(
            chosen + "　·　proxy 默认归入" + self.exits["LC"] + "。同一原出站只需分配一次，协议由组合决定。"
        )
        for tag, positions in self.groups.items():
            indexes = "、".join(str(i + 1) for i in positions)
            append(str(positions[0]), str(len(positions)) + " 条", "第 " + indexes + " 条", tag, route(tag))
        if self.logical and self.mode.get().startswith("替换"):
            tag = self.data["default"]
            append("default", "默认", "未命中时", tag, route(tag))
        sync(self.tree, rendered, select=missing[:1] or None, reveal=bool(missing))
        self.selected()
        if not self.fixed.keys() >= set(self.sources.values()):
            self.assign.pack(fill="x", side="bottom", before=self.tree.master, pady=4)
        else:
            self.assign.pack_forget()
        self.detail.set("")
        enable(self.accept, False)
        if missing:
            count = len({self.sources[k] for k in missing})
            self.msg.set(f"还有 {count} 个出站需指定出口。同名不代表同一出口。")
            return
        try:
            p = self.build()
        except Refused as exc:
            self.msg.set("未能导入。" + reason(exc))
            return
        old = self.app.p
        diff = policy.rule_changes(old, p)
        risk = (
            editor.impact(old, old["rule_ids"])
            if old["rules"] and self.mode.get().startswith("替换")
            else ""
        )
        alert = []
        if self.removed:
            alert.append("仅本地剔除旧工具辅助项　" + "、".join(self.removed))
        if risk:
            alert.append("将替换原本地 " + str(len(old["rules"])) + " 条，其中" + risk)
        issues = editor.warnings(p)
        if issues:
            alert.append(f"有 {len(issues)} 行需留意，导入后可在分流规则页查看。不会自动删除或添加测试规则")
        self.detail.set("\n".join(alert))
        self.msg.set(
            f"本工具规则 {diff['before']} → {diff['after']} 条。默认{self.exits[p['default']]}。{p['domainStrategy']}。仅用于智能节点。"
        )
        enable(self.accept, True)

    def done(self):
        def check():
            self.app.draft._check()
            require(
                self.sid == self.app.draft.sid and self.original == digest(self.app.p),
                "本地规则、出口或组合已变化，请重新预览",
            )
            if self.ident is not None:
                require(
                    sources.routes(self.app.data(), self.ident) == (self.data, self.strategy),
                    "预览后原规则已改变，请重新选择并核对",
                )

        check()
        old = self.app.p
        p = self.build()

        def accept():
            check()
            self.apply(p)

        if old["rules"] and self.mode.get().startswith("替换"):
            modes = [m["name"] for m in old["modes"].values() if m.get("rule_set") == self.sid]
            desc = (
                f"本地规则 {len(old['rules'])} → {len(p['rules'])} 条。"
                f"默认出口　{self.exits[old['default']]} → {self.exits[p['default']]}。\n"
                "引用组合　" + ("、".join(modes) or "未引用") + "\n"
                "仅替换此规则集草稿，可撤销。要保留两套规则，请先独立复制。"
            )
            confirm(self.dialog or self.app.root, "核对替换范围", desc, "替换草稿", accept, True)
        else:
            accept()

    def apply(self, p):
        self.app.commit(p, "原规则保持只读。已保存本工具的智能节点规则。")
        if self.dialog:
            self.dialog.destroy()
        else:
            self.app.guide()
