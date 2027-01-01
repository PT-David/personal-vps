"""Workbench Windows shell. Read-only setup, private drafts and explicit publication."""

import gc
import json
import os
import sys
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, ttk

import archive_ui
import books
import egress
import egress_ui
import editor
import grants
import history
import hy2_core
import inbound_ui
import node_jobs
import nodes
import policy
import publish
import removal
import sources
import source_ui
import toolbar
from toolbar import Value, divider, tool
import variant_ui
import variants
import verification_ui
import verify_windows as verify
import workbench_ui
from common import DEFAULT, digest, file_json, reason, require
from rules_ui import RuleBook, _details as show_fields
from setup_ui import EXITS, KINDS, Importer, NodePicker
from widgets import (
    Dialog,
    button,
    clear,
    combo,
    confirm,
    enable,
    entry,
    grid,
    line,
    sync,
    text,
    theme,
)

STATES = {
    "new": "未找到副本",
    "found": "已识别未绑定",
    "unverified": "无法确认",
    "bound": "已写入",
    "outdated": "已绑定待写入",
    "deferred": "保留旧版",
    "drift": "异常锁定",
}


def guidance(record, code):
    status = record.get("status")
    if status == "unverified":
        return "无法确认现有副本是否最新。保留旧版，用不同别名导入新版。核准绑定并检查加载，验证后再手动移除旧版。"
    if status == "found" and code in ("reload", "process", "wrong_copy"):
        return "此副本尚未绑定。先核对 v2rayN 选中项，等待重载或重启服务后再检查。"
    if status == "found":
        if record.get("ambiguous"):
            return "存在同内容候选，尚未绑定。请按组合和文件尾号逐一核实，无法区分时取消。"
        return (
            "已识别到内容相同的配置，尚未绑定。你还没有授权工作台更新这份副本。需要跟随更新时，请确认绑定。"
        )
    if status == "new":
        return (
            "未找到可确认的独立副本。复制路径，在 v2rayN 添加自定义配置，选择 Xray，前置 Socks 留空或填 0。"
        )
    if status == "drift":
        return "绑定已锁定。文件缺失、被改动或身份不明确。核对 v2rayN 里的记录后，可单独解除绑定。"
    if status == "deferred":
        return variants.hold_notice(record["deferred"])
    if status == "outdated":
        return "已绑定，仍待写入。点「保存并更新」，在预览中主动勾选这份副本。"
    if status != "bound":
        return "先保存并生成，再导入这个组合。"
    return {
        "source": "运行文件匹配，但所用源节点有变化。请核实后再刷新并更新副本。",
        "config": "请查看只读诊断的检查详情，核对生成版和程序设置。",
        "unknown": "请等待 v2rayN 保存活动记录，再检查当前节点。",
        "ready": "已核对活动记录、运行文件和监听进程。需要核对实际出口时，请在设置中选择「可选出口验证」。",
        "reload": "已写入，当前运行文件还不匹配。请在 v2rayN 重启服务，再检查加载。",
        "ordinary": "当前是普通节点。要使用此组合，请在 v2rayN 将它设为活动。",
        "other": "当前活动的是另一个组合。要使用此组合，请在 v2rayN 切换。",
        "wrong_copy": "活动副本与绑定不符。请在 v2rayN 核对后切换。",
        "process": "无法确认监听进程。请等服务启动后重新检查加载。",
    }.get(code, "已写入副本。请点「检查 v2rayN 当前节点」核对实际活动项。")


STEPS = ["定位程序", "选择节点", "导入规则", "创建组合", "导入智能节点"]


def _controls(folder):
    """Read together with the scan in a worker when a slow operation has already started."""
    return publish.managed(folder), publish.state(folder)["previous"], (folder / "pending.json").exists()


