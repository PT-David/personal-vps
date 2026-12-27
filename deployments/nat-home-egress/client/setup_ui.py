"""Two guided pages, also used by the everyday Add/Replace and Import commands."""

import tkinter as tk
from copy import deepcopy

import editor
import nodes
import policy
import sources
from common import Refused, decode, reason, require
from widgets import Dialog, button, combo, enable, entry, grid, line, sync, text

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
    return " · ".join(sep + ("、".join(row[k]) if isinstance(row[k], list) else row[k]) for k, sep in fields)


def kind_of(row):
    if row["ConfigType"] == 5:
        return "VLESS"
    try:
        fm = decode(row["Finalmask"] or "{}")
        return "跳跃 HY2" if any(v.get("type") == "udphop" for v in fm.get("udp", [])) else "固定 HY2"
    except (TypeError, ValueError, AttributeError):
        return "HY2 · 待核对"


def unique_name(alias, used):
    name = alias.strip()
    suffix = 2
    while name.casefold() in used:
        name = alias + " (" + str(suffix) + ")"
        suffix += 1
    used.add(name.casefold())
    return name


class NodePicker:
    def __init__(self, app, parent, dialog=None, nid=None):
        self.app, self.dialog, self.nid = app, dialog, nid
        self.parent = parent
        self.old = app.p["nodes"].get(nid)
        self.groups = {}
        self.existing = {n["source"]: k for k, n in app.p["nodes"].items() if n["source"]}
        self.options = {r["IndexId"]: r for r in sources.profiles(app.data())}
        self.names = {}
        used = {n["alias"].casefold() for n in app.p["nodes"].values()}
        for i, r in self.options.items():
            name = (r.get("Remarks") or "").strip() or kind_of(r) + " 节点"
            self.names[i] = (
                app.p["nodes"][self.existing[i]]["alias"] if i in self.existing else unique_name(name, used)
            )
        self.suggestions = {
            k: editor.propose(r.get("Remarks") or "")
            for k, r in self.options.items()
            if k not in self.existing
        }
        row = line(parent)
        text(row, "v2rayN 本地节点库 · 只读", "Strong", "left")
        text(
            row,
            "可按 Ctrl 或 Shift 多选。只添加已分组的节点。"
            if not nid
            else "新节点会接替原节点在组合中的位置。",
            "Muted",
            "left",
        )
        button(row, "从剪贴板识别一个节点", self.clipboard, "Link", "paste", True)
        self.find = tk.StringVar()
        search = line(parent)
        text(search, "查找", "Body", "left")
        entry(search, self.find, 17, "find")
        self.find.trace_add("write", lambda *_: self.paint())
        if not nid:
            self.suggest = button(search, "采用分组建议", self.use_suggestions, key="suggest")
            self.assign = [
                button(search, label, lambda tag=k: self.assign_group(tag), key=key)
                for k, label, key in (
                    ("LC", "分到莱卡云", "lc"),
                    ("HOME", "分到家宽", "home"),
                    ("", "不添加", "skip"),
                )
            ]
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
        self.tree.bind("<<TreeviewSelect>>", self.selection)
        self.paint()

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
            state = EXITS.get(assigned, "不添加")
            if i in self.existing:
                state += " · 已添加"
            vals = self.names[i], kind_of(r), EXITS.get(hint, "请手动分组"), state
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
        counts = [sum(g == tag for g in self.groups.values()) for tag in policy.EXITS]
        hidden = len(self.groups.keys() - set(self.tree.get_children()))
        ready = set(self.groups.values()) | {n["exit"] for n in self.app.p["nodes"].values()}
        if not self.options:
            msg = "未找到 VLESS 或 HY2。请核对安装位置，或先在 v2rayN 导入节点。"
        elif not self.groups:
            msg = (
                "先选中节点并分组，或采用可见行的建议。"
                if not self.existing
                else "已添加的原节点请到节点库刷新。"
            )
        else:
            msg = f"待添加　莱卡云 {counts[0]} 条　家宽 {counts[1]} 条"
            if hidden:
                msg += f"　含筛选外 {hidden} 条，请清除搜索核对"
            elif len(ready) < 2 and not self.dialog:
                msg += "　还缺" + EXITS[next(g for g in policy.EXITS if g not in ready)]
        self.count.set(msg)
        enable(self.accept, self.groups and not hidden and (self.dialog or len(ready) == 2))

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
        if self.nid:
            source = self.tree.selection()[0]
            self.app.refresh_nodes([(self.nid, source)], self.dialog)
            return
        require(self.groups, "请先分组")
        draft = deepcopy(self.app.p)
        raw = sources.profiles(self.app.data(), self.groups)
        settings = sources.app_settings(self.app.data())
        for j, (source, tag) in enumerate(self.groups.items()):
            row = raw[source]
            require(
                all(row.get(k) == v for k, v in self.options[source].items()),
                "选择期间节点库已改变，请重新打开添加页面",
            )
            try:
                item = nodes.candidate(nodes.from_profile(row, settings), tag, self.names[source], source)
                nodes.put(draft, item, confirmed=True)
            except Exception as exc:
                self.tree.selection_set(source)
                self.tree.see(source)
                raise Refused("已选第 " + str(j + 1) + " 个节点未能添加。" + reason(exc)) from None
        self.app.commit(draft, "已添加 " + str(len(raw)) + " 个原节点的本地引用。")
        if self.dialog:
            self.dialog.destroy()
        else:
            self.app.guide()

    def clipboard(self):
        try:
            value = self.app.root.clipboard_get()
        except tk.TclError:
            raise Refused("剪贴板没有文本。请先在 v2rayN 复制一条原节点的分享链接") from None
        info = nodes.read_text(value, sources.app_settings(self.app.data()), self.app.data())
        win = Dialog(
            self.dialog or self.app.root, "确认替换节点" if self.old else "确认添加节点", "paste_preview"
        )
        text(win.body, "已识别　" + info["form"] + "　·　" + KINDS[info["kind"]], "Accent")
        text(win.body, info["note"], "Body", wraplength=590)
        raw = info["alias"] or KINDS[info["kind"]] + " 节点"
        used = {n["alias"].casefold() for n in self.app.p["nodes"].values()}
        alias = tk.StringVar(value=self.old["alias"] if self.old else unique_name(raw, used))
        tag = tk.StringVar(value=EXITS[self.old["exit"]] if self.old else EXITS.get(editor.propose(raw), ""))
        bar = line(win.body)
        text(bar, "本地别名", "Text", "left")
        entry(bar, alias, 30, "alias", True)
        bar = line(win.body)
        text(bar, "所属出口", "Text", "left")
        choice = combo(bar, tag, [EXITS[k] for k in policy.EXITS], 18, "group")
        if self.old:
            enable(choice, False)
            item = nodes.candidate(info["outbound"], self.old["exit"], self.old["alias"])
            text(
                win.body,
                "将替换来源　" + raw + "　·　" + ("、".join(nodes.changes(self.old, item)) or "参数相同"),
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
            require(tag.get() in LABELS, "请选择原节点的真实出口")
            draft = deepcopy(self.app.p)
            item = nodes.candidate(info["outbound"], LABELS[tag.get()], alias.get())
            nid = nodes.put(draft, item, self.nid, True)
            self.app.commit(draft, "已按剪贴板内容保存本地节点。", node_ids=[nid])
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
        self.options = {}
        self.mode = tk.StringVar(value="替换全部本地规则")
        self.source = tk.StringVar()
        self.target = tk.StringVar()
        self.msg = tk.StringVar()
        self.detail = tk.StringVar()
        self.rows = []
        self.strategy = None
        self.data = None
        self.mapping = {}
        self.legacy = sources.legacy(app.folder).get("names", {})
        bar = line(parent)
        if clipboard is None:
            opts = sources.routes(app.data())
            self.options = {
                f"{j + 1} · {r['Remarks']}（{r['RuleNum']} 条）" + (" · 当前" if r["IsActive"] else ""): r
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
            text(bar, "剪贴板规则 · 仅导入本工具", "Strong", "left")
        if app.p["rules"]:
            combo(bar, self.mode, ("替换全部本地规则", "追加到本地末尾"), 17, "operation", self.paint)
        bottom = line(parent, side="bottom")
        text(bottom, self.msg, "Accent", "left", fill="x", wraplength=625)
        if dialog:
            self.accept = dialog.present("确认导入", self.done).accept
        else:
            self.accept = button(bottom, "确认导入并继续", self.done, "Primary", "next", True)
        extra = line(parent, side="bottom")
        text(extra, self.detail, "Warning", wraplength=830)
        self.assign = line(parent, side="bottom")
        text(self.assign, "修改未确定的出站　选中一行，指定同名出站的出口", "Body", "left")
        combo(self.assign, self.target, EXITS.values(), 12, "dest")
        self.map_button = button(self.assign, "应用映射", self.assign_tag, key="map")
        self.tree = grid(
            parent,
            [("#", 48), ("原规则名", 153), ("原出站", 130), ("本工具出口", 134), ("匹配条件", 253)],
            key="preview",
            height=5,
        )
        self.tree.bind("<<TreeviewSelect>>", self.selected)
        self.load()

    def load(self):
        try:
            self.mapping = {}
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
            self.fixed = dict(editor.BUILTIN)
            if isinstance(self.data, dict):
                self.fixed.update(LC="LC", HOME="HOME")
            require(
                all(isinstance(r.get("outboundTag"), str) and r["outboundTag"] for r in self.rows),
                "原规则中有缺失的出站，请检查原始规则集",
            )
            self.paint()
        except Exception as exc:
            self.rows = []
            sync(self.tree, [])
            self.msg.set("未能导入。" + reason(exc))
            self.detail.set("请改选原有的正常规则集。原件未改动。")
            enable(self.accept, False)
            enable(self.map_button, False)

    def selected(self, *_):
        selection = self.tree.selection()
        self.current_tag = self.rows[int(selection[0])]["outboundTag"] if selection and self.rows else None
        enable(self.map_button, self.current_tag and self.current_tag not in self.fixed)

    def assign_tag(self):
        require(self.target.get() in LABELS, "请明确选择这个出站的逻辑出口。锁定某一协议的规则请取消导入")
        self.mapping[self.current_tag] = LABELS[self.target.get()]
        self.paint()

    def build(self):
        return editor.imported(
            self.app.p,
            self.data,
            self.name,
            self.strategy,
            self.mapping,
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
        for j, r in enumerate(self.rows):
            tag = r["outboundTag"]
            mapped = labels.get(tag)
            if not mapped:
                missing.append(str(j))
            rendered.append(
                (
                    str(j),
                    (
                        j + 1,
                        ("" if r["enabled"] else "停 · ") + r.get("remarks", ""),
                        tag,
                        EXITS.get(mapped, "请选择出口"),
                        rule_targets(r),
                    ),
                    "" if mapped else "warn",
                )
            )
        sync(self.tree, rendered, select=missing[:1] or None, reveal=bool(missing))
        self.selected()
        if not self.fixed.keys() >= set(r["outboundTag"] for r in self.rows):
            self.assign.pack(fill="x", side="bottom", before=self.tree.master, pady=4)
        else:
            self.assign.pack_forget()
        self.detail.set("")
        enable(self.accept, not missing)
        if missing:
            self.msg.set(f"还有 {len(missing)} 条需要明确映射。若必须锁定协议，请取消导入。")
            return
        p = self.build()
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
            f"本工具规则 {diff['before']} → {diff['after']} 条　·　默认{EXITS[p['default']]}　·　{p['domainStrategy']}。仅用于智能节点。"
        )

    def done(self):
        if self.ident is not None:
            require(
                sources.routes(self.app.data(), self.ident) == (self.data, self.strategy),
                "预览后原规则已改变，请重新选择并核对",
            )
        p = self.build()
        self.app.commit(p, "原规则保持只读。已保存本工具的智能节点规则。")
        if self.dialog:
            self.dialog.destroy()
        else:
            self.app.guide()
