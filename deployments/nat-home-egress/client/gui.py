"""Tk shell. All changes are drafts until local generation succeeds."""

import json
import subprocess
import sys
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import nodes
import policy
import publish
import sources
import verify_windows as verify
from common import DEFAULT, decode, digest, reason, require

DEST = (*policy.EXITS, "direct", "block")


def line(parent):
    row = ttk.Frame(parent)
    row.pack(fill="x", pady=4)
    return row


def buttons(parent, *actions):
    row = line(parent)
    for caption, fn in actions:
        ttk.Button(row, text=caption, command=fn, width=0, padding=(10, 5)).pack(side="left", padx=(0, 5))
    return row


def note(parent, msg):
    ttk.Label(parent, text=msg, foreground="#40546b", justify="left", wraplength=860).pack(
        anchor="w", pady=5
    )


def table(parent, spec):
    wrap = ttk.Frame(parent)
    wrap.pack(fill="both", expand=True, pady=6)
    t = ttk.Treeview(wrap, show="headings", columns=list(range(len(spec))), selectmode="browse", height=5)
    y = ttk.Scrollbar(wrap, orient="vertical", command=t.yview)
    t.configure(yscrollcommand=y.set)
    for i, (title, size) in enumerate(spec):
        t.heading(i, text=title, anchor="w")
        t.column(i, width=size, minwidth=35)
    y.pack(side="right", fill="y")
    t.pack(fill="both", expand=True)
    return t


def choose(root, title, labels, many=False, details="", confirm="确定"):
    require(labels, "暂无可选项，请先检查来源或完成上一步")
    win = tk.Toplevel(root)
    win.title(title)
    win.transient(root)
    selected = []
    body = ttk.Frame(win, padding=12)
    body.pack(fill="both", expand=True)
    note(body, title + ("　可用 Ctrl 或 Shift 多选" if many else ""))
    pane = ttk.Frame(body)
    pane.pack(fill="both", expand=True)
    items = tk.Listbox(
        pane,
        width=78,
        height=min(17, max(4, len(labels))),
        exportselection=False,
        selectmode="extended" if many else "browse",
    )
    bar = ttk.Scrollbar(pane, command=items.yview)
    xbar = ttk.Scrollbar(pane, orient="horizontal", command=items.xview)
    items.configure(yscrollcommand=bar.set, xscrollcommand=xbar.set)
    xbar.pack(side="bottom", fill="x")
    bar.pack(side="right", fill="y")
    items.pack(fill="both", expand=True)
    for label in labels:
        items.insert("end", label)
    if details:
        note(body, details)

    def accept():
        selected.extend(items.curselection())
        if confirm != "确定":
            selected.append(True)
        if selected:
            win.destroy()

    buttons(body, (confirm, accept), ("取消", win.destroy))
    win.grab_set()
    root.wait_window(win)
    return selected


def ask(title, msg):
    return messagebox.askyesno(title, msg, default="no")


def pick(root, title, data, label):
    values = list(data)
    indexes = choose(root, title, [label(i) for i in values])
    return values[indexes[0]] if indexes else None


def edit_dialog(root, title, fields):
    """A field is (name, label, value, optional choice list / text height)."""
    dlg = tk.Toplevel(root)
    dlg.title(title)
    dlg.transient(root)
    body = ttk.Frame(dlg, padding=16)
    body.pack(fill="both", expand=True)
    getters, answer = {}, {}
    for key, label, value, kind in fields:
        row = line(body)
        ttk.Label(row, text=label, width=18).pack(side="left", anchor="n")
        if isinstance(kind, int):
            field = tk.Text(row, height=kind, width=55, wrap="word", undo=True)
            field.insert("1.0", value)
            getters[key] = lambda f=field: f.get("1.0", "end-1c").strip()
        else:
            var = tk.StringVar(value=value)
            field = (
                ttk.Combobox(row, values=kind, textvariable=var, state="readonly", width=54)
                if kind
                else ttk.Entry(row, textvariable=var, width=54)
            )
            getters[key] = var.get
        field.pack(side="left", fill="x", expand=True)

    def accept():
        answer.update({k: f() for k, f in getters.items()})
        dlg.destroy()

    buttons(body, ("确定", accept), ("取消", dlg.destroy))
    dlg.grab_set()
    root.wait_window(dlg)
    return answer


