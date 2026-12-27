"""Rule table with visible-only operations. Previewing a mode never edits a project."""

import json
import tkinter as tk
from copy import deepcopy
from tkinter import ttk

import editor
import policy
import workbench_ui
from common import Refused, decode, require
from setup_ui import EXITS, LABELS, Importer, rule_targets
from widgets import (
    Dialog,
    button,
    combo,
    confirm,
    enable,
    entry,
    grid,
    line,
    sync,
    text,
)


class RuleBook:
    def __init__(self, app, panel):
        self.app = app
        self.query = tk.StringVar()
        self.group = tk.StringVar(value="全部出口")
        self.mode = tk.StringVar()
        self.msg = tk.StringVar()
        self.selected = tk.StringVar()
        self.detail = tk.StringVar()
        self.alert = tk.StringVar()
        self.destination = tk.StringVar(value="批量改出口")
        self.mid = None
        self.issues = {}
        top = line(panel)
        text(top, "规则集", "Strong", "left")
        self.chosen = tk.StringVar()
        self.sets = combo(
            top, self.chosen, (), 21, "sets", lambda: self.choose(self.set_ids[self.chosen.get()])
        )
        button(top, "新建", lambda: workbench_ui.edit_set(app, "new"), key="new_set")
        button(top, "独立复制", lambda: workbench_ui.edit_set(app, "copy"), key="copy_set")
        button(top, "改名", lambda: workbench_ui.edit_set(app, "rename"), "Link", "rename_set")
        button(top, "查看引用", lambda: workbench_ui.references(app), "Link", "refs")
        button(top, "删除", lambda: workbench_ui.drop_set(app), "Link", "drop_set")
        self.generate = button(top, "保存并更新", app.generate, "Primary", "save", True)
        self.undo_btn = button(top, "撤销", self.undo, key="undo", right=True)
        text(panel, self.msg, "Muted")
        bar = line(panel)
        text(bar, "预览组合", "Text", "left")
        self.modes = combo(bar, self.mode, (), 20, "mode", self.set_mode)
        button(bar, "试匹配", self.match, key="match")
        text(bar, "搜索", "Text", "left")
        entry(bar, self.query, 16, "query", True)
        combo(bar, self.group, ("全部出口", *EXITS.values(), "需留意"), 11, "filter")
        button(bar, "清除筛选", self.clear_filter, key="clear")
        actions = line(panel)
        self.add_btn = button(actions, "新增规则", self.edit, key="add")
        self.edit_btn = button(actions, "编辑", lambda: self.edit(True), key="edit")
        self.import_btn = button(actions, "从 v2rayN 导入", self.import_rules, key="import")
        self.clip_btn = button(actions, "剪贴板导入", lambda: self.import_rules(True), key="paste")
        self.export_btn = button(actions, "导出规则", self.export, key="export")
        button(actions, "默认出口和策略", self.defaults, "Link", "default", True)
        bottom = line(panel, side="bottom")
        text(bottom, self.detail, "Body", wraplength=850)
        text(bottom, self.alert, "Warning", wraplength=850)
        controls = line(panel, side="bottom")
        self.batch_buttons = []
        for title, action in (("启用", "enable"), ("停用", "disable")):
            self.batch_buttons.append(button(controls, title, lambda a=action: self.batch(a), key=action))
        self.exit_box = combo(
            controls, self.destination, EXITS.values(), 12, "dest", lambda: self.batch("exit")
        )
        for title, action in (
            ("置顶", "top"),
            ("上移", "up"),
            ("下移", "down"),
            ("置底", "bottom"),
            ("删除", "delete"),
        ):
            self.batch_buttons.append(
                button(
                    controls,
                    title,
                    lambda a=action: self.batch(a),
                    "Danger" if action == "delete" else None,
                    action,
                )
            )
        self.clear_btn = button(
            controls, "清空可见规则", lambda: self.batch("clear"), "Danger", "clear_rows", True
        )
        foot = line(panel, space=1, side="bottom")
        text(foot, self.selected, "Muted", "left", fill="x")
        self.select_all = button(foot, "全选可见", "", "Link", "all", True)
        self.tree = grid(
            panel,
            [
                ("序号", 55),
                ("状态", 58),
                ("规则名", 122),
                ("目标与条件", 179),
                ("目标出口", 107),
                ("实际对应节点 · 预览", 210),
                ("来源", 114),
            ],
            key="rules",
            many=True,
            height=5,
        )
        self.select_all.configure(command=lambda: self.tree.selection_set(self.tree.get_children()))
        self.tree.bind("<<TreeviewSelect>>", self.selection)
        self.tree.bind("<Double-1>", lambda e: self.edit(True) if len(self.tree.selection()) == 1 else None)
        self.tree.bind("<Delete>", lambda e: self.batch("delete") if self.tree.selection() else None)
        self.tree.bind("<Control-z>", lambda e: self.undo() if self.app.draft.history else None)
        for var in self.query, self.group:
            var.trace_add("write", lambda *_: self.paint())

    def reset_scope(self):
        self.mid = None
        self.last = []
        self.position = {}

    def choose(self, sid, mid=None):
        self.app.draft.select(sid)
        self.reset_scope()
        self.mid = mid
        self.app.refresh()
        self.clear_filter()
        self.app.notice("已切换规则集。编辑、撤销和试匹配只针对当前规则集。v2rayN 活动项不变。")

    def clear_filter(self):
        self.query.set("")
        self.group.set("全部出口")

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
        self.issues = editor.warnings(p)
        self.position = {k: i for i, k in enumerate(p["rule_ids"])}
        source = p.get("last_import", {})
        origin = (
            (source["name"] + " · " + source["utc"][:16].replace("T", " ") + " UTC")
            if source
            else "本地或旧版，未记录导入时间"
        )
        published = d.saved["rule_sets"].get(d.sid) if d.base else None
        revision = f"已生成 v{published['revision']}" if published else "未生成"
        if d.sid in d.pending()[0]:
            revision += " · 有草稿"
        self.msg.set(
            f"{revision}　 ·　 {len(self.options)} 个引用　 ·　 默认{EXITS[p['default']]} · {p['domainStrategy']}　 ·　 {origin[:33]}"
        )
        enable(self.generate, p["modes"] and p["rules"])
        enable(self.import_btn, p.get("location"))
        enable(self.export_btn, p["rules"])
        enable(self.undo_btn, self.app.draft.history)
        self.paint(select)

    def paint(self, select=None):
        p = self.app.p
        word = self.query.get().strip().casefold()
        group = self.group.get()
        rows = []
        mode = p["modes"].get(self.mid)
        for j, (k, r) in enumerate(zip(p["rule_ids"], p["rules"], strict=True), 1):
            tag = r["outboundTag"]
            if group == "需留意" and j not in self.issues:
                continue
            if group in LABELS and tag != LABELS[group]:
                continue
            origin = p["origins"][k]
            src = origin["kind"] + (" · 已编辑" if origin.get("edited") else "")
            actual = editor.label(p, mode, tag)
            if not r["enabled"]:
                actual = "已停用"
            elif r.get("ruleType") == 2:
                actual = "仅 DNS"
            status = ("开" if r["enabled"] else "停") + (" !" if j in self.issues else "")
            vals = (j, status, r.get("remarks") or "未命名", rule_targets(r), EXITS[tag], actual, src)
            if word and word not in " ".join(str(v) for v in vals).casefold():
                continue
            rows.append((k, vals, "muted" if not r["enabled"] else "warn" if j in self.issues else ""))
        sync(self.tree, rows, select)
        self.selection()

    def selection(self, *_):
        p = self.app.p
        ids = self.tree.selection()
        visible = self.tree.get_children()
        enable(self.clear_btn, visible)
        enable(self.select_all, visible)
        enable(self.edit_btn, len(ids) == 1)
        for w in self.batch_buttons + [self.exit_box]:
            enable(w, ids)
        self.selected.set(
            f"已选 {len(ids)} 条 · 可见 {len(visible)} / {len(p['rules'])} 条　 Ctrl / Shift 多选，Ctrl+A 只选可见行。 ! 需留意 {len(self.issues)} 条"
        )
        self.alert.set("")
        if not ids:
            if not p["rules"]:
                self.detail.set("还没有规则。请先导入已有正常规则集，或在本工具新建。没有业务规则不能生成。")
            elif not p["modes"]:
                self.detail.set("请先回首页创建组合。选中一行可查看原规则和映射来源。")
            else:
                self.detail.set("按序号从上到下，首次匹配生效。选中规则可查看来源。筛选时移动只交换可见行。")
            if self.issues:
                n = next(iter(self.issues))
                self.alert.set(f"第 {n} 条　{self.issues[n]}。可在出口筛选中选「需留意」。")
        elif len(ids) > 1:
            self.detail.set(editor.impact(p, ids))
        elif ids[0] in self.position:
            k = ids[0]
            j = self.position[k]
            info = p["origins"][k]
            src = info["kind"]
            if info.get("source"):
                src += f" · {info['source']} 第 {info['number']} 条"
            previous = info.get("original", "")
            mapped = EXITS.get(info.get("mapped"), "")
            detail = f"{src}　{info.get('name', '')}　{previous} → {mapped}　当前 → {EXITS[p['rules'][j]['outboundTag']]}"
            self.detail.set(detail[:128])
            self.alert.set(self.issues.get(j + 1, ""))

    def undo(self):
        self.app.undo()
        self.paint([k for k in getattr(self, "last", []) if k in self.position])

    def batch(self, action):
        visible = self.tree.get_children()
        ids = visible if action == "clear" else self.tree.selection()
        require(ids, "请先选择可见规则")
        draft = deepcopy(self.app.p)
        target = LABELS.get(self.destination.get())
        self.destination.set("批量改出口")
        editor.batch(draft, ids, visible, "delete" if action == "clear" else action, target)
        if draft == self.app.p:
            self.app.notice("所选规则未发生变化。")
            return
        move = action in ("top", "bottom", "up", "down")

        def apply():
            self.last = list(ids)
            self.app.commit(draft, "已保存本地草稿，原规则未修改。可点撤销。", rule_ids=ids)
            if move and self.tree.selection():
                self.tree.see(self.tree.selection()[0])

        effects = editor.impact(self.app.p, ids)
        protected = any(
            r["outboundTag"] in ("block", "direct") or editor.catchall(r)
            for k, r in zip(self.app.p["rule_ids"], self.app.p["rules"])
            if k in ids
        )
        if (
            move
            and not protected
            and not any(r["enabled"] and r["outboundTag"] == "block" for r in draft["rules"])
        ):
            apply()
            return
        verb = {
            "delete": "删除",
            "clear": "清空可见范围",
            "enable": "启用",
            "disable": "停用",
            "exit": "改为" + EXITS.get(target, ""),
            "top": "置顶",
            "bottom": "置底",
            "up": "上移",
            "down": "下移",
        }[action]
        msg = (
            f"对 {len(ids)} 条本工具规则执行「{verb}」。隐藏的 {len(draft['rule_ids']) - len(visible) + (len(ids) if action in ('delete', 'clear') else 0)} 条不参与。\n"
            + effects
        )
        if protected or move or target == "direct":
            msg += "\n可能改变防漏、阻断或直连的优先级。请核对后再保存更新。"
        msg += "\n本次仅修改本地草稿，可撤销。"
        confirm(self.app.root, "确认批量操作", msg, "确认" + verb, apply, protected or move)

    def edit(self, existing=False):
        p = self.app.p
        rid = self.tree.selection()[0] if existing else None
        old = p["rules"][self.position[rid]] if existing else dict(enabled=True, outboundTag="HOME")
        win = Dialog(self.app.root, "编辑本工具规则" if rid else "新增本工具规则", "rule_edit", width=700)

        def row(label, in_panel=None):
            bar = line(in_panel or win.body, space=3)
            text(bar, label, "Text", "left", width=15)
            return bar

        name = tk.StringVar(value=old.get("remarks", ""))
        enabled = tk.BooleanVar(value=old["enabled"])
        dest = tk.StringVar(value=EXITS[old["outboundTag"]])
        entry(row("规则名称"), name, 34, "name", True)
        main = row("目标出口")
        combo(main, dest, EXITS.values(), 18, "exit")
        ttk.Checkbutton(main, text="启用", variable=enabled, name="enabled").pack(side="left")
        text(
            win.body,
            "域名或目标 · 每行一个。完整域名用 full:example.org，包含子域用 domain:example.org。",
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
        )
        domains.insert("1.0", "\n".join(old.get("domain", [])))
        domains.pack(fill="x", pady=4)
        pos = self.position[rid] if rid else editor.insertion(p)
        if not rid:
            place = "放在末尾全匹配之前" if pos < len(p["rules"]) else "追加到当前末尾"
            text(win.body, f"将作为第 {pos + 1} 条，{place}。保留前面的安全规则，可在列表中移动。", "Muted")
        keys = ("ip", "process", "inboundTag", "protocol", "network", "port")
        summary = tk.StringVar()
        basis = deepcopy(old)
        scopes = {0: "路由及 DNS", 1: "仅路由", 2: "仅 DNS"}
        scope = tk.StringVar(value=scopes[old.get("ruleType", 0)])
        advanced = ttk.Frame(win.body)
        vals = {}

        def toggle():
            if advanced.winfo_manager():
                advanced.pack_forget()
            else:
                advanced.pack(fill="x")
            win.fit()

        tools = line(win.body)
        button(tools, "展开 / 收起高级匹配", toggle, "Link", "advanced")
        text(tools, summary, "Muted", "left")
        scope_row = row("适用范围", advanced)
        combo(scope_row, scope, scopes.values(), 16, "scope")
        button(scope_row, "单条规则 JSON", lambda: edit_json(), "Link", "json", True)
        for k, label in zip(keys, ("IP / 网段", "进程", "入站标签", "协议", "网络", "端口")):
            initial = old.get(k, "")
            if isinstance(initial, list):
                initial = " | ".join(initial)
            vals[k] = tk.StringVar(value=initial)
            entry(row(label, advanced), vals[k], 38, k, True)
        text(advanced, "IP、进程、入站和协议可用空格 | 空格分隔多项。保持不动会保留原字段。", "Muted")

        def read_form():
            r = deepcopy(basis)
            for key, v in (
                ("remarks", name.get()),
                ("enabled", enabled.get()),
                ("outboundTag", LABELS[dest.get()]),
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
            summary.set(" · ".join([scope.get(), *active]))

        for v in [scope, *vals.values()]:
            v.trace_add("write", describe)
        describe()

        def edit_json():
            popup = Dialog(win, "高级 · 仅编辑这一条本地规则", "raw_rule", 740)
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
                require(row.get("outboundTag") in EXITS, "该出口不属于本工具，请通过表单选择")
                basis = row
                name.set(row.get("remarks", ""))
                enabled.set(row["enabled"])
                dest.set(EXITS[row["outboundTag"]])
                scope.set(scopes[row.get("ruleType", 0)])
                domains.delete("1.0", "end")
                domains.insert("1.0", "\n".join(row.get("domain", [])))
                for k, v in vals.items():
                    v.set(" | ".join(row.get(k, [])) if k in policy.ARRAYS else row.get(k, ""))
                popup.destroy()

            popup.present("应用到表单", apply)

        def save():
            r = read_form()
            require(
                any(r.get(k) for k in (*policy.ARRAYS, "network", "port")), "请至少填写一种有效的匹配条件"
            )
            draft = deepcopy(p)
            key = editor.edit_rule(draft, r, rid)

            def finish():
                self.app.commit(draft, "规则已保存到本地草稿。点「保存并更新」发布。", rule_ids=[key])
                win.destroy()
                if self.tree.exists(key):
                    self.tree.see(key)
                else:
                    self.app.notice("规则已保存。该条不符合当前筛选，点「清除筛选」查看。")

            if rid and old != r and (old["outboundTag"] in ("block", "direct") or editor.catchall(old)):
                confirm(
                    win,
                    "核对保护规则",
                    "该条原本对应" + EXITS[old["outboundTag"]] + "，更改可能影响阻断或直连。仅修改本工具。",
                    "确认更改",
                    finish,
                    True,
                )
            else:
                finish()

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
        draft = deepcopy(self.app.p)
        win = Dialog(self.app.root, "默认出口和域名策略", "defaults")
        d = tk.StringVar(value=EXITS[draft["default"]])
        s = tk.StringVar(value=draft["domainStrategy"])
        text(
            win.body,
            "规则从上往下匹配，均未命中时才走默认出口。全匹配规则可能遮挡默认出口。",
            "Body",
            wraplength=570,
        )
        bar = line(win.body)
        combo(bar, d, EXITS.values(), 18, "exit")
        combo(bar, s, policy.STRATEGIES, 19, "strategy")
        text(win.body, "本机直连会绕过代理。请先核对阻断、直连和防漏要求。", "Warning")

        def done():
            draft.update(default=LABELS[d.get()], domainStrategy=s.get())
            self.app.commit(draft, "已修改本工具的默认出口和域名策略。")
            win.destroy()

        win.present("确认保存到草稿", done)

    def match(self):
        win = Dialog(self.app.root, "离线试匹配 · 不会连接网站", "match")
        text(
            win.body,
            "仅预览当前组合的域名、网络和目标端口。地理列表、进程和实际 DNS 等条件可能使结果不确定。",
            "Body",
            wraplength=580,
        )
        name = tk.StringVar()
        port = tk.StringVar()
        net = tk.StringVar(value="tcp")
        bar = line(win.body)
        text(bar, "域名", "Text", "left")
        entry(bar, name, 20, "domain", True)
        text(bar, "端口", "Text", "left")
        entry(bar, port, 6, "port")
        combo(bar, net, ("tcp", "udp"), 7, "net")
        result = tk.StringVar()
        text(win.body, result, "Accent", wraplength=580)

        def preview():
            p = self.app.p
            require(port.get().isdigit(), "请填写目标端口")
            n, tag = editor.preview_domain(p, name.get(), int(port.get()), net.get())
            if not tag:
                result.set(f"第 {n} 条可能先命中，缺少运行条件，无法确定最终出口。")
            else:
                label = f"第 {n} 条" if n else "未匹配，使用默认出口"
                result.set(
                    label + " → " + EXITS[tag] + " → " + editor.label(p, p["modes"].get(self.mid), tag)
                )

        win.present("预览结果", preview)
