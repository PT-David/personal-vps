"""Preview local retention in Settings. The UI never receives file names or deletion paths."""

import tkinter as tk
from tkinter import ttk

import history
from common import reason, require
from widgets import Dialog, button, combo, confirm, enable, entry, line, text

ALL = "全部存档"
GLOBAL = "包含已移除组合的历史和混合版本"
POLICY = (
    "开启后，只有发布有变化且草稿已核对时才自动清理全库。"
    "额外保护当前版、上一版、绑定和恢复所需版本、草稿来源、在用备份及保留边界同时间的版本。"
)


def amount(n):
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024 or unit == "GiB":
            return f"{n} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def totals(p):
    return (
        f"{p['versions']} 个版本和 {p['backups']} 份备份共占用 {amount(p['bytes'])}，"
        f"可释放 {amount(p['free'])}" + ("。有待续清理" if p.get("pending_cleanup") else "")
    )


def result_text(r):
    if r.get("warning"):
        return r["warning"]
    return f"已清理 {r['versions']} 个版本和 {r['backups']} 份备份，释放 {amount(r['freed'])}。"


class HistoryBar:
    def __init__(self, app, parent):
        self.app = app
        self.serial = 0
        self.status = tk.StringVar(value="打开设置查看占用。尚未授权时不会自动清理。")
        bar = line(parent)
        text(bar, "本地存档", "Strong", "left")
        button(bar, "预览与清理", self.open, key="history", right=True)
        self.disable_btn = button(bar, "关闭自动清理", self.off, "Link", "stop_auto", True)
        enable(self.disable_btn, False)
        text(bar, self.status, "Muted", "left", "x", wraplength=520)

    def display(self, plan):
        mode = f"自动保留 {plan['keep']} 版" if plan["enabled"] else "自动清理已关"
        self.status.set(totals(plan) + "。" + mode + "。")
        enable(self.disable_btn, plan["enabled"])

    def refresh(self):
        app = self.app
        self.serial += 1
        token = self.serial

        def inspect():
            try:
                return history.summary(app.folder)
            except Exception as exc:
                return reason(exc)

        job = app.pool.submit(inspect)

        def finish():
            if token != self.serial:
                return
            if not job.done():
                app.root.after(80, finish)
                return
            value = job.result()
            if isinstance(value, dict):
                self.display(value)
            else:
                self.status.set("清理暂停。" + value)
                enable(self.disable_btn, True)

        app.root.after(60, finish)

    def off(self):
        self.app.later(
            "关闭自动清理",
            lambda: history.disable(self.app.folder),
            lambda _: self.completed("自动清理已关闭。未删除文件。"),
        )

    def completed(self, message):
        self.app.error = ""
        self.refresh()
        self.app.notice(message)
        self.app.log_text(message)

    def open(self):
        def ready(plan):
            self.display(plan)
            HistoryDialog(self, plan)

        self.app.later("核对存档与恢复引用", lambda: history.preview(self.app.folder), ready)