class App:
    def __init__(self, root, folder=DEFAULT):
        self.root, self.folder = root, folder
        root.title("双出口分流   /   P3D.2     ·     v2rayN 7.25.6")
        root.geometry("1010x710")
        root.minsize(870, 590)
        root.report_callback_exception = lambda t, e, b: self.failed(e)
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.p, self.last, self.report, self.tests = policy.project(), {}, {}, {}
        self.reference = None
        self.dirty = False
        self.status = tk.StringVar(value="首次使用请先定位安装目录。所有编辑仅保存在本机。")
        self.meta, self.summary = tk.StringVar(), tk.StringVar()
        self.query, self.group = tk.StringVar(), tk.StringVar(value="全部")
        ttk.Style().configure("Treeview", rowheight=29)
        ttk.Style().configure("TNotebook.Tab", padding=(14, 7))
        shell = ttk.Frame(root, padding=15)
        shell.pack(fill="both", expand=True)
        top = line(shell)
        ttk.Label(
            top, text="双出口分流", font=("Microsoft YaHei UI", 16, "bold"), foreground="#154769"
        ).pack(side="left")
        ttk.Label(top, textvariable=self.meta).pack(side="left", padx=18)
        ttk.Button(top, text="保存并生成", command=self.generate, padding=7).pack(side="right")
        ttk.Label(shell, textvariable=self.status, foreground="#075d62", wraplength=840).pack(
            side="bottom", fill="x", pady=8
        )
        nb = self.tabs = ttk.Notebook(shell)
        nb.pack(fill="both", expand=True, pady=(8, 0))
        home, lib, rules, health = [ttk.Frame(nb, padding=12) for _ in range(4)]
        for widget, title in zip(
            (home, lib, rules, health), ("组合与发布", "节点库", "编辑分流规则", "诊断与恢复")
        ):
            nb.add(widget, text=title)
        note(home, "首次使用　定位 v2rayN → 节点库分组 → 导入原规则 → 创建组合 → 保存并生成")
        buttons(
            home,
            ("自动发现", self.discover),
            ("选择安装目录", self.locate),
            ("分别定位", lambda: self.locate(True)),
            ("迁移旧设置", self.migrate),
            ("只读诊断", self.diagnose),
        )
        buttons(
            home,
            ("按节点创建预设", self.presets),
            ("新建组合", self.mode),
            ("编辑", lambda: self.mode("edit")),
            ("复制", lambda: self.mode("copy")),
            ("删除", self.remove_mode),
            ("预览检查", lambda: self.generate(True)),
        )
        self.modes = table(
            home,
            [
                ("组合", 138),
                ("LC 节点", 145),
                ("HOME 节点", 145),
                ("本地 / 副本", 140),
                ("加载核对", 100),
                ("上次出口测试", 145),
            ],
        )
        self.modes.bind("<Double-1>", lambda e: self.mode("edit"))
        note(home, "首次选中组合，定位 JSON，在 v2rayN 手动添加 Xray 自定义配置。导入后可授权托管该副本。")
        buttons(
            home,
            ("定位导入文件", self.show_file),
            ("授权托管副本", self.enroll),
            ("应用到托管副本", self.apply),
            ("检查加载状态", self.diagnose_here),
        )
        note(home, "日常先保存并生成，再应用并在 v2rayN 重载。可选测试只比较两站 IPv4，结果不证明全机防漏。")
        buttons(home, ("建立出口对照", self.establish), ("验证当前组合", self.verify))
        note(lib, "从 v2rayN 多选原有节点，分别加入 LC 或 HOME。别名可改，原节点和订阅均不修改。")
        buttons(
            lib,
            ("导入 LC", lambda: self.import_nodes("LC")),
            ("导入 HOME", lambda: self.import_nodes("HOME")),
            ("粘贴链接 / JSON", self.paste_node),
            ("刷新所选", self.refresh_node),
        )
        self.library = table(
            lib, [("本地别名", 280), ("逻辑出口", 115), ("类型", 145), ("来源", 130), ("使用组合数", 110)]
        )
        buttons(
            lib,
            ("修改别名", self.rename),
            ("从节点库替换", self.replace),
            ("粘贴替换", lambda: self.paste_node(True)),
            ("删除所选", self.delete_node),
            ("去编辑规则", lambda: nb.select(2)),
        )
        note(
            lib,
            "刷新按原始 ID 读取。入口或认证变化时，先通过独立可信渠道核实，再确认。仅 HY2-hop 类型启用跳跃。",
        )
        note(rules, "按序号从上至下，首个匹配生效。direct 为本机直连，block 为阻断。筛选不改变优先级。")
        buttons(
            rules,
            ("导入已有规则集", self.import_set),
            ("剪贴板导入", self.paste_rules),
            ("导出全部规则", self.export),
            ("默认出口与策略", self.defaults),
            ("可选 · 置顶出口检测域名", self.targets),
        )
        filters = line(rules)
        ttk.Label(filters, text="搜索  ").pack(side="left")
        ttk.Entry(filters, textvariable=self.query, width=22).pack(side="left")
        ttk.Combobox(
            filters, values=("全部", *DEST), textvariable=self.group, state="readonly", width=10
        ).pack(side="left", padx=8)
        ttk.Label(filters, textvariable=self.summary).pack(side="left")
        self.rules = table(
            rules, [("序号", 55), ("状态", 55), ("名称", 156), ("出口", 80), ("匹配条件", 420)]
        )
        self.rules.bind("<Double-1>", lambda e: self.edit(True))
        buttons(
            rules,
            ("新增", self.edit),
            ("编辑", lambda: self.edit(True)),
            ("启停", lambda: self.change("toggle")),
            ("置顶", lambda: self.change("top")),
            ("上移", lambda: self.change("up")),
            ("下移", lambda: self.change("down")),
            ("删除", lambda: self.change("delete")),
            ("去创建组合", lambda: nb.select(0)),
        )
        for v in (self.query, self.group):
            v.trace_add("write", lambda *_: self.draw_rules())
        note(health, "诊断只读本机状态，不请求出口。加载核对比对所选副本、运行文件、主监听进程和启动时间。")
        buttons(
            health,
            ("运行只读诊断", self.diagnose),
            ("复制脱敏结果", self.copy_report),
            ("回退本地生成版", self.rollback),
            ("恢复所选托管副本", lambda: self.apply(True)),
        )
        self.log = tk.Text(health, wrap="word", height=10, padx=14, pady=12, relief="flat", state="disabled")
        self.log.pack(fill="both", expand=True)
        note(
            health,
            "回退本地版本不会改动已导入的节点。恢复托管副本前，回到首页选中对应组合，恢复后在 v2rayN 重载。",
        )
        if (folder / "current.json").exists():
            try:
                self.load()
            except Exception as e:
                self.status.set(reason(e))
        self.draw()
        root.protocol("WM_DELETE_WINDOW", self.close)

    def load(self):
        _, self.p, self.last = publish.current(self.folder)
        self.dirty = False
        self.reference = None
        self.tests, self.report = {}, {}
        self.status.set("本地版本已保存。选中组合后定位导入文件，或应用到已授权的托管副本。")

    def close(self):
        if not self.dirty or ask("关闭", "放弃尚未保存的编辑并退出？"):
            self.root.destroy()

    def failed(self, exc):
        self.status.set(reason(exc))
        self.report["lastError"] = reason(exc)
        messagebox.showwarning("本次操作未完成", reason(exc), parent=self.root)

    def later(self, title, fn, done):
        win = tk.Toplevel(self.root)
        win.title(title)
        win.transient(self.root)
        win.protocol("WM_DELETE_WINDOW", lambda: None)
        ttk.Label(win, text=title + "，请稍候…", padding=24).pack()
        win.grab_set()
        job = self.pool.submit(fn)

        def finish():
            if not job.done():
                self.root.after(100, finish)
                return
            win.destroy()
            done(job.result())

        self.root.after(100, finish)

    def loc(self):
        require("location" in self.p, "请先在首页定位 v2rayN")
        return self.p["location"]

    def data(self):
        return Path(self.loc()["data"])

    def draw(self, change=False, focus=None):
        if change:
            self.dirty = True
            self.tests, self.report, self.reference = {}, {}, None
            self.status.set("有未保存编辑。可先预览检查，再保存并生成。")
        p = self.p
        self.meta.set(
            ("已定位" if p.get("location") else "待定位")
            + f"   ·   节点 {len(p['nodes'])}   ·   规则 {len(p['rules'])}   ·   默认 {p['default']}   ·   "
            + ("草稿" if self.dirty else self.last.get("utc", "未生成"))
        )
        for tree in (self.modes, self.library):
            tree.delete(*tree.get_children())
        for nid, n in p["nodes"].items():
            self.library.insert(
                "",
                "end",
                iid=nid,
                values=(
                    n["alias"],
                    n["exit"],
                    n["kind"],
                    "v2rayN" if n["source"] else "本地导入",
                    sum(nid in m["selected"].values() for m in p["modes"].values()),
                ),
            )
        for j, (mid, m) in enumerate(p["modes"].items()):
            status = self.report.get("modes", [])
            match = status[j] if j < len(status) else {}
            copied = (
                ("草稿" if self.dirty else "已生成")
                if not match
                else (("已导入" if match["copies"] else "未匹配") + " / " + match["managed"])
            )
            loaded = ("已匹配" if match["loaded"] else "未匹配") if match else "未检查"
            pair = [p["nodes"][m["selected"][g]]["alias"] for g in policy.EXITS]
            self.modes.insert(
                "", "end", iid=mid, values=(m["name"], *pair, copied, loaded, self.tests.get(mid, "待验证"))
            )
            if focus == mid:
                self.modes.selection_set(mid)
        self.draw_rules()

    def draw_rules(self):
        self.summary.set(policy.summary(self.p) + "   ·   " + self.p["domainStrategy"])
        self.rules.delete(*self.rules.get_children())
        for j, r in enumerate(self.p["rules"]):
            if (
                self.group.get() not in ("全部", r["outboundTag"])
                or self.query.get().casefold() not in str(r).casefold()
            ):
                continue
            parts = [
                "%s=%s" % (k, ",".join(v) if isinstance(v, list) else v)
                for k, v in r.items()
                if k not in ("id", "remarks", "outboundTag", "type", "enabled") and v
            ]
            self.rules.insert(
                "",
                "end",
                iid=str(j),
                values=(
                    j + 1,
                    "开" if r["enabled"] else "停",
                    r.get("remarks", ""),
                    r["outboundTag"],
                    " · ".join(parts),
                ),
            )

    @staticmethod
    def selected(tree):
        require(tree.selection(), "请先选中一行")
        return tree.selection()[0]

    def discover(self):
        def found(paths):
            folder = pick(self.root, "确认 v2rayN 安装位置", paths, str)
            if folder:
                self.p["location"] = sources.location(folder)
                self.draw(True)

        self.later("查找正在运行的 v2rayN 与常见目录", sources.discover, found)

    def locate(self, advanced=False):
        path = filedialog.askdirectory(title="选择含 v2rayN.exe 的目录")
        if not path:
            return
        data = core = None
        if advanced:
            data = filedialog.askdirectory(title="选择含 guiConfigs 的数据目录")
            core = filedialog.askopenfilename(title="选择实际 xray.exe", filetypes=[("Xray", "xray.exe")])
            if not data or not core:
                return
        self.p["location"] = sources.location(path, data, core)
        self.draw(True)

    def migrate(self):
        old = sources.legacy(self.folder)
        require(old and not self.p["nodes"], "需要原 2.0 设置和空节点库。已有节点时可直接导入原规则集")
        if not ask("迁移到新草稿", "按原 ID 读取可用节点与分组。旧目录和 v2rayN 均不会修改。继续？"):
            return
        self.p["location"] = self.p.get("location") or sources.location(old["root"])
        items = {i["IndexId"]: i for i in sources.profiles(self.data())}
        pairs = [
            (i, "HOME" if k.startswith("home-") else "LC")
            for k, i in old["ids"].items()
            if k in {"lc-hy", "lc-vl", "lc-hop", "home-hy", "home-vl", "home-hop"} and i in items
        ]
        require(pairs, "未找到原 ID。请从节点库重新选择")
        if self.add_rows(pairs):
            self.presets()
            if old.get("rule_id") and ask(
                "迁移规则", "预览旧规则集？如果只有旧技术规则，请取消并导入原白名单。"
            ):
                self.read_set(old["rule_id"])

    def import_nodes(self, tag, nid=None):
        items = sources.profiles(self.data())
        indexes = choose(
            self.root,
            "选取归入 " + tag + " 的节点",
            [
                f"{i['Remarks']}　{'VLESS' if i['ConfigType'] == 5 else 'HY2'}　·　{j + 1}"
                for j, i in enumerate(items)
            ],
            not nid,
        )
        if indexes:
            self.add_rows([(items[i]["IndexId"], tag) for i in indexes], nid)

    def add_rows(self, pairs, nid=None):
        raw = sources.profiles(self.data(), [i for i, g in pairs])
        app = sources.app_settings(self.data())
        draft, lines = deepcopy(self.p), []
        for key, g in pairs:
            row = raw[key]
            alias = self.p["nodes"][nid]["alias"] if nid else row["Remarks"]
            if not alias or any(
                k != nid and x["alias"].casefold() == alias.casefold() for k, x in draft["nodes"].items()
            ):
                alias = simpledialog.askstring("本地别名", "原备注为空或重复，请输入不同的别名")
                if not alias:
                    return
            entry = nodes.candidate(nodes.from_profile(row, app), g, alias, key)
            diff = nodes.changes(self.p["nodes"].get(nid), entry)
            nodes.put(draft, entry, nid, True)
            lines.append(f"{alias} → {g}   {entry['kind']}　" + ("、".join(diff) or "配置未变"))
        if ask(
            "确认所选来源与出口", "\n".join(lines) + "\n\n请独立核实认证、证书和出口归属。确认加入本机草稿？"
        ):
            self.p = draft
            self.draw(True)
            return True

    def refresh_node(self):
        nid = self.selected(self.library)
        n = self.p["nodes"][nid]
        require(n["source"], "本地粘贴的节点请用粘贴替换")
        self.add_rows([(n["source"], n["exit"])], nid)

    def replace(self):
        nid = self.selected(self.library)
        self.import_nodes(self.p["nodes"][nid]["exit"], nid)

    def paste_node(self, replace=False):
        nid = self.selected(self.library) if replace else None
        old = self.p["nodes"].get(nid, {})
        item = edit_dialog(
            self.root,
            "从本机剪贴板读取一条链接或单个出站",
            [
                ("alias", "本地别名", old.get("alias", ""), None),
                ("group", "逻辑出口", old.get("exit", "LC"), DEST[:2]),
            ],
        )
        if not item:
            return
        out = nodes.from_text(self.root.clipboard_get(), sources.app_settings(self.data()))
        entry = nodes.candidate(out, item["group"], item["alias"])
        diff = nodes.changes(old, entry)
        if ask(
            "本地核实",
            entry["kind"]
            + " → "
            + entry["exit"]
            + "\n"
            + "、".join(diff)
            + "\n已独立核实身份与归属，确认导入？",
        ):
            nodes.put(self.p, entry, nid, True)
            self.draw(True)

    def rename(self):
        nid = self.selected(self.library)
        item = self.p["nodes"][nid]
        alias = simpledialog.askstring("本地别名", "不会改动 v2rayN", initialvalue=item["alias"])
        if alias and alias.strip():
            nodes.put(self.p, dict(item, alias=alias.strip()), nid)
            self.draw(True)

    def delete_node(self):
        nid = self.selected(self.library)
        if ask("删除本地引用", "仅移出本工具的节点库，继续？"):
            policy.drop_node(self.p, nid)
            self.draw(True)

    def presets(self):
        added = policy.presets(self.p)
        if added:
            self.draw(True, added[0])
        else:
            self.status.set("没有能唯一配对的新模板。可用「新建组合」分别选择两个出口。")

    def mode(self, action="new"):
        mid = self.selected(self.modes) if action != "new" else None
        old = self.p["modes"].get(mid, {})
        fields = [("name", "组合名", old.get("name", "") + (" 副本" if action == "copy" else ""), None)]
        groups = {}
        for tag in policy.EXITS:
            opts = {
                n["alias"] + "   ·   " + n["kind"]: i for i, n in self.p["nodes"].items() if n["exit"] == tag
            }
            require(opts, "请先在节点库导入 " + tag + " 节点")
            groups[tag] = opts
            previous = old.get("selected", {}).get(tag)
            value = next(
                (k for k, v in opts.items() if v == previous), next(iter(opts)) if len(opts) == 1 else ""
            )
            fields.append((tag, tag + " 线路", value, list(opts)))
        data = edit_dialog(self.root, "独立选择两个出口的协议", fields)
        if data:
            selected = {g: groups[g].get(data[g]) for g in groups}
            self.draw(
                True, policy.put_mode(self.p, data["name"], selected, mid if action == "edit" else None)
            )

    def remove_mode(self):
        mid = self.selected(self.modes)
        if ask("删除组合", "仅移除本地组合，已导入的副本不会删除。继续？"):
            del self.p["modes"][mid]
            self.draw(True)

    def import_set(self):
        item = pick(
            self.root,
            "选择已有规则集（原件只读）",
            sources.routes(self.data()),
            lambda i: i["Remarks"] + ("　· 当前" if i["IsActive"] else ""),
        )
        if item:
            self.read_set(item["Id"])

    def read_set(self, ident):
        rows, strategy = sources.routes(self.data(), ident)
        self.preview(rows, strategy)

    def paste_rules(self):
        data = decode(self.root.clipboard_get())
        self.preview(data, self.p["domainStrategy"])

    def preview(self, data, strategy):
        logical = isinstance(data, dict)
        old = sources.legacy(self.folder)
        rows, removed = policy.import_plan(data, old.get("names", {}))
        known = {"proxy", "direct", "block"} | (set(policy.EXITS) if logical else set())
        mapping = {}
        for tag in dict.fromkeys(r.get("outboundTag") for r in rows):
            require(isinstance(tag, str) and tag, "缺少出站标签")
            if tag not in known:
                dest = pick(
                    self.root, "将「" + tag + "」改为哪一逻辑出口？如需锁定协议请取消，当前不支持", DEST, str
                )
                if not dest:
                    return
                mapping[tag] = dest
        mapped = policy.import_rules(rows, mapping, logical)
        draft = deepcopy(self.p)
        replace = True
        if self.p["rules"]:
            replace = messagebox.askyesnocancel(
                "选择导入方式",
                "是　预览替换全部规则与默认策略\n否　追加到末尾，保留现有默认策略\n取消　不导入",
            )
            if replace is None:
                return
        if replace:
            draft.update(
                rules=mapped,
                default=data["default"] if logical else "LC",
                domainStrategy=data["domainStrategy"] if logical else strategy,
            )
        else:
            draft["rules"].extend(mapped)
        diff = policy.rule_changes(self.p, draft)
        msg = (
            f"原 {diff['before']} 条 → {diff['after']} 条，同位置相同 {diff['same_positions']} 条。"
            f"默认 {draft['default']}，策略 {draft['domainStrategy']}。proxy 映射到 LC。\n"
            + policy.summary(draft)
            + "\n将剔除的旧辅助项　"
            + ("、".join(removed) or "无")
            + "\n失去的保护类别　"
            + ("、".join(diff["removed_protection"]) or "无")
            + "\n仅修改本地草稿。请核对全部规则与顺序，确认没有遗漏原安全策略。"
        )
        lines = [str(j + 1) + "  " + json.dumps(r, ensure_ascii=False) for j, r in enumerate(draft["rules"])]
        if choose(
            self.root, "导入预览　" + ("替换" if replace else "追加"), lines, details=msg, confirm="确认导入"
        ):
            self.p = draft
            self.query.set("")
            self.group.set("全部")
            self.draw(True)
            self.tabs.select(2)

    def export(self):
        require(self.p["rules"], "尚无规则")
        self.copy(json.dumps(policy.export_rules(self.p), ensure_ascii=False, indent=2))
        self.status.set("已复制全部规则与默认策略，不含节点。规则可能包含私人域名，请勿公开。")

    def defaults(self):
        answer = edit_dialog(
            self.root,
            "编辑本地默认策略",
            [
                ("default", "未匹配时", self.p["default"], DEST),
                ("domainStrategy", "域名策略", self.p["domainStrategy"], policy.STRATEGIES),
            ],
        )
        if answer and ask("确认", "未命中规则时将走 " + answer["default"] + "，确认？"):
            self.p.update(answer)
            self.draw(True)

    def edit(self, existing=False):
        rows = self.p["rules"]
        idx = int(self.selected(self.rules)) if existing else 0
        old = rows[idx] if existing else dict(enabled=True, outboundTag="HOME")
        fields = [
            ("remarks", "名称", old.get("remarks", ""), None),
            ("outboundTag", "逻辑出口", old["outboundTag"], DEST),
            ("enabled", "状态", "开" if old["enabled"] else "停", ("开", "停")),
            ("ruleType", "范围", str(old.get("ruleType", 0)), ("0", "1", "2")),
        ]
        for k, label, height in zip(
            policy.ARRAYS, ("域名，每行一个", "IP / 网段", "进程", "入站标签", "协议"), (3, 2, 2, 1, 1)
        ):
            fields.append((k, label, "\n".join(old.get(k, [])), height))
        fields.extend(
            [
                (k, label, old.get(k, ""), None)
                for k, label in (("network", "网络 tcp / udp"), ("port", "目标端口"))
            ]
        )
        data = edit_dialog(self.root, "规则 · 0 路由和 DNS　1 仅路由　2 仅 DNS　新增置顶", fields)
        if not data:
            return
        new = dict(old, **data)
        new.update(enabled=data["enabled"] == "开", ruleType=int(data["ruleType"]))
        for k in policy.ARRAYS:
            new[k] = [v.strip() for v in data[k].splitlines() if v.strip()]
        require(
            any(new[k] for k in (*policy.ARRAYS, "network", "port")),
            "请至少输入一个匹配条件，如 full:example.org",
        )
        if existing:
            rows[idx] = new
        else:
            rows.insert(0, new)
        self.draw(True)

    def change(self, action):
        rows = self.p["rules"]
        i = int(self.selected(self.rules))
        j = i
        if action == "toggle":
            rows[i]["enabled"] = not rows[i]["enabled"]
        elif action == "delete":
            if not ask("删除规则", "从本地草稿删除该条规则？"):
                return
            rows.pop(i)
        else:
            j = max(0, i - 1) if action == "up" else min(len(rows) - 1, i + 1) if action == "down" else 0
            rows.insert(j, rows.pop(i))
        self.draw(True)
        if self.rules.exists(str(j)):
            self.rules.selection_set(str(j))
            self.rules.see(str(j))

    def targets(self):
        msg = "\n".join(d + " → " + g for g, d in policy.TARGETS.items())
        if ask(
            "可选的两站出口测试",
            msg
            + "\n仅置顶这两个完整域名，优先于其他规则，便于检测。不会发请求，生成组合也无需此步骤。继续？",
        ):
            rows = self.p["rules"]
            extra = [
                dict(enabled=True, ruleType=1, remarks="出口检测 " + g, outboundTag=g, domain=["full:" + d])
                for g, d in policy.TARGETS.items()
            ]
            self.p["rules"] = extra + [r for r in rows if r not in extra]
            self.draw(True)

    def generate(self, preview=False):
        self.loc()

        def ready(diff):
            self.status.set("检查通过。尚未写入正式版本。")
            changed = [self.p["modes"][i]["name"] for i in diff["changed"]]
            info = diff["rules"]
            msg = (
                policy.summary(self.p)
                + f"\n默认 {self.p['default']}，策略 {self.p['domainStrategy']}"
                + "\n配置变更　"
                + ("、".join(changed) or "无")
                + "\n移除的组合数　"
                + str(len(diff["removed"]))
                + "\n失去的保护类别　"
                + ("、".join(info["removed_protection"]) or "无")
                + "\n请核对原直连和阻断规则。语法检查通过，尚未验证出口。"
            )
            if preview:
                messagebox.showinfo("预览检查", msg)
            elif ask("生成本地版本", msg + "\n保存本地版本？此步不会应用到 v2rayN。"):
                self.later("保存本地版本", lambda: publish.save(self.p, self.folder), self.saved)

        self.later("检查规则、节点、基线与核心语法", lambda: publish.save(self.p, self.folder, True), ready)

    def saved(self, result):
        self.load()
        self.draw()

    def saved_id(self):
        require(not self.dirty, "先保存并生成，避免误用旧版")
        mid = self.selected(self.modes)
        require(publish.current(self.folder)[2]["project"] == digest(self.p), "版本已变化，请重开工具")
        return mid

    def show_file(self):
        mid = self.saved_id()
        require(
            not publish.copies(self.folder, mid),
            "已有相同配置的副本。请检查加载状态或直接授权托管，避免重复导入",
        )
        require(mid not in publish.managed(self.folder), "已有托管记录，请核对并应用到原副本")
        path = publish.current(self.folder)[0] / "import" / (mid + ".json")
        self.copy(str(path))
        subprocess.Popen(["explorer.exe", "/select,", str(path)])
        self.status.set("已复制文件路径。添加自定义配置，核心选 Xray，不设前置端口。文件含凭证，请勿外传。")

    def enroll(self):
        mid = self.saved_id()
        items = publish.copies(self.folder, mid)
        require(items, "未找到内容一致的 Xray 自定义副本。请确认已导入并保存")
        require(
            len({i["Remarks"] for i in items}) == len(items),
            "多个相同副本重名，无法区分。请先在 v2rayN 核实",
        )
        item = pick(self.root, "仅选择要授权的自定义副本", items, lambda i: i["Remarks"])
        if item and ask("授权托管", "允许本工具在你每次确认后更新该副本？原普通节点保持不变。"):
            publish.enroll(self.folder, mid, item["IndexId"], True)
            self.diagnose_here()

    def apply(self, restore=False):
        mid = self.saved_id()
        name = self.p["modes"][mid]["name"]
        verb = "恢复上次备份" if restore else "应用当前版本"
        if ask(verb, name + " 将只更新已授权的单个自定义副本并备份，随后需在 v2rayN 手动重载。继续？"):

            def done(changed):
                self.report, self.tests = {}, {}
                self.draw(False, mid)
                self.status.set(
                    "副本已更新。请在 v2rayN 重载后检查加载状态。"
                    if changed
                    else "副本已一致，无需重复应用。"
                )

            self.later(verb, lambda: publish.apply(self.folder, mid, True, restore), done)

    def rollback(self):
        if ask("回退本地版本", "放弃当前草稿并恢复前一份已检查的本地版本？不会更新已导入的自定义副本。"):
            self.later("检查并切换本地版本", lambda: publish.rollback(self.folder), self.saved)

    def diagnose_here(self):
        self.diagnose(False)

    def diagnose(self, show=True):
        loc = self.p.get("location")
        focus = self.modes.selection()

        def done(report):
            if self.dirty:
                report["modes"] = []
                report["draft"] = "未发布的草稿不参与加载检查"
            if self.report.get("lastError"):
                report["lastError"] = self.report["lastError"]
            self.report = report
            self.draw(False, focus[0] if focus else None)
            self.log.configure(state="normal")
            self.log.delete("1.0", "end")
            self.log.insert("end", self.redacted())
            self.log.configure(state="disabled")
            self.status.set("只读检查完成。详情见「诊断与恢复」。加载匹配不代表出口已验证。")
            if show:
                self.tabs.select(3)

        self.later("读取已发布状态", lambda: verify.diagnose(self.folder, loc), done)

    def redacted(self):
        data = deepcopy(self.report)
        for i, row in zip(self.p["modes"], data.get("modes", [])):
            row["egress"] = self.tests.get(i, "未验证")
        return json.dumps(data, ensure_ascii=False, indent=2)

    def copy(self, value):
        self.root.clipboard_clear()
        self.root.clipboard_append(value)

    def copy_report(self):
        require(self.report, "请先执行只读诊断")
        self.copy(self.redacted())
        self.status.set("已复制脱敏诊断。不含原始 IP、识别码、路径、名称和配置。")

    def establish(self):
        mid = self.saved_id()
        if ask(
            "建立 30 分钟出口对照",
            "通过所选组合的两个节点分别访问公网 IP 回显站，临时运行独立 Xray。请先独立核实原节点归属。继续？",
        ):
            self.reference = None

            def done(result):
                self.reference = result
                self.status.set(
                    "已获得两个不同的出口对照，有效 30 分钟，仅本次会话。请在 v2rayN 切换组合后验证。"
                )

            self.later("建立对照", lambda: verify.establish(self.folder, mid), done)

    def verify(self):
        mid = self.saved_id()
        if ask("主动检测", "经 v2rayN 主 mixed 端口访问两站并与对照比较。检测期间请勿切换节点。继续？"):
            self.tests[mid] = "待验证"
            self.draw(False, mid)

            def done(result):
                self.tests[mid] = "两站一致" if set(result.values()) == {"与对照一致"} else "不一致"
                self.draw(False, mid)
                self.status.set(
                    "　".join(k + " " + v for k, v in result.items()) + "。仅代表本次两站 IPv4 结果。"
                )

            self.later("检查加载并比较出口", lambda: verify.compare(self.folder, mid, self.reference), done)


if __name__ == "__main__":
    import tempfile

    root = tk.Tk()
    if "--smoke" in sys.argv:
        with tempfile.TemporaryDirectory() as d:
            app = App(root, Path(d))
            for tab in range(4):
                app.tabs.select(tab)
                root.update()
            root.destroy()
    else:
        App(root)
        root.mainloop()