class App:
    def __init__(self, root, folder=DEFAULT, auto=True):
        # Finalize any closed Tk session on its owning thread before another worker starts.
        gc.collect()
        self.root, self.folder = root, Path(folder)
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.busy = False
        self.node_task = None
        self.auto = auto
        self.scanned = {}
        self.clear_loading()
        self.report = {}
        self.tests = {}
        self.recheck = set()
        self.validation_history = []
        verification_ui.clear(self)
        self.stage = 0
        self.tracked = None
        self.error = ""
        self.available_paths = []
        self.loc_error = ""
        self.last_step = None
        self.draft = editor.Draft(self.folder)
        self.finding = auto and not self.p.get("location")
        root.title("智能节点工作台　修订 8.7 试用")
        root.geometry(
            f"{min(1120, root.winfo_screenwidth() - 36)}x{min(752, root.winfo_screenheight() - 80)}"
        )
        root.minsize(910, 590)
        theme(root)
        toolbar.install(root)
        root.report_callback_exception = lambda t, e, b: self.failed(e)
        shell = ttk.Frame(root, style="Bg.TFrame", padding=(16, 10, 16, 8))
        shell.pack(fill="both", expand=True)
        header = line(shell, style="Bg", space=(0, 8))
        text(header, "智能节点工作台", "Title", "left")
        text(header, "修订 8.7 试用", "Hint", "left")
        self.status = tk.StringVar()
        tool(header, "常见问题", self.open_faq, "Quiet", "faq", True, glyph="help")
        self.meta = [tk.StringVar(header) for _ in range(4)]
        for i, field in reversed(list(enumerate(self.meta))):
            text(header, field, "Hint" if i == 3 else "Status", "right").pack_configure(padx=(7, 14))
        footer = line(shell, style="Bg", side="bottom", space=(6, 0))
        self.entry_link = inbound_ui.footer(footer, self)
        self.status_label = text(footer, self.status, "Status", "left", fill="x", wraplength=865)
        self.status_label.bind("<Configure>", lambda e: self.status_label.configure(
            wraplength=max(240, min(e.width - 6, 865))))
        self.tabs = ttk.Notebook(shell, name="pages", style="Nav.TNotebook")
        self.tabs.pack(fill="both", expand=True)
        self.home, self.lib, self.rules_page, self.advanced = [
            ttk.Frame(self.tabs, padding=(17, 10, 17, 10)) for _ in range(4)
        ]
        for page, title, symbol in zip(
            (self.home, self.lib, self.rules_page, self.advanced),
            ("首页", "节点库", "分流规则", "设置与诊断"),
            ("home", "layers", "route", "sliders"),
        ):
            self.tabs.add(page, text=title, compound="left", image=toolbar.icon(root, symbol))
        self.library_page()
        self.book = RuleBook(self, self.rules_page)
        self.settings_page()
        self.tabs.bind("<<NotebookTabChanged>>", self.tab_changed)
        self.refresh()
        self.guide()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<F1>", lambda e: self.help_page())
        if self.draft.warning or (self.folder / "pending.json").exists():
            self.tabs.select(3)
            self.notice(self.draft.warning or "上次更新中断。请先恢复，再继续使用原节点。")
        elif not self.p.get("location") and auto:
            root.after(60, self.discover)
        elif self.draft.base:
            self.rescan()
        if auto:
            root.after(3200, self.watch)

    @property
    def p(self):
        return self.draft.p

    def data(self):
        require(self.p.get("location"), "请先在首页定位 v2rayN")
        return Path(self.p["location"]["data"])

    def close(self):
        if getattr(self, "_closed", False):
            return
        if self.node_task:
            self.node_task.closed = True
            return
        if self.busy:
            self.notice("正在检查或保存，请等当前步骤完成。")
            return
        self._closed = True
        for timer in self.root.tk.splitlist(self.root.tk.call("after", "info")):
            self.root.after_cancel(timer)
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.root.destroy()

    def copy(self, s):
        self.root.clipboard_clear()
        self.root.clipboard_append(s)

    def notice(self, message):
        self.status.set(message)

    def _grab_path(self):
        # ttk owns native dropdowns. Their Tcl paths may have no Python object.
        return str(self.root.tk.call("grab", "current", self.root._w))

    def failed(self, exc, step="当前操作"):
        self.error = step + "未完成。" + reason(exc)
        try:
            self.notice(self.error)
            path = self._grab_path()
            parent = self.root.nametowidget(path) if path else self.root
        except (KeyError, tk.TclError):
            # Keep the status message. Never steal the grab or fail recursively
            # while a Tcl-only menu is open or Tk is shutting down.
            return
        if self.root.winfo_exists():
            if "error" in parent.children:
                return
            title = "请检查这一步"
            if isinstance(exc, hy2_core.Blocked):
                title = "HY2 核心待确认" if exc.result.core == hy2_core.UNKNOWN else "当前核心暂不支持"
            win = Dialog(parent, title, "error")
            if isinstance(exc, hy2_core.Blocked):
                self.hy2_checked = [exc.result]
                text(win.body, exc.title, "Warning", wraplength=580)
                text(win.body, exc.result.action, "Body", wraplength=580)
                if exc.receipt:
                    text(win.body, exc.receipt, "Muted", wraplength=580)
                detail = line(win.body, space=(10, 0))
                text(detail, "详情", "Strong")
                for group in (("ConfigVersion", "CoreType", "CoreTypeItem"), ("GrpcMode", "XhttpMode")):
                    text(detail, exc.result.details(group), "Muted", wraplength=580)
            else:
                text(win.body, self.error, "Warning", wraplength=585)
            if step == "复核并清理本地存档":
                self.archive.refresh()
                text(
                    win.body,
                    "请保留待清理区和清理记录。按 F1 查看「清理中断」的处理步骤。",
                    "Body",
                    wraplength=580,
                )
            elif not isinstance(exc, hy2_core.Blocked):
                text(
                    win.body,
                    "已保存的草稿仍在。可以返回修改，或在设置中运行只读诊断。",
                    "Body",
                    wraplength=580,
                )
            if "源节点" in self.error or "节点已变化" in self.error:

                def inspect_sources():
                    win.destroy()
                    source_ui.review(self, parent)

                button(win.actions, "查看哪些节点变了", inspect_sources, "Action", "sources")
            win.actions.children["cancel"].pack_forget()
            win.present("返回", win.destroy)

    def later(self, title, fn, done, parent=None):
        require(not self.busy, "正在执行上一步，请稍候")
        self.busy = True
        self.notice(title + "…")
        overlay = Dialog(parent or self.root, title, "busy", width=475)
        overlay.actions.pack_forget()
        bar = ttk.Progressbar(overlay.body, mode="indeterminate")
        bar.pack(fill="x", pady=14)
        bar.start(20)
        overlay.fit()
        overlay.deiconify()
        overlay.grab_set()
        overlay.protocol("WM_DELETE_WINDOW", lambda: None)
        overlay.unbind("<Escape>")
        job = self.pool.submit(fn)

        def finish():
            nonlocal finish
            if finish is None:
                return
            if not job.done():
                self.root.after(12, finish)
                return
            finish = None
            self.busy = False
            bar.stop()
            overlay.destroy()
            try:
                done(job.result())
            except Exception as exc:
                self.failed(exc, title)

        self.root.after(12, finish)

    def entry_summary(self):
        data = self.report.get("inboundCheck") if self.diagnostic_details else None
        if data and self.tabs.index("current") in (0, 3):
            self.entry_link.configure(text=data["summary"] + "　查看入口 ›")
            self.entry_link.pack(side="right", before=self.status_label, padx=(12, 0))
        else:
            self.entry_link.pack_forget()

    def tab_changed(self, *_):
        self.entry_summary()
        if self.tabs.index("current") == 0:
            if self.stage != self.needed() and self.last_step != self.stage:
                self.guide()
        else:
            self.last_step = None
        if self.tabs.index("current") == 3:
            self.settings_state()
            self.archive.refresh()

    def refresh(self, node_ids=None, rule_ids=None, *, controls=None, paint=True):
        p = self.p
        loc = "已定位 v2rayN" if p.get("location") else "待定位"
        saved = "草稿已保存" if self.draft.dirty else ("本地已生成" if self.draft.base else "首次设置")
        counts = f"{len(p['nodes'])} 个原节点", f"{len(self.draft.project['rule_sets'])} 套规则"
        for field, value in zip(self.meta, (loc, *counts, saved)):
            field.set(value)
        # Edits replace the model. Do not repopulate unchanged off-screen tables.
        d = self.draft
        stamp = d.base, d.token, d.sid, d.warning, self.book.mid
        previous = getattr(self, "_rendered", None)
        changed = not previous or previous[0] is not d.project or previous[1] != stamp
        visible = self.tabs.index("current")
        if changed or node_ids is not None or visible == 1:
            self.draw_nodes(node_ids)
        if changed or self.book.search_rows is None or rule_ids is not None or visible == 2:
            self.book.refresh(rule_ids)
        self._rendered = d.project, (d.base, d.token, d.sid, d.warning, self.book.mid)
        self.settings_state(controls)
        if not paint:
            return
        if self.stage == 5 and self.needed() == 5:
            self.paint_home()
        elif self.stage and self.tabs.index("current") != 0:
            self.stage = 0

    def commit(self, project, message, node_ids=None, rule_ids=None):
        self.draft.change(project)
        self.edited(message, node_ids, rule_ids)

    def edited(self, message, node_ids=None, rule_ids=None):
        self.recheck.update(self.tests)
        verification_ui.clear(self, "草稿已更改。发布后请为当前版本重新建立对照。")
        self.report = {}
        self.tracked = None
        self.refresh(node_ids, rule_ids)
        self.notice(message)

    def undo(self):
        self.draft.undo()
        self.edited("已撤销上一步本地编辑。v2rayN 原有规则和节点未改动。")

    def needed(self):
        p = self.p
        if not p.get("location"):
            return 1
        if not p["nodes"] and not p["modes"]:
            return 2
        if not p["rules"] and not p["modes"]:
            return 3
        if not p["modes"]:
            return 4
        return 5

    def guide(self, step=None):
        self.tabs.select(0)
        self.stage = step or self.needed()
        self.last_step = self.stage
        clear(self.home)
        if self.stage == 5:
            self.dashboard()
            return
        bar = line(self.home)
        for n, label in enumerate(STEPS, 1):
            if n > 1:
                text(bar, "›", "Muted", "left")
            text(
                bar,
                ("✓ " if n < self.stage else str(n) + "  ") + label,
                "Accent" if n == self.stage else "Muted",
                "left",
            )
        if self.stage > 1:
            button(bar, "上一步", lambda: self.guide(self.stage - 1), "Link", "back", True)
        if 1 < self.stage < self.needed():
            button(bar, "保留并继续", lambda: self.guide(self.stage + 1), "Link", "forward", True)
        elif self.stage == 3:
            button(bar, "自己新建规则", lambda: self.tabs.select(2), "Link", "create", True)
        ttk.Separator(self.home).pack(fill="x", pady=5)
        if self.stage == 1:
            self.location_page()
        elif self.stage == 2:
            text(self.home, "按实际出口分配原节点", "Heading")
            text(self.home, "已定位　" + self.p["location"]["root"], "Accent", wraplength=850)
            self.picker = NodePicker(self, self.home)
        elif self.stage == 3:
            text(self.home, "选择已有规则集，确认每条规则指向哪个出口", "Heading")
            self.importer = Importer(self, self.home)
        else:
            self.preset_page(self.home)

    def location_page(self):
        if self.finding:
            text(self.home, "正在查找运行中的 v2rayN…", "Heading")
            text(self.home, "只读取本机安装位置，找到后将自动展示可用节点。", "Body")
            return
        if self.p.get("location") and len(self.available_paths) < 2:
            text(self.home, "已定位 v2rayN", "Heading")
            text(self.home, self.p["location"]["root"], "Accent", wraplength=810)
            button(line(self.home), "继续选择节点", lambda: self.guide(2), "Primary", "next")
        elif self.available_paths:
            text(self.home, "找到多个 v2rayN，请选择正在使用的安装目录", "Heading")
            self.paths = grid(self.home, [("安装位置", 700)], key="paths")
            sync(self.paths, [(str(i), (str(path),), "") for i, path in enumerate(self.available_paths)])
            btn = button(
                line(self.home),
                "使用选中位置",
                lambda: self.locate(path=self.available_paths[int(self.paths.selection()[0])]),
                "Primary",
                "next",
            )
            enable(btn, False)
            self.paths.bind("<<TreeviewSelect>>", lambda e: enable(btn, self.paths.selection()))
        else:
            text(self.home, "选择 v2rayN 安装位置", "Heading")
            text(
                self.home,
                self.loc_error or "暂未发现运行中的 v2rayN。请选择含 v2rayN.exe 的文件夹。",
                "Body",
                wraplength=820,
            )
            bar = line(self.home)
            button(bar, "选择安装目录", self.locate, "Primary", "locate")
            button(bar, "重新查找", self.discover, key="discover")
        text(
            self.home,
            "适用 v2rayN 7.25.6 和 Xray 26.10.10。独立数据目录、其他核心位置和旧设置迁移在「设置与诊断」。",
            "Muted",
            wraplength=825,
        )

    def discover(self):
        self.finding = True
        self.loc_error = ""
        self.guide(1)

        def find():
            return sources.discover(running_only=True) or sources.discover()

        def found(paths):
            self.finding = False
            self.available_paths = paths
            self.notice("仅在本机查找，没有改动原节点和规则。")
            if len(paths) == 1:
                try:
                    self.locate(path=paths[0])
                    return
                except Exception as exc:
                    self.available_paths = []
                    self.loc_error = reason(exc)
            self.guide(1)

        self.later("定位 v2rayN", find, found)

    def locate(self, advanced=False, path=None):
        path = path or filedialog.askdirectory(title="选择含 v2rayN.exe 的目录")
        if not path:
            return
        data = core = None
        if advanced:
            data = filedialog.askdirectory(title="选择含 guiConfigs 的数据目录")
            if not data:
                return
            core = filedialog.askopenfilename(title="选择实际的 xray.exe", filetypes=[("Xray", "xray.exe")])
            if not core:
                return
        loc = sources.location(path, data, core)
        sources.profiles(Path(loc["data"]))
        if self.p.get("location") and self.p["location"]["data"] != loc["data"]:
            require(
                not self.p["nodes"] and not publish.managed(self.folder),
                "已有节点引用或绑定。为避免混用两个节点库，请先核实原目录、解除绑定并移除原引用",
            )
        draft = deepcopy(self.p)
        draft["location"] = loc
        self.available_paths = []
        self.commit(draft, "已定位 v2rayN。下一步请确认节点的出口分组。")
        self.guide()

    def suggestions(self):
        d = self.draft
        name = d.project["rule_sets"][d.sid]["name"] if len(d.labels()) > 1 else None
        return editor.templates(self.p, d.sid, name)

    def preset_page(self, parent, dialog=None):
        self.suggested = self.suggestions()
        n = len(self.suggested)
        if self.p["modes"]:
            text(parent, "按现有原节点补充标准组合", "Heading")
        else:
            text(parent, "已导入，尚未创建组合", "Heading")
        if not n:
            text(
                parent,
                "没有可唯一配对的标准组合。请按出口选择基础线路，也可以混用协议。",
                "Body",
                wraplength=825,
            )
            button(line(parent), "自定义组合", lambda: self.mode("new"), "Primary", "custom")
            return
        text(
            parent,
            "规则集「"
            + self.draft.labels()[self.draft.sid]
            + "」。点行选择要创建的组合，只创建打勾的项目。",
            "Body",
            wraplength=870,
        )
        exits = egress.labels(self.p)
        classic = all(set(m["selected"]) == egress.BUILTIN.keys() for m in self.suggested)
        columns = [("创建", 60), ("智能节点", 187)]
        if classic:
            columns.extend((exits[tag], 279) for tag in egress.BUILTIN)
        else:
            columns.extend([("出口数", 82), ("出口与基础线路", 468)])
        choices = grid(parent, columns, key="templates", height=4)

        def lines(mode):
            if classic:
                return tuple(editor.label(self.p, mode, t) for t in egress.BUILTIN)
            return len(mode["selected"]), "　".join(
                exits[t] + " · " + editor.label(self.p, mode, t) for t in mode["selected"]
            )

        selected = set(range(n)) if len(self.draft.labels()) == 1 else set()

        def draw():
            sync(
                choices,
                [
                    (
                        str(j),
                        (
                            "✓" if j in selected else "□",
                            m["name"],
                            *lines(m),
                        ),
                        "good" if j in selected else "",
                    )
                    for j, m in enumerate(self.suggested)
                ],
            )
            action.configure(text=f"创建{len(selected)}个智能节点")
            enable(action, selected)

        def toggle(key):
            if key:
                selected.symmetric_difference_update([int(key)])
                draw()

        choices.bind("<ButtonRelease-1>", lambda e: toggle(choices.identify_row(e.y)))
        choices.bind("<space>", lambda e: toggle(choices.focus()))
        text(
            parent,
            "共用一套规则，切换组合时网站去向不变。自定义组合可为每个出口单独选择协议。",
            "Muted",
            wraplength=860,
        )

        def create():
            draft = deepcopy(self.p)
            for i in sorted(selected):
                m = self.suggested[i]
                policy.put_mode(draft, m["name"], m["selected"], rule_set=self.draft.sid)
            self.commit(draft, "组合已保存到草稿。")
            if dialog:
                dialog.destroy()
            self.guide()
            if not self.draft.base:
                self.generate()

        caption = f"创建{n}个智能节点"
        if dialog:
            dialog.present(caption, create)
            action = dialog.accept
        else:
            bottom = line(parent)
            action = button(bottom, caption, create, "Primary", "next")
            button(bottom, "自定义组合", lambda: self.mode("new"), "Link", "custom")
            text(parent, "先在本机生成，不会改动 v2rayN。生成后可以只导入一个，其余按需导入。", "Muted")

        draw()

    def open_rules(self):
        mid = self.mode_id()
        if mid:
            self.book.choose(self.p["modes"][mid]["rule_set"], mid)
        self.tabs.select(2)

    def dashboard(self):
        self.head = tk.StringVar()
        self.message = tk.StringVar()
        self.progress = tk.StringVar()
        self.instructions = tk.StringVar()
        self.current_node = tk.StringVar()
        self.current_mode = tk.StringVar()
        self.checked_at = tk.StringVar()
        self.route_names = {tag: tk.StringVar() for tag in egress.BUILTIN}
        top = line(self.home, space=(0, 7))
        text(top, self.head, "Heading", "left").pack_configure(padx=(0, 18))
        self.primary = tool(top, "保存并更新", self.primary_action, "Primary", "primary", True, glyph="save")
        tool(top, "新建组合", lambda: self.mode("new"), "Subtle", "new", glyph="add")
        self.more = tool(top, "补充标准组合", self.more_presets, key="more")

        self.source_link = tool(
            top, "查看哪些节点变了", lambda: source_ui.review(self), "Action", "sources", True
        )
        self.source_link.pack_forget()

        # Keep the activity strip independent from the selected row. User labels
        # may be much wider than the viewport, but cannot consume table height.
        active = line(self.home, style="Strip", space=(0, 5), pad=(12, 4, 5, 4))
        self.check = tool(
            active, "检查 v2rayN 当前节点", self.diagnose_here, "Check", "check", True, glyph="check"
        )
        text(active, self.checked_at, "Stamp", "right").pack_configure(padx=(10, 15))
        text(active, "v2rayN 当前选中", "Stamp", "left")
        self.active_field = Value(active, "Strip")
        self.mode_field = ttk.Frame(active, style="Strip.TFrame")
        text(self.mode_field, "对应组合", "Stamp", "left")
        self.actual = Value(self.mode_field, "Strip")
        self.actual.pack(fill="x", expand=True, side="left")
        self.active_field.pack(side="left", fill="x", expand=True)

        # First reserve compact, single-line fields for the selected mode.
        bottom = line(self.home, side="bottom", space=(5, 0))
        bar = line(bottom, space=(0, 4))
        self.chosen_field = Value(bar, "Pick")
        self.chosen_field.pack(side="left", expand=True, fill="x", padx=(0, 12))
        self.info_btn = tool(bar, "组合详情", self.mode_details, key="mode_info", glyph="info")
        divider(bar)
        self.rule_btn = tool(bar, "编辑分流规则", self.open_rules, key="rules", glyph="route")
        self.edit_mode = tool(bar, "编辑组合", lambda: self.mode("edit"), key="edit", glyph="edit")
        self.duplicate = tool(bar, "复制", lambda: self.mode("copy"), key="duplicate", glyph="copy")
        divider(bar)
        self.delete_mode = tool(bar, "删除组合", self.remove_mode, key="delete", glyph="trash")

        routes = line(bottom, space=(1, 3))
        self.route_fields = {}
        self.route_titles = {}
        for col, tag in enumerate(egress.BUILTIN):
            routes.columnconfigure(col, weight=1, uniform="route")
            group = ttk.Frame(routes)
            group.grid(row=0, column=col, sticky="ew", padx=(0, 12))
            self.route_titles[tag] = text(group, "", "Muted", "left")
            self.route_fields[tag] = Value(group, "Text")
            self.route_fields[tag].pack(side="left", expand=True, fill="x")
        self.scope_field = Value(bottom, "Summary")
        self.scope_field.pack(fill="x", pady=(1, 7))
        ttk.Separator(bottom).pack(fill="x")
        self.quick = line(bottom, space=(5, 0))
        self.instruction = Value(self.quick, "Pick")
        self.instruction.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.quick_path = tool(self.quick, "复制导入路径", self.show_file, key="copy_path", glyph="file")
        self.quick_bind = tool(self.quick, "绑定已导入节点", self.enroll, key="bind", glyph="links")
        self.quick_release = tool(
            self.quick, "解除绑定", lambda: self.unbind(self.mode_id()), key="unbind_home"
        )
        divider(self.quick)
        self.quick_refresh = tool(self.quick, "重新识别", self.rescan, "Link", "refresh")
        self.modes = grid(
            self.home,
            [
                ("智能组合", 142),
                ("规则集", 102),
                ("线路协议", 103),
                ("草稿", 65),
                ("已生成", 64),
                ("副本写入", 100),
                ("上次加载核对", 146),
                ("联网验证", 86),
            ],
            key="modes",
            height=5,
        )
        toolbar.panel(self.modes, (0, 1))

        def edge(index):
            children = self.modes.get_children()
            if children:
                row = children[index]
                self.modes.selection_set(row)
                self.modes.focus(row)
                self.modes.see(row)
            return "break"

        self.modes.bind("<Home>", lambda _: edge(0))
        self.modes.bind("<End>", lambda _: edge(-1))
        self.modes.bind("<Return>", lambda _: self.mode_details() if self.mode_id() else None)
        self.modes.bind("<<TreeviewSelect>>", lambda e: self.selection_home())
        self.modes.bind("<Double-1>", lambda e: self.mode("edit") if self.modes.selection() else None)
        self.paint_home()

    def mode_id(self):
        if self.stage == 5 and self.modes.winfo_exists() and self.modes.selection():
            return self.modes.selection()[0]
        return None

    def paint_home(self, choose=None):
        if self.stage != 5:
            return
        p = self.p
        if self.report.get("sourceChanges"):
            self.source_link.pack(side="right", padx=6)
        else:
            self.source_link.pack_forget()
        old = self.mode_id()
        rows = []
        for mid, m in editor.display_modes(p):
            state = self.scanned.get(mid, {}).get("status")
            status = STATES.get(state, "识别中" if mid in self.draft.saved["modes"] else "未导入")
            code = self.codes.get(mid)
            caution = self.switch_status.get("label") if code in ("ready", "transition", "config") else ""
            loaded = caution or verification_ui.REASONS.get(code, "未核对")
            prior = self.draft.saved["modes"].get(mid) if self.draft.base else None
            rev = "v" + str(self.draft.saved["rule_sets"][prior["rule_set"]]["revision"]) if prior else "—"
            if prior and prior["rule_set"] != m["rule_set"]:
                rev = "原 " + rev
            if mid in self.draft.info.get("deferred", {}):
                rev = "旧 v" + str(self.draft.info["artifacts"][mid]["revision"])
                loaded = "TUN 待核对"
                if state != "drift":
                    status = "保留旧版"
            rows.append(
                (
                    mid,
                    (
                        m["name"],
                        self.draft.labels()[m["rule_set"]],
                        egress_ui.protocols(p, m),
                        "有变更" if self.draft.mode_dirty(mid) else "—",
                        rev,
                        status,
                        loaded,
                        verification_ui.verdict(self, mid),
                    ),
                    "warn" if caution or state in ("deferred", "drift") else "good" if code == "ready" else "",
                )
            )
        selected = choose or old or (rows[0][0] if rows else None)
        sync(self.modes, rows, [selected] if selected else [], reveal=bool(choose))
        self.selection_home()

    def selection_home(self):
        if self.stage != 5:
            return
        mid = self.mode_id()
        p = self.p
        d = self.draft
        record = self.scanned.get(mid, {})
        status = record.get("status")
        self.action = "save"
        self.primary.configure(text="保存并更新" if d.base else "保存并生成")
        for control, available in (
            (self.info_btn, mid),
            (self.edit_mode, mid),
            (self.duplicate, mid),
            (self.delete_mode, mid),
            (self.more, self.suggestions()),
            (self.check, d.base),
            (self.quick_refresh, d.base),
            (self.quick_release, mid in self.managed),
            (self.quick_bind, self.bindable()),
            (self.quick_path, d.generated(mid) and status in ("new", "unverified")),
        ):
            enable(control, available)
        self.head.set("智能组合")
        self.current_node.set(self.active_label)
        self.current_mode.set(self.active_mode)
        self.active_field.show(self.active_label)
        self.actual.show(self.active_mode)
        if self.active_mode:
            self.mode_field.pack(side="right", fill="x", expand=True, padx=(10, 0), before=self.active_field)
        else:
            self.mode_field.pack_forget()
        self.checked_at.set(self.last_check)
        caution_style = "Caution.Panel.Treeview" if self.switch_status.get("label") and self.codes.get(mid) in (
            "ready", "transition", "config", "process"
        ) else "Panel.Treeview"
        if self.modes.cget("style") != caution_style:
            self.modes.configure(style=caution_style)
        self.entry_summary()
        self.message.set(self.activity_summary())
        if not mid:
            self.progress.set("请先选择一个组合。")
            for route in self.route_names.values():
                route.set("未选组合")
            self.instructions.set("选择组合后可查看引用的规则和绑定状态。")
            self.instruction.show("请选择组合")
            self.chosen_field.show("")
            self.scope_field.show("")
            for key, item in self.route_fields.items():
                self.route_titles[key].configure(text="")
                item.show("—")
            return
        mode = p["modes"][mid]
        sid = mode["rule_set"]
        labels = d.labels()
        self.chosen_field.show(mode["name"])

        def short(name):
            return name if len(name) <= 17 else name[:15] + "…"

        scope = "保存范围　" + short(labels[sid])
        if sid != d.sid:
            scope += "　　 规则页正在编辑　" + short(labels[d.sid])
        overdue = sum(v["status"] == "outdated" for v in self.scanned.values())
        if overdue:
            scope += f"　　 {overdue} 份副本待补写"
        self.progress.set(scope)
        self.scope_field.show(scope)
        view = books.view(d.project, sid)
        tags = egress_ui.routes(d.project, mode)
        exits = egress.labels(p)
        missing = egress.missing(view, mode)
        lines = [(exits[tag], editor.label(p, mode, tag)) for tag in tags]
        if len(tags) > 2:
            # Keep the same height as the dual-exit dashboard. Show all names in
            # details even when the compact summary runs out of horizontal room.
            lines = [
                (f"{len(tags)} 个出口", "、".join(exits[t] for t in tags)),
                ("缺少线路", "、".join(exits[t] for t in missing))
                if missing
                else ("默认出口", egress.labels(p, True)[view["default"]]),
            ]
        for key, (caption, value) in zip(self.route_names, lines + [("", ""), ("", "")]):
            self.route_titles[key].configure(text=caption if len(caption) <= 12 else caption[:11] + "…")
            self.route_names[key].set(value)
            self.route_fields[key].show(value)
        code = self.codes.get(mid)
        message = guidance(record, code)
        if missing:
            message = egress.problem(view, mode) + "。请编辑组合并补齐线路。"
        elif not egress.legacy_pair(view, mode) and code == "ready":
            message = "已核对本机加载。出口观测　" + verification_ui.verdict(self, mid) + "。"
        elif code in ("ordinary", "other", "wrong_copy"):
            message = f"当前为{self.active_label}，所选为「{mode['name']}」。" + message
        if not missing and code in ("reload", "process", "config", "unknown", "ambiguous", "wrong_copy"):
            message = verification_ui.REASONS[code] + "。" + message
        if not missing and status and d.mode_dirty(mid):
            message = "本组合有草稿，以下说明针对已生成版。" + message
        if mode.get("tun_of") and status == "bound":
            message = ("仅在可恢复的隔离 Windows 试用。只关 TUN 开关可能仍有原生入口，返回时先选普通版重启服务。"
                       + ("" if code in ("other", "ordinary", None) else message))
        caution = self.switch_status.get("label")
        if caution and not missing:
            message = caution + "。" + self.switch_status["detail"]
        self.instructions.set(message)
        if status == "bound" and code == "ready":
            brief = "正在使用，配置一致"
        elif status == "bound" and code in verification_ui.REASONS:
            brief = verification_ui.REASONS[code]
        else:
            brief = {
                "found": "副本已识别，尚未绑定",
                "new": "复制路径，导入 v2rayN",
                "unverified": "请保留旧版，核对副本",
                "outdated": "副本待写入，请保存并更新",
                "deferred": "暂缓同步，请到组合详情重新核对",
                "bound": "已绑定，待检查当前节点",
                "drift": "绑定异常，请核对副本",
            }.get(status, "请先保存并生成")
        if code == "ready" and self.report.get("sourceChanges"):
            brief = "正在使用，其他节点有变化"
        if mode.get("tun_of") and status == "bound" and code in ("other","ordinary",None,"ready"):
            brief = ("已匹配文件，接管未验证" if code == "ready" else "实验版已绑定，仅限隔离试用")
        if caution:
            brief = caution + " · 组合详情 → 切换检查"
        if missing:
            brief = "编辑组合，补齐" + "、".join(exits[t] for t in missing) + "线路"
        self.instruction.configure(
            style="Warning.TLabel"
            if missing or caution or status in ("unverified", "outdated", "drift", "deferred")
            else "Pick.TLabel"
        )
        self.instruction.show(("草稿未发布　" if d.mode_dirty(mid) else "") + brief)

    def mode_details(self):
        mid = self.mode_id()
        require(mid, "请先选择一个组合")
        d = self.draft
        m = self.p["modes"][mid]
        view = books.view(d.project, m["rule_set"])
        labels = egress.labels(self.p, True)
        lines = [
            "所选组合",
            ("名称", m["name"]),
            *variant_ui.details(self, mid),
            ("引用规则集", d.labels()[m["rule_set"]]),
            ("规则页在编辑", d.labels()[d.sid]),
            ("默认出口", labels[view["default"]]),
            "出口与基础线路",
            *egress_ui.line_details(d.project, m),
            "上次本机核对",
            ("v2rayN 选中", self.current_node.get()),
            ("对应组合", self.current_mode.get() or "—"),
            ("最后核对", self.checked_at.get()),
            ("所选组合", self.switch_status.get("label") or verification_ui.REASONS.get(self.codes.get(mid), "未核对")),
            ("操作建议", self.instructions.get()),
            ("", "本机核对不验证公网出口。"),
        ]
        win = show_fields(self.root, "组合详情", "mode_details", lines)
        variant_ui.attach(win, self, mid)
        if mid in d.saved["modes"] and not m.get("tun_of"):
            import exchange_ui

            exchange_ui.attach(win, self, mid)

    def primary_action(self):
        self.generate(self.mode_id())

    def more_presets(self):
        win = Dialog(self.root, "补充标准组合", "presets", 900, 480)
        self.preset_page(win.body, win)

    def mode(self, action):
        mid = self.mode_id() if action != "new" else None
        require(action == "new" or mid, "请在首页选择要编辑的组合")
        parent = self.p["modes"][mid].get("tun_of") if mid else None
        if parent:
            name = self.p["modes"][parent]["name"]
            copy = action == "copy"
            return confirm(
                self.root, "共用规则集和线路",
                f"「{name}」是对应的普通版。" + (
                    "复制会创建普通组合，之后可为新组合单独增加 TUN 版。"
                    if copy else "请从普通版编辑。规则集和线路选择对两版一起生效，绑定副本可分别更新。"
                ),
                "复制普通版" if copy else "编辑普通版",
                lambda: egress_ui.ModeEditor(self, action, parent),
            )
        return egress_ui.ModeEditor(self, action, mid)

    def remove_mode(self):
        mid = self.mode_id()
        require(mid, "请先在首页选择要移除的组合。")
        self.later("核对组合、绑定和存档", lambda: removal.preview(self.draft, mid), self.review_removal)

    def review_removal(self, plan):
        win = Dialog(self.root, "从当前项目移除组合", "remove_mode", 806, 580)
        win.plan = plan
        drop = tk.BooleanVar(win, value=False)
        text(
            win.body,
            plan["blocked"] or "只保存本次移除。其他草稿继续保留。历史和外部副本需分开处理。",
            "Warning" if plan["blocked"] else "Strong",
            wraplength=720,
        )
        check = ttk.Checkbutton(win.body, name="drop_exclusive", text="同时移除独立规则集", variable=drop)
        check.pack(side="bottom", anchor="w", pady=4)
        enable(check, plan["can_remove"] and plan["exclusive"])
        self.read_list(win, plan["details"])
        if plan["bound"]:

            def release():
                win.destroy()
                self.unbind(plan["mid"])

            button(win.actions, "核对并解除这一项绑定", release, "Link", "release_one")

        def done(result):
            self.book.reset_scope()
            label = "组合和独立规则集" if result["removed_set"] else "组合"
            self.reload("已移除" + label + "。外部副本和历史存档已保留。")
            self.archive.refresh()

        def accept():
            also = drop.get()
            win.destroy()
            self.later("只移除清单中的项目内容", lambda: removal.apply(self.draft, plan, also, True), done)

        win.present("确认从项目移除", accept)
        enable(win.accept, plan["can_remove"])

    @staticmethod
    def read_list(win, body):
        from tkinter.scrolledtext import ScrolledText

        win.contents = ScrolledText(
            win.body, wrap="char", font="TkDefaultFont", relief="flat", width=68, height=10
        )
        win.contents.pack(fill="both", expand=True, pady=8)
        win.contents.configure(padx=8, pady=5, spacing3=4)
        win.contents.tag_configure(
            "heading", foreground="#006b60", font=ttk.Style(win).lookup("Strong.TLabel", "font")
        )
        for index, paragraph in enumerate(body.split("\n\n")):
            if index:
                win.contents.insert("end", "\n\n")
            key, delimiter, value = paragraph.partition("　")
            if delimiter and len(key) < 15:
                win.contents.insert("end", key + delimiter, "heading")
                win.contents.insert("end", value)
            else:
                win.contents.insert("end", paragraph)
        win.contents.configure(state="disabled")

    def manage_exits(self):
        return egress_ui.ExitManager(self)

    def library_page(self):
        top = line(self.lib)
        text(top, "节点库", "Heading", "left")

        self.add_nodes = tool(top, "添加节点", self.node_picker, "Primary", "add", True, glyph="add")
        tool(top, "查看哪些节点变了", lambda: source_ui.review(self), "Link", "sources", True)
        tool(top, "管理出口", self.manage_exits, "Action", "manage_exits", True, glyph="layers")
        self.node_note = tk.StringVar()
        self.library_info = tk.StringVar()
        self.node_find = tk.StringVar()
        bar = line(self.lib)
        text(bar, "查找", "Text", "left")
        entry(bar, self.node_find, 24, "query")
        self.select_nodes = tool(
            bar, "全选可见", lambda: self.library.selection_set(self.library.get_children()), "Link", "all"
        )
        self.node_undo = tool(bar, "撤销", self.undo, key="undo", right=True, glyph="undo")
        tool(bar, "回到首页", self.guide, "Link", "home", True)
        text(self.lib, self.node_note, "Muted")
        foot = line(self.lib, side="bottom")
        self.node_buttons = [
            tool(foot, "替换节点", lambda: self.node_picker(True), key="replace", glyph="compare"),
            tool(foot, "修改别名", self.rename, key="rename", glyph="edit"),
            tool(foot, "刷新所选", self.refresh_nodes, key="refresh"),
            tool(foot, "移出节点库", self.drop_nodes, "Danger", "delete", True, glyph="trash"),
        ]
        text(line(self.lib, side="bottom"), self.library_info, "Body", wraplength=820)
        self.library = grid(
            self.lib,
            [("本地别名", 205), ("出口分组", 120), ("协议", 125), ("来源", 139), ("使用它的智能节点", 234)],
            key="nodes",
            many=True,
        )
        toolbar.panel(self.library)
        self.library.bind("<<TreeviewSelect>>", lambda e: self.node_selected())
        self.library.bind("<Delete>", lambda e: self.drop_nodes() if self.library.selection() else None)
        self.node_find.trace_add("write", lambda *_: self.draw_nodes())

    def draw_nodes(self, ids=None):
        p = self.p
        word = self.node_find.get().strip().casefold()
        rows = []
        labels = egress.labels(p)
        for nid, n in p["nodes"].items():
            refs = editor.references(p, [nid])
            vals = (
                n["alias"],
                labels[n["exit"]],
                KINDS[n["kind"]],
                "v2rayN（可刷新）" if n["source"] else "剪贴板快照",
                "、".join(refs) or "尚未创建组合",
            )
            if word in " ".join(vals).casefold():
                rows.append((nid, vals, ""))
        rows.sort(key=lambda r: (r[1][1], r[1][2], r[1][0]))
        sync(self.library, rows, ids)
        enable(self.add_nodes, p.get("location"))
        enable(self.node_undo, self.draft.history)
        enable(self.select_nodes, rows)
        self.node_selected()

    def node_selected(self):
        ids = self.library.selection()
        p = self.p
        self.node_note.set(
            f"已选 {len(ids)} 条。共 {len(p['nodes'])} 条，当前显示 {len(self.library.get_children())} 条。"
            "用 Ctrl 或 Shift 多选，Ctrl+A 只选可见行。"
        )
        source = all(p["nodes"][i]["source"] for i in ids)
        for w, ok in zip(self.node_buttons, (len(ids) == 1, len(ids) == 1, ids and source, ids)):
            enable(w, ok)
        refs = editor.references(p, ids)
        if not p.get("location"):
            msg = "请先在首页定位 v2rayN。"
        elif not ids:
            msg = "选中一条可替换或改名。支持多选刷新和移除，使用中的节点必须先改选组合。"
        else:
            msg = "使用中的组合　" + ("、".join(refs) or "无")
            if not source:
                msg += "。剪贴板快照没有原节点关联，请用替换节点更新。"
        self.library_info.set(msg)

    def node_picker(self, replace=False):
        if self.busy:
            if self.node_task and not self.node_task.current() and not replace:
                self.node_task.reopen = self.node_picker
            return
        nid = self.library.selection()[0] if replace else None
        data = self.data()
        request = node_jobs.Request(self, self.library, lambda: not nid or self.library.selection() == (nid,))
        profiles = request.run(lambda: sources.profiles(data))
        if profiles is None:
            return
        win = Dialog(self.root, "替换节点" if replace else "添加节点", "pick", 925, 596)
        try:
            self.extra_picker = NodePicker(self, win.body, win, nid, profiles=profiles)
        except Exception:
            win.destroy()
            raise

    def refresh_nodes(self, pairs=None, parent=None, *, selection=None):
        if self.busy:
            return
        p = deepcopy(self.p)
        data = self.data()
        selection = selection or self.library.selection
        selected = selection()
        request = node_jobs.Request(self, parent or self.library, lambda: selection() == selected)
        pairs = list(pairs or [(k, p["nodes"][k]["source"]) for k in selected])
        require(pairs and all(key for _, key in pairs), "只能刷新仍关联 v2rayN 的原节点")
        draft = deepcopy(p)
        changes, evidence = [], []

        def prepare():
            raw = sources.profiles(data, [key for _, key in pairs])
            app = sources.app_settings(data)
            nodes.check_adapter(p["location"], raw.values())
            for nid, key in pairs:
                old = p["nodes"][nid]
                node = nodes.candidate(
                    nodes.from_profile(raw[key], app, evidence=evidence), old["exit"], old["alias"], key
                )
                diff = nodes.changes(old, node, raw[key])
                if diff:
                    changes.append(
                        (
                            old["alias"],
                            egress.labels(p)[old["exit"]],
                            KINDS[node["kind"]],
                            diff,
                            editor.references(p, [nid]),
                        )
                    )
                nodes.put(draft, node, nid, True)
            return raw, app

        result = request.run(prepare)
        if result is None:
            return
        raw, settings = result

        def check_sources():
            require(sources.profiles_unchanged(data, raw, settings), "核对期间来源改变，请重新刷新")
            return True

        if not changes:
            if request.run(check_sources):
                self.hy2_checked = evidence
                if parent:
                    parent.destroy()
                self.notice("同一来源的节点参数未改变，保留本地别名和组合关联。")
            return

        def done():
            if request.commit(
                draft, check_sources, "节点已更新，组合关联保留。请保存并更新。", [i for i, _ in pairs]
            ):
                self.hy2_checked = evidence
                if parent:
                    parent.destroy()

        source_ui.confirmation(parent or self.root, changes, done)

    def rename(self):
        nid = self.library.selection()[0]
        node = self.p["nodes"][nid]
        win = Dialog(self.root, "修改本地别名", "rename")
        name = tk.StringVar(value=node["alias"])
        entry(line(win.body), name, 40, "name", True)

        def done():
            require(name.get().strip(), "请输入本地别名")
            draft = deepcopy(self.p)
            nodes.put(draft, dict(node, alias=name.get().strip()), nid)
            self.commit(draft, "别名已保存，原节点与组合关联不变。", node_ids=[nid])
            win.destroy()

        win.present("确认修改", done)

    def drop_nodes(self):
        ids = self.library.selection()
        refs = editor.references(self.p, ids)
        if refs:
            confirm(
                self.root,
                "暂不能移除所选节点",
                "以下组合仍在使用它们，请先在首页改选线路，再移除。\n" + "、".join(refs),
                "回到首页",
                self.guide,
                True,
            )
            return

        def done():
            draft = deepcopy(self.p)
            for nid in ids:
                policy.drop_node(draft, nid)
            self.commit(draft, "只移除了本地引用。原始节点不变，可撤销。")

        confirm(
            self.root,
            "移出节点库",
            f"仅移出选中的 {len(ids)} 条本地引用。使用组合为 0，隐藏行和原节点保持不变。",
            "确认移出",
            done,
        )

    def clear_loading(self):
        self.active_label = "未核对"
        self.active_mode = ""
        self.last_check = "尚未检查"
        self.loaded, self.codes = {}, {}
        self.switch_status = {}
        self.tracked = None
        self.diagnostic_details = None
        if hasattr(self, "entry_link"):
            self.entry_link.pack_forget()

    def rescan(self):
        if not self.draft.base:
            self.notice("当前是草稿，请先生成本地版本。")
            return
        scanned = publish.scan(self.folder)
        if scanned != self.scanned:
            self.clear_loading()
        self.scanned = scanned
        self.settings_state()
        self.paint_home()
        self.notice("已按内容核对 v2rayN 自定义配置。识别文件不能证明节点已加载。")

    def watch(self):
        # Keep one timer alive even if the next check coincides with a popup.
        self.root.after(4800, self.watch)
        if self.busy or self._grab_path():
            return
        verification_ui.expire(self)
        verification_ui.guard(self)
        if (
            not self.busy
            and self.stage == 5
            and self.tabs.index("current") == 0
            and not self._grab_path()
            and not self.draft.dirty
        ):
            if self.draft.base and not getattr(self, "watching", False):
                self.watching = True
                version = self.draft.base
                job = self.pool.submit(publish.scan, self.folder)

                def finish():
                    if not job.done():
                        self.root.after(180, finish)
                        return
                    self.watching = False
                    if self.busy or self._grab_path() or self.draft.base != version or self.draft.dirty:
                        return
                    try:
                        scanned = job.result()
                        if scanned != self.scanned:
                            self.scanned = scanned
                            self.clear_loading()
                            self.settings_state()
                            self.paint_home()
                    except Exception as exc:
                        self.notice("自动识别未完成。" + reason(exc))

                self.root.after(180, finish)

    def show_file(self):
        mid = self.mode_id()
        self.draft._check()
        require(self.draft.generated(mid), "请先保存并生成这个组合，避免误用旧文件")
        self.rescan()
        require(
            self.scanned[mid]["status"] in ("new", "unverified"),
            "已找到导入或绑定记录，请核对后继续，避免重复添加",
        )
        path = publish.current(self.folder)[0] / "import" / (mid + ".json")
        self.copy(str(path))
        self.notice(
            "已复制路径。请在 v2rayN 点「添加自定义配置 → 浏览」，在文件名框按 Ctrl+V。文件含连接资料，勿外传。"
        )

    def bindable(self):
        return [k for k, v in self.scanned.items() if v["status"] == "found" and self.draft.generated(k)]

    def enroll(self):
        self.draft._check()
        self.rescan()
        ids = self.bindable()
        require(ids, "未找到匹配的自定义配置，请先保存目标组合并完成首次手动导入")
        selected_tun = self.mode_id() if self.p["modes"].get(self.mode_id(), {}).get("tun_of") else None
        if selected_tun:
            require(selected_tun in ids, "未找到此 TUN 版的独立副本，请先完成导入并重新识别")
            ids = [selected_tun]
        win = Dialog(self.root, "绑定已导入的智能节点", "bind", 815, 490)
        text(
            win.body,
            "v2rayN 首次导入会另存 JSON。绑定后，点「保存并更新」并确认，工具才能更新这些文件。不会改原规则或普通节点。",
            "Body",
            wraplength=760,
        )
        text(
            win.body,
            ("只核对当前 TUN 版。请核对备注和文件尾号，绑定后保持普通版活动。"
             if selected_tun else
             "仅预选无歧义的独立副本。内容相同或候选不唯一时，请核对组合与文件尾号，用 Ctrl 逐个选择。"),
            "Muted",
        )
        choices = grid(
            win.body,
            [("本工具组合", 182), ("v2rayN 自定义节点", 236), ("导入文件尾号", 144), ("匹配结果", 130)],
            "bindings",
            True,
            5,
        )
        lookup = {}
        items = []
        counts = {}
        for k in ids:
            for x in self.scanned[k]["available"]:
                counts[x["IndexId"]] = counts.get(x["IndexId"], 0) + 1
        pick = []
        for k in ids:
            for item in self.scanned[k]["available"]:
                i = str(len(lookup))
                lookup[i] = (k, item["IndexId"])
                single = not self.scanned[k]["ambiguous"] and counts[item["IndexId"]] == 1
                items.append(
                    (
                        i,
                        (
                            self.p["modes"][k]["name"],
                            item.get("Remarks") or "未命名",
                            item["Address"][-13:],
                            "唯一匹配" if single else "请手动核对",
                        ),
                        "good" if single else "warn",
                    )
                )
                if single and (selected_tun or not self.p["modes"][k].get("tun_of")):
                    pick.append(i)
        sync(choices, items, pick)
        suffix = tk.BooleanVar(value=bool(selected_tun) or len(pick) != len(items))

        def toggle_suffix():
            choices.configure(displaycolumns="#all" if suffix.get() else ("0", "1", "3"))

        ttk.Checkbutton(win.actions, text="显示文件尾号", variable=suffix, command=toggle_suffix).pack(
            side="left"
        )
        toggle_suffix()

        def bind():
            self.draft._check()
            selected = choices.selection()
            mapping = dict(lookup[k] for k in selected)
            require(
                len(selected) == len(mapping) == len(set(mapping.values())) and mapping,
                "每个智能节点只能绑定一份独立配置",
            )
            publish.enroll_many(self.folder, mapping, confirm=True)
            self.report = {}
            verification_ui.clear(self, "绑定状态已变化，请为所选组合建立对照。")
            win.destroy()
            self.rescan()
            self.tracked = "绑定完成。在 v2rayN 右键对应智能节点 → 设为活动，然后回这里点「检查 v2rayN 当前节点」。改规则后点「保存并更新」。"
            if any(self.p["modes"][mid].get("tun_of") for mid in mapping):
                self.tracked = "TUN 版已绑定，未加载。请保持普通版活动。仅在可恢复的隔离机试用，重载后核对入口和网卡。"
            self.paint_home()
            self.notice(f"已绑定 {len(mapping)} 个智能节点。尚未确认加载或出口。")

        win.present("确认绑定所选节点", bind)

    def generate(self, focus=None):
        require(self.needed() == 5, "请在首页选择原节点，导入规则并创建至少一个组合")
        self.draft._check()
        workbench_ui.scope(self, focus)

    def preview_scope(self, selection, shared):
        if not workbench_ui.incomplete(self, selection):
            self.later("核对规则集、节点和绑定文件", lambda: self.draft.plan(selection, shared), self.review)

    def review(self, plan):
        if plan.get("local_deletion"):
            labels = books.labels(self.draft.project, self.draft.saved)
            names = "、".join(
                labels[k] for k in plan["selection"] if k not in self.draft.project["rule_sets"]
            )
            confirm(
                self.root,
                "完成本地删除",
                f"规则集「{names}」没有组合引用。只保存这次删除，不写入 v2rayN。其他草稿和历史版本保留。",
                "完成删除",
                lambda: self.write_plan(plan, []),
            )
            return
        workbench_ui.Review(self, plan)

    def write_plan(self, plan, mids, *, candidate=None):
        draft = deepcopy(candidate if candidate is not None else self.draft)
        folder, focus = self.folder, plan.get("addition") or self.mode_id()

        def write():
            result = draft.publish(plan, mids, True, refresh=False)
            draft.after_publish()
            local_only = result.get("local_deletion") or result.get("addition") or not (
                result.get("published") or result.get("updated")
            )
            local = (publish.scan(folder), _controls(folder)) if local_only else None
            return result, local

        def published(value):
            result, local = value
            self.draft = draft
            if local is not None:
                self.finished_publication(result, focus, None, *local)
                return

            def inspect():
                cleanup = history.after_publish(folder, result)
                return cleanup, publish.scan(folder), _controls(folder)

            self.later(
                "完成发布并按授权检查存档",
                inspect,
                lambda checked: self.finished_publication(result, focus, *checked),
            )

        self.later("备份并保存更新", write, published)

    def finished_publication(self, result, focus, cleanup, scanned, controls):
        checked = "已匹配" in self.loaded.values()
        self.recheck.update(self.tests)
        self.clear_loading()
        self.tests, self.report, self.scanned = {}, {}, {}
        verification_ui.clear(self, "已保存。请为当前组合和版本建立对照。")
        count = len(result.get("updated", []))
        self.tracked = (
            f"已更新 {count} 个已绑定的智能节点。若包含活动项，请在 v2rayN 手动「重启服务」，再「检查 v2rayN 当前节点」。"
            if count
            else None
        )
        self.scanned = scanned
        self.refresh(controls=controls, paint=False)
        if self.stage == 5 and self.needed() == 5:
            self.tabs.select(0)
            self.paint_home(focus)
        else:
            self.guide()
            self.paint_home(focus)
        if count:
            msg = f"已更新 {count} 份副本。若包含活动项，请在 v2rayN 手动重启服务，然后检查加载。"
        elif result.get("local_deletion"):
            msg = "已完成本地删除。原有配置和 v2rayN 文件保持不变。"
        elif result.get("published"):
            msg = "已保存本地版本。未绑定或未勾选的副本仍是原内容，请在首页核对新版导入步骤。"
        else:
            msg = "本次范围内生成内容无变化，未新增版本或写入副本。"
        if result.get("rebuild"):
            msg = "TUN 本地版本已核对。副本未改动，需补写时请在「保存并更新」中单独勾选。"
        if result.get("deferred"):
            msg += f" 另有 {len(result['deferred'])} 份 TUN 保留旧版，请到组合详情重新核对。"
        if self.draft.dirty:
            msg += " 其他未发布的草稿仍保留。"
        if cleanup and (cleanup.get("freed") or cleanup.get("warning")):
            detail = archive_ui.result_text(cleanup)
            self.archive.status.set(detail)
            msg += " " + detail
            if cleanup.get("warning"):
                self.tracked = msg
                self.paint_home(focus)
        if result.get("addition"):
            self.notice("已新增 1 份本地 TUN 版。原有组合和副本均未改动。")
            variant_ui.receipt(self, result["addition"])
            return
        self.notice(msg)
        if checked:
            self.diagnose(False, deletion_receipt=msg if result.get("local_deletion") else "")

    def open_faq(self, query="", parent=None):
        import faq_ui

        return faq_ui.show(self, query, parent)

    def help_page(self, filename="guide.html"):
        path = Path(__file__).resolve().with_name(filename)
        require(path.is_file(), "缺少图文帮助，请完整解压工具包")
        if os.name == "nt":
            os.startfile(str(path))
        else:
            self.notice(f"请在解压目录中打开 {filename}。")

    def settings_page(self):
        parent = self.advanced
        title = line(parent, space=0)
        text(title, "设置与恢复", "Heading", "left")
        tool(title, "完整图解（F1）", self.help_page, "Link", "help", True)
        tool(title, "常见问题", lambda: self.open_faq("只读诊断"), "Link", "settings_faq", True)
        self.path_info = tk.StringVar()
        location = line(parent, space=(2, 5))
        text(location, "安装位置", "Muted", "left")
        text(location, self.path_info, "Body", "left", fill="x", wraplength=740)
        bar = line(parent)
        tool(bar, "重新查找", self.discover, key="discover", glyph="search")
        tool(bar, "选择安装目录", self.locate, key="locate", glyph="folder")
        tool(bar, "分别定位", lambda: self.locate(True), key="split")
        tool(bar, "迁移旧设置", self.migrate, key="migrate")
        self.revert = tool(bar, "放弃草稿", self.discard, "Danger", "discard", True)
        self.recover = tool(bar, "恢复中断的更新", self.repair, key="repair", right=True)
        ttk.Separator(parent).pack(fill="x", pady=7)
        grants_bar = line(parent, space=0)
        text(grants_bar, "智能节点管理", "Strong", "left")

        self.old_bindings_btn = tool(
            grants_bar, "核对旧绑定", self.open_old_bindings, key="old_bindings", right=True
        )
        self.old_bindings_btn.pack_forget()
        bar = line(parent)
        self.pick = tk.StringVar()
        self.which = combo(bar, self.pick, (), 20, "mode", self.change_target)
        self.which.pack_configure(fill="x", expand=True, padx=(0, 12))
        self.release = tool(bar, "解除绑定", self.unbind, "Danger", key="unbind")
        self.restore_btn = tool(bar, "恢复上次文件", self.restore, key="restore")
        divider(bar)
        self.rollback_btn = tool(bar, "回退本地生成版", self.rollback, key="rollback")
        self.recover_draft = tool(bar, "找回草稿", self.recover_old, key="recover")
        self.archive = archive_ui.HistoryBar(self, parent)
        ttk.Separator(parent).pack(fill="x", pady=6)
        bar = line(parent)
        text(bar, "本机检查", "Strong", "left")
        tool(bar, "只读诊断", self.diagnose, "Subtle", key="diagnose", glyph="pulse")
        tool(bar, "检查详情", self.show_checks, "Link", "checks")
        tool(bar, "复制脱敏结果", self.copy_report, key="redacted", glyph="copy")
        self.source_check = tool(
            bar, "查看哪些节点变了", lambda: source_ui.review(self), "Action", "sources"
        )
        self.source_check.pack_forget()
        self.advanced_test = tool(
            bar, "可选出口验证", self.network, "Action", key="test", right=True, glyph="route"
        )

        wrap = ttk.Frame(parent)
        wrap.pack(fill="both", expand=True)
        self.log = tk.Text(
            wrap,
            wrap="char",
            height=5,
            padx=12,
            pady=9,
            relief="flat",
            state="disabled",
            foreground="#19374e",
            background="#f4f7fa",
        )
        scroll = ttk.Scrollbar(wrap, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log.pack(fill="both", expand=True)
        self.log.tag_configure(
            "lead", font=ttk.Style(parent).lookup("Strong.TLabel", "font"), foreground="#183e50", spacing3=6
        )
        self.log.tag_configure("context", foreground="#4d6176", spacing3=3)

    def settings_state(self, controls=None):
        loc = self.p.get("location", {}).get("root", "尚未定位")
        self.path_info.set(loc)
        self.mode_choices = {m["name"]: k for k, m in editor.display_modes(self.p)}
        self.which.configure(values=list(self.mode_choices))
        if self.pick.get() not in self.mode_choices:
            self.pick.set(next(iter(self.mode_choices), ""))
        self.managed, previous, pending = controls if controls is not None else _controls(self.folder)
        old = len(self.managed.keys() - self.draft.saved["modes"].keys())
        if old:
            self.old_bindings_btn.configure(text=f"有 {old} 份旧绑定需要核对")
            self.old_bindings_btn.pack(side="right")
        else:
            self.old_bindings_btn.pack_forget()
        item = self.managed.get(self.mode_choices.get(self.pick.get()))
        clean = not self.draft.dirty and self.draft.base
        enable(self.release, item)
        enable(self.restore_btn, item and item.get("backup") and clean)
        enable(self.which, self.mode_choices)
        enable(
            self.rollback_btn, previous and clean and not self.draft.warning
        )
        enable(self.revert, self.draft.dirty or self.draft.warning)
        enable(self.recover, pending)
        enable(self.recover_draft, self.draft.warning)
        active = self.mode_choices.get(self.pick.get())
        ready = self.draft.generated(active)
        pair = not active or verification_ui.supported(self.draft.project, active)
        self.advanced_test.configure(text="可选出口验证" if pair else "无可核验出口")
        enable(self.advanced_test, ready and pair)
        if self.draft.warning:
            self.log_text(self.draft.warning)
        elif not self.report and not self.validation:
            if item:
                self.log_text(
                    "已绑定　"
                    + self.pick.get()
                    + ("\n恢复文件前，请先处理草稿。" if self.draft.dirty else "")
                )
            else:
                self.log_text(
                    "所选组合尚未绑定\n"
                    + guidance(self.scanned.get(self.mode_choices.get(self.pick.get()), {}), None)
                )

    def show_checks(self):
        if not self.diagnostic_details or not self.report:
            self.notice("请先点「只读诊断」，再查看本次检查详情。")
            return
        win = Dialog(self.root, "上次只读检查", "diagnostic_details", 846, 548)
        from tkinter.scrolledtext import ScrolledText

        box = ScrolledText(win.body, wrap="char", font="TkDefaultFont", width=68)
        box.pack(fill="both", expand=True)
        box.configure(
            relief="flat",
            highlightthickness=1,
            highlightbackground="#d7e1ec",
            highlightcolor="#30726c",
            padx=10,
            pady=6,
            spacing3=4,
        )
        box.tag_configure(
            "heading",
            foreground="#006b60",
            background="#e6f4f1",
            font=ttk.Style(win).lookup("Strong.TLabel", "font"),
            spacing1=7,
            spacing3=7,
        )
        box.tag_configure("key", foreground="#4d6176")
        box.tag_configure("value", foreground="#172d43", lmargin2=136)
        box.tag_configure("problem", foreground="#a12e28", lmargin2=136)
        box.configure(tabs=(136,))

        def field(label, value, style="value"):
            box.insert("end", label + "\t", "key")
            box.insert("end", str(value) + "\n", style)

        def checks(items):
            passed = []
            for key, result in items:
                if result == "通过":
                    passed.append(key)
                else:
                    field(key, result, "problem")
            if passed:
                field("已通过", "、".join(passed))

        active, linked, checked, modes = self.diagnostic_details
        field("v2rayN 当前选中", active)
        if linked:
            field("对应组合", linked)
        field("最后核对", checked)
        if entry := self.report.get("inboundCheck"):
            field("入口识别", entry["summary"])
            button(win.actions, "查看入口", lambda: inbound_ui.show(self, win), "Link", "entries")
        remaining = dict(self.report["steps"])
        for number, name, status, bound, egress_state in modes:
            box.insert("end", f"组合 {number}　{name}\n", "heading")
            field("加载核对", status)
            field("绑定状态", bound)
            field("出口验证", egress_state)
            prefix = f"组合 {number} "
            checks(
                (key[len(prefix) :], remaining.pop(key)) for key in list(remaining) if key.startswith(prefix)
            )
        if remaining:
            box.insert("end", "\n本机环境与文件\n", "key")
            checks(remaining.items())
        box.configure(state="disabled")
        win.actions.children["cancel"].pack_forget()
        win.present("返回", win.destroy)
        box.focus_set()

    def log_text(self, value):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        lead, sep, context = value.partition("\n")
        self.log.insert("end", lead, "lead")
        if sep:
            self.log.insert("end", sep + context, "context")
        self.log.yview_moveto(0)
        self.log.configure(state="disabled")

    def reload(self, msg, discard=False):
        self.draft.reload(ignore_draft=discard)
        self.clear_loading()
        self.tests, self.report, self.scanned = {}, {}, {}
        self.tracked = None
        verification_ui.clear(self, "本地版本或绑定状态已变化，请重新建立对照。")
        self.refresh()
        self.guide()
        if self.draft.base:
            self.rescan()
        self.notice(msg)

    def discard(self):
        confirm(
            self.root,
            "放弃尚未生成的编辑",
            "将放弃所有规则集、组合与共享节点的未发布编辑。只撤销当前套的一步，请取消并在分流规则页点「撤销」。",
            "确认放弃",
            lambda: self.reload("已放弃本地草稿。", True),
            True,
        )

    def confirm_restore(self, title, content, action, done):
        win = Dialog(self.root, title, "confirm", 750, 455)
        text(win.body, "请核对恢复内容。以前移除的组合或规则集可能重新出现。", "Warning", wraplength=680)
        self.read_list(win, content)

        def accept():
            win.destroy()
            done()

        win.present(action, accept)

    def repair(self):
        expected = digest(file_json(self.folder / "pending.json"))
        details = removal.recovery_summary(self.draft)

        def done():
            publish.recover(self.folder, True, expected=expected)
            self.reload("已恢复批量更新前的文件。请核对加载状态。")

        self.confirm_restore(
            "恢复中断的更新",
            "将核对备份和文件关系，恢复上次未完成更新前的状态。外部改动不会被覆盖。\n\n" + details,
            "确认恢复",
            done,
        )

    def recover_old(self):
        prior = file_json(self.draft.path)
        require(digest(prior) == self.draft.token, "草稿已改变，请重开后核对。")

        def done():
            self.draft.recover()
            self.reload("已恢复草稿，请核对原节点和防护设置。")

        self.confirm_restore(
            "恢复不同步的草稿",
            "把旧草稿作为新的本地编辑继续，已有生成版与绑定文件不变。\n\n"
            + removal.restoring(self.draft, prior["project"]),
            "恢复草稿",
            done,
        )

    def rollback(self):
        state = publish.state(self.folder)
        _, prior, manifest = publish.revision(self.folder, state["previous"])
        records = publish.managed(self.folder)
        expected = digest([state, manifest, records])

        def go():
            self.later(
                "验证上次生成版",
                lambda: publish.rollback(self.folder, workspace=self.draft, expected=expected),
                lambda _: self.reload("已回退本地版本。未改副本，新版独有的绑定随原版本保留。"),
            )

        self.confirm_restore(
            "回退本地生成版",
            "验证完整性、节点和防护后切换到前一本地版本。已导入的智能节点保持原样，已解除的授权不会自动恢复。\n\n"
            + ("待核对的 TUN 仍会保留旧文件和状态。\n" if self.draft.info.get("deferred") else "")
            + removal.restoring(self.draft, prior)
            + "\n"
            + grants.rollback_summary(self.draft, prior, records),
            "回退本地版本",
            go,
        )

    def restore(self):
        mid = self.mode_choices[self.pick.get()]

        def go():
            self.later(
                "恢复上次绑定文件",
                lambda: publish.apply(self.folder, mid, True, True),
                lambda _: self.reload("已恢复单个绑定文件，请在 v2rayN 重载并检查。"),
            )

        confirm(
            self.root,
            "恢复上一次的文件",
            "只恢复「" + self.pick.get() + "」的绑定文件。当前文件会先备份。原节点不变。",
            "确认恢复",
            go,
            True,
        )

    def open_old_bindings(self):
        self.later(
            "核对旧授权和外部文件",
            lambda: grants.list_old(self.draft),
            lambda items: grants.show(self, items),
        )

    def grant_changed(self, message):
        self.report = {}
        verification_ui.clear(self, "绑定状态已变化，请重新建立对照。")
        self.scanned = {}
        self.clear_loading()
        self.settings_state()
        if self.draft.base:
            self.rescan()
        self.notice(message)

    def unbind(self, mid=None):
        mid = mid or self.mode_choices.get(self.pick.get())
        self.draft._check()
        known = self.managed.get(mid)
        require(known, "所选组合尚未绑定。")

        def done():
            self.draft._check()
            publish.unbind(self.folder, [mid], True, expected=known)
            self.grant_changed("已解除绑定，保留 v2rayN 已导入文件和普通节点。")

        confirm(
            self.root,
            "解除绑定",
            "以后不再更新「"
            + self.p["modes"][mid]["name"]
            + "」的已导入文件。解除只撤销更新权限，保留组合和 v2rayN 文件。旧备份不再受该绑定保护。",
            "解除绑定",
            done,
            True,
        )

    def migrate(self):
        saved = sources.legacy(self.folder)
        require(
            saved and not self.p["nodes"],
            "仅空节点库可迁移旧版 2.0 设置。P3D.2 已保存数据会自动读取，无需迁移",
        )
        loc = self.p.get("location") or sources.location(saved["root"])
        root = Path(loc["data"])
        raw = sources.profiles(root, list(saved["ids"].values()))
        nodes.check_adapter(loc, raw.values())
        draft = deepcopy(self.p)
        draft["location"] = loc
        lines = []
        for key, source in saved["ids"].items():
            if key not in {"lc-hy", "lc-vl", "lc-hop", "home-hy", "home-vl", "home-hop"}:
                continue
            row = raw[source]
            g = "LC" if key.startswith("lc-") else "HOME"
            item = nodes.candidate(
                nodes.from_profile(row, sources.app_settings(root)), g, row["Remarks"], source
            )
            nodes.put(draft, item, confirmed=True)
            lines.append(item["alias"] + " → " + EXITS[g])
        require(lines, "旧版没有可迁移节点，请从本地节点库选择")

        def done():
            self.migration_names = saved.get("names", {})
            self.commit(draft, "已保存旧版节点的本地引用。旧文件未修改。")
            self.guide()
            if self.stage == 3:
                for name, item in self.importer.options.items():
                    if item["Id"] == saved["rule_id"]:
                        self.importer.source.set(name)
                        self.importer.load()
                        break

        confirm(
            self.root,
            "核对旧节点及归属",
            "\n".join(lines) + "\n请核实身份和归属，旧设置会保留。",
            "确认迁移",
            done,
        )

    def local_status(self, local, stamp, codes):
        self.codes = dict(codes)
        self.switch_status = local.get("switch", {})
        self.last_check = datetime.fromisoformat(stamp).astimezone().strftime("%m-%d %H:%M:%S")
        kind = local.get("kind", "未知")
        self.active_label = kind + "「" + local["active"] + "」" if kind != "未知" else "无法确认"
        self.active_mode = local.get("related", "")
        if self.active_mode == local.get("active"):
            self.active_mode = ""
        for mid, code in codes.items():
            if code in ("ready", "reload", "process", "source", "transition") and mid in self.draft.saved["modes"]:
                name = self.draft.saved["modes"][mid]["name"]
                if name != local.get("active"):
                    self.active_mode = name
                break

    @property
    def active_summary(self):
        return self.active_label + (f"，对应组合「{self.active_mode}」" if self.active_mode else "")

    def activity_summary(self):
        linked = f"\n对应组合　{self.active_mode}" if self.active_mode else ""
        return f"v2rayN 当前选中　{self.active_label}{linked}\n最后核对　{self.last_check}"

    def diagnose_here(self):
        self.diagnose(False)

    def diagnose(self, show=True, *, deletion_receipt=""):
        source = self.draft.saved if self.draft.base else self.draft.project
        loc = source.get("location")
        target = self.mode_choices.get(self.pick.get()) if show else self.mode_id()

        folder = self.folder
        base = self.draft.base

        def observe():
            observation = verify.inspect_desktop(folder, loc)
            return observation, (publish.scan(folder), _controls(folder)) if base else None

        def done(checked):
            observation, result = checked
            report, runtime, local = observation
            report["checkedUTC"] = publish.now()
            verification_ui.expire(self)
            if not report["modes"] and self.validation:
                verification_ui.invalidate(self, "未能确认当前加载，请重新核对出口。")
            if self.draft.dirty:
                report["draft"] = "仅核对上次生成版，未发布的编辑不参与加载检查"
            if self.error:
                report["lastError"] = self.error
            if result is not None:
                self.scanned, controls = result
                self.settings_state(controls)
            self.report = report
            self.clear_loading()
            info = []
            for k, row in zip(sorted(source["modes"]), report["modes"]):
                self.loaded[k] = "已匹配" if row["loaded"] else "未匹配"
                code = self.codes[k] = row.get("code", "unknown")
                if self.validation.get("mid") == k:
                    verification_ui.observe_activity(self, code, runtime, report["checkedUTC"])
                name = source["modes"][k]["name"]
                egress_state = (
                    verification_ui.verdict(self, k) if k in self.draft.project["modes"] else "未核验"
                )
                status = verification_ui.REASONS.get(code, "未确认")
                info.append((row["number"], name, status, row["managed"], egress_state))
            self.local_status(local, report["checkedUTC"], self.codes)
            outcome = self.codes.get(target)
            title = source["modes"].get(target, {}).get("name")
            if outcome == "ready":
                summary = f"正在使用，配置一致\n上次核对的组合　{title}"
            elif outcome == "other" or (outcome == "wrong_copy" and "已匹配" in self.loaded.values()):
                summary = f"v2rayN 选中另一组合。{self.active_summary}。要使用「{title}」，请在 v2rayN 设为活动并重启服务。"
            elif outcome == "source":
                summary = "已加载生成版，所用源节点有变化\n请查看哪些节点变了，核实后再刷新。"
            elif outcome == "ordinary":
                summary = (
                    f"当前是普通节点。{self.active_label}。请在 v2rayN 把目标自定义配置「{title}」设为活动。"
                )
            elif outcome in (
                "drift",
                "deferred",
                "outdated",
                "missing",
                "reload",
                "wrong_copy",
                "ambiguous",
                "process",
                "unverified",
            ):
                summary = (
                    verification_ui.REASONS[outcome] + "。" + guidance(self.scanned.get(target, {}), outcome)
                )
            else:
                summary = "暂时无法确认目标加载。请查看检查详情，核对安装位置与当前服务。"
            caution = self.switch_status.get("label")
            if caution:
                summary = caution + "\n" + self.switch_status["detail"]
                if outcome == "other":
                    summary += "\nv2rayN 选中的是另一组合，请先核实活动项。"
            elif source["modes"].get(target, {}).get("tun_of"):
                summary = "原生 TUN 仅限隔离试验。先在组合详情核对两版状态。"
            changes = local.get("changes", [])
            if changes:
                self.source_check.pack(side="left", padx=4)
                affected = sum(target in c["modes"] for c in changes)
                summary += f"\n{len(changes)} 个源节点有变化，其中 {affected} 个用于所选组合。"
            else:
                self.source_check.pack_forget()
            if self.draft.dirty:
                summary += " 本次仅核对已生成版。"
            self.tracked = summary
            self.diagnostic_details = self.active_label, self.active_mode, self.last_check, info
            self.entry_summary()
            self.log_text(
                summary + ("\n" + self.validation["summary"] if self.validation.get("summary") else "")
            )
            if show:
                self.tabs.select(3)
            self.paint_home()
            # A successful automatic check must not erase the deletion receipt
            # just because a different edit still has an unpublished draft.
            if caution:
                self.notice(
                    (deletion_receipt + " " if deletion_receipt else "")
                    + ("源节点有变化，请核实。 " if outcome == "source" else "")
                    + caution + "。请到组合详情查看切换检查。"
                )
            elif deletion_receipt and outcome == "ready":
                self.notice(deletion_receipt)
            elif outcome == "ready":
                self.notice(
                    "核对的是已生成版，草稿尚未发布。"
                    if self.draft.dirty
                    else "当前组合加载一致。其他节点有变化，请查看变更清单。"
                    if changes
                    else "已核对本机加载，未测试出口。"
                )
            else:
                self.notice(("已完成本地删除。" if deletion_receipt else "") + summary)

        self.later("只读检查加载状态", observe, done)

    def copy_report(self):
        verification_ui.expire(self)
        require(self.report or self.error or self.validation, "请先运行只读诊断或核对出口")
        self.copy(json.dumps(verification_ui.redacted(self), indent=2, ensure_ascii=False))
        self.notice("已复制脱敏诊断。")

    def change_target(self):
        mid = self.mode_choices.get(self.pick.get())
        changed = self.validation and self.validation["mid"] != mid
        self.settings_state()
        if changed:
            verification_ui.invalidate(self, "目标组合已切换，旧对照不再使用。请为当前组合重新建立对照。")

    def network(self):
        verification_ui.Panel(self)


if __name__ == "__main__":
    import tempfile

    root = tk.Tk()
    if "--smoke" in sys.argv:
        with tempfile.TemporaryDirectory() as d:
            app = App(root, Path(d), auto=False)
            for n in range(4):
                app.tabs.select(n)
                root.update()
            app.close()
    else:
        try:
            app = App(root)
        except Exception as exc:
            from tkinter import messagebox

            messagebox.showerror(
                "本地数据读取失败", reason(exc) + "。已保留本地文件，请核对用户目录和上次备份。"
            )
            root.destroy()
            raise SystemExit(1)
        root.mainloop()