class HistoryDialog(Dialog):
    def __init__(self, bar, plan):
        self.app = bar.app
        super().__init__(self.app.root, "本地存档　预览与清理", "history_preview", 770)
        self.bar = bar
        self.plan = plan
        self.limit = tk.StringVar(value=str(plan["keep"]))
        self.scope = tk.StringVar(value=ALL)
        self.serial = 0
        self.history_only = False
        self.search = tk.StringVar()
        self.category = tk.StringVar()
        self.found = tk.StringVar()
        selector = line(self.body, space=2)
        text(selector, self.category, "Strong", "left")
        self.picker = combo(selector, self.scope, [ALL], 34, "archive_mode")
        self.picker.pack_configure(fill="x", expand=True, padx=(0, 14))
        self.toggle = button(selector, "查看已移除组合", self.switch, key="past", right=True)
        self.finder = ttk.Frame(self.body)
        text(self.finder, "历史搜索", "Text", "left")
        entry(self.finder, self.search, 30, "archive_search")
        text(self.finder, self.found, "Muted", "left")
        controls = self.controls = line(self.body, space=2)
        text(controls, "保留最近", "Text", "left")
        entry(controls, self.limit, 6, "keep")
        text(controls, "个全库版本", "Text", "left")
        self.preview_btn = button(controls, "重新预览", self.preview, key="preview")
        text(controls, "自动清理已开启" if plan["enabled"] else "自动清理已关闭", "Accent", "right")
        ttk.Separator(self.body).pack(fill="x", pady=4)
        self.summary = tk.StringVar()
        self.detail = tk.StringVar()
        self.notes = tk.StringVar()
        self.header = line(self.body, space=3)
        self.prompt = text(self.header, self.summary, "Strong")
        self.metrics = ttk.Frame(self.header)
        self.counts = []
        for i, title in enumerate(("本地版本", "文件备份", "占用空间", "可释放空间")):
            self.metrics.columnconfigure(i, weight=1, uniform="stat")
            group = ttk.Frame(self.metrics)
            group.grid(row=0, column=i, sticky="ew")
            text(group, title, "Muted").pack_configure(pady=0)
            value = text(group, "", "Accent" if i == 3 else "Strong")
            self.counts.append(value)
        text(self.body, self.detail, "Warning", wraplength=690)
        text(self.body, self.notes, "Body", wraplength=690)
        text(
            self.body,
            "清理不可撤销。仅处理本工具的存档，不删除 v2rayN 副本、迁移原件和未知文件。手动清理不改变自动设置。",
            "Muted",
            wraplength=690,
        )
        self.auto_btn = button(
            self.actions,
            "更新自动清理设置" if plan["enabled"] else "确认开启自动清理",
            self.configure_auto,
            key="auto",
        )
        if hasattr(self.app, "open_faq"):
            button(
                self.actions,
                "常见问题",
                lambda: self.app.open_faq("预览与清理", parent=self),
                "Link",
                "archive_faq",
            )
        self.present("仅清理本次…", self.manual)
        self.trace = self.limit.trace_add("write", self.invalidate)
        self.scope_trace = self.scope.trace_add("write", self.invalidate)
        self.search_trace = self.search.trace_add("write", self.filter)
        self.render(plan)

    def switch(self):
        self.history_only = not self.history_only
        if self.history_only:
            self.finder.pack(fill="x", before=self.controls, pady=3)
        else:
            self.finder.pack_forget()
        self.search.set("")
        self.fit()

    def filter(self, *_):
        # Changing visibility only changes the picker. Do not keep a hidden
        # selection or silently broaden a per-mode preview to all archives.
        term = self.search.get().strip().casefold()
        if self.history_only:
            self.ids = {
                label: key
                for key, label in self.catalog.items()
                if key in self.removed and (term in label.casefold() or term in key)
            }
            n = len(self.ids)
            self.category.set("已移除组合")
            self.toggle.configure(text="返回当前组合")
            self.found.set(f"按名称或编号搜索，找到 {n} 项。" if n else "没有匹配项，请修改搜索词。")
        else:
            self.ids = {
                ALL: None,
                **{label: key for key, label in self.catalog.items() if key not in self.removed},
            }
            self.category.set("当前组合")
            self.toggle.configure(text=f"查看已移除组合（{len(self.removed)}）")
        self.picker.configure(values=list(self.ids))
        enable(self.toggle, self.history_only or self.removed)
        enable(self.picker, self.ids)
        self.scope.set("")

    def destroy(self):
        if getattr(self, "trace", None):
            self.limit.trace_remove("write", self.trace)
            self.scope.trace_remove("write", self.scope_trace)
            self.search.trace_remove("write", self.search_trace)
            self.trace = None
        super().destroy()
        # Release Tcl variables on this UI callback, even if widgets keep the dialog in a cycle.
        self.limit = self.summary = self.detail = self.notes = None
        self.scope = self.search = self.category = self.found = None

    def invalidate(self, *_):
        self.serial += 1
        self.plan = None
        choice = self.scope.get()
        selected = choice in self.ids
        self.metrics.pack_forget()
        self.prompt.pack(fill="x", pady=3)
        self.summary.set(
            "范围或保留数量已改变，请重新预览。" if selected else "请明确选择范围，再重新预览。"
        )
        self.detail.set(
            "全部存档" + GLOBAL + "。" if choice == ALL else "只筛选列表不会清理文件，也不改变保留规则。"
        )
        self.notes.set("单个组合只清独有存档。调整自动设置请明确选择「全部存档」。")
        enable(self.preview_btn, selected)
        enable(self.auto_btn, False)
        enable(self.accept, False)

    def preview(self):
        value = self.limit.get().strip()
        choice = self.scope.get()
        require(choice in self.ids, "筛查组合已变化，请重新打开预览。")
        mid = self.ids[choice]
        require(
            value.isdecimal() and len(value) <= 4 and int(value) > 0, "保留数量应为 1 到 9999 之间的整数"
        )
        self.invalidate()
        serial = self.serial

        def ready(plan):
            if self.trace and self.serial == serial:
                self.render(plan)

        self.app.later(
            "重新计算可释放空间",
            lambda: history.preview(self.app.folder, int(value), mid=mid),
            ready,
            self,
        )

    def render(self, plan):
        self.removed = set(plan["removed"])
        self.catalog = plan["choices"]
        mid = plan["mid"]
        self.filter()
        label = self.catalog[mid] if mid else ALL
        if label not in self.ids or self.ids[label] != mid:
            self.detail.set("组合的归属或名称已经改变。请重新选择，不会自动改成全库。")
            return
        self.scope.set(label)
        self.plan = plan
        self.prompt.pack_forget()
        values = (
            f"{plan['versions']} 个版本",
            f"{plan['backups']} 份备份",
            amount(plan["bytes"]),
            amount(plan["free"]),
        )
        for field, value in zip(self.counts, values):
            field.configure(text=value)
        self.metrics.pack(fill="x")
        resume = "上次清理中断，确认后先处理已核验的剩余项目。" if plan["pending_cleanup"] else ""
        available = plan["free"] > 0 or plan["pending_cleanup"]
        count = f"当前可清理 {plan['drop_versions']} 个完整版本、{plan['drop_backups']} 份备份。"
        if not available:
            count += "没有可清内容，清理按钮不可用。"
        if mid:
            self.detail.set(f"仅清理「{self.scope.get()}」独有存档。\n{resume}{count}")
            self.notes.set(history.remaining(plan))
        else:
            self.detail.set(f"全部存档{GLOBAL}。\n{resume}{count}")
            self.notes.set(
                f"恢复引用保护 {plan['protected']} 个版本和 {plan['held']} 份备份。"
                f"保留 {plan['unknown']} 份归属不明的备份及 {plan['ignored']} 个未识别项。\n"
                "保存自动设置本次不删文件。" + POLICY
            )
        enable(self.auto_btn, not mid)
        enable(self.accept, available)
        self.fit()

    def configure_auto(self):
        plan = self.plan
        require(plan, "请重新预览")
        self.destroy()
        self.app.later(
            "保存保留设置",
            lambda: history.configure(self.app.folder, plan, True, True),
            lambda _: self.bar.completed(
                f"保留最近 {plan['keep']} 版和恢复所需版本。已授权自动清理，本次未删除文件。"
            ),
        )

    def manual(self):
        plan = self.plan
        require(plan, "请重新预览")

        def go():
            require(self.plan is plan, "范围或数量已经改变，请重新预览。")
            self.destroy()

            def completed(result):
                self.bar.completed(result_text(result))
                if result.get("remaining"):
                    win = Dialog(self.app.root, "清理结果与保留原因", "history_result", 700)
                    text(win.body, result_text(result), "Strong")
                    text(win.body, result["remaining"], "Body", wraplength=615)
                    win.actions.children["cancel"].pack_forget()
                    win.present("关闭", win.destroy)

            self.app.later(
                "复核并清理本地存档",
                lambda: history.cleanup(self.app.folder, plan, True),
                completed,
            )

        confirm(
            self,
            "确认一次性清理",
            f"范围为「{self.scope.get()}」。"
            + ("" if plan["mid"] else GLOBAL + "。")
            + ("将先完成上次已确认的清理，即使只剩空目录或清理记录。" if plan["pending_cleanup"] else "")
            + f"本次选中 {plan['drop_versions']} 个完整旧版本和 {plan['drop_backups']} 份旧备份，"
            + f"预计释放 {amount(plan['free'])}。此操作不可撤销，自动清理设置不变。",
            "确认清理",
            go,
            True,
        )
