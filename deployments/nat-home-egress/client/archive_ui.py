"""Preview local retention in Settings. The UI never receives file names or deletion paths."""

import tkinter as tk
from tkinter import ttk

import history
from common import reason, require
from widgets import Dialog, button, confirm, enable, entry, line, text


def amount(n):
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024 or unit == "GiB":
            return f"{n} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def totals(p):
    return (
        f"{p['versions']} 个版本　{p['backups']} 份备份　占用 {amount(p['bytes'])}　"
        f"可释放 {amount(p['free'])}" + ("　·　有待续清理" if p.get("pending_cleanup") else "")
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
        text(bar, self.status, "Muted", "left", "x", wraplength=570)

    def display(self, plan):
        mode = f"自动保留 {plan['keep']} 版" if plan["enabled"] else "自动清理已关"
        self.status.set(totals(plan) + "　·　" + mode)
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
        super().__init__(self.app.root, "本地存档 · 预览与清理", "history_preview", 770)
        self.bar = bar
        self.plan = plan
        self.limit = tk.StringVar(value=str(plan["keep"]))
        text(
            self.body,
            "自动清理已开启" if plan["enabled"] else "自动清理已关闭，未确认前保留所有历史。",
            "Accent",
        )
        controls = line(self.body, space=8)
        text(controls, "保留最近", "Text", "left")
        entry(controls, self.limit, 6, "keep")
        text(controls, "个完整版本", "Text", "left")
        self.preview_btn = button(controls, "重新预览", self.preview, key="preview")
        ttk.Separator(self.body).pack(fill="x", pady=6)
        self.summary = tk.StringVar()
        self.detail = tk.StringVar()
        text(self.body, self.summary, "Strong")
        text(self.body, self.detail, "Warning", wraplength=690)
        text(
            self.body,
            "额外保护当前版、上一版、绑定及恢复所需整套版本、草稿来源和在用备份。相同时间的边界版本一并保留。",
            "Body",
            wraplength=690,
        )
        text(
            self.body,
            "只清理本工具中可核实且不再需要的历史和旧备份，不删除 v2rayN 文件。清理不可撤销。",
            "Body",
            wraplength=690,
        )
        text(
            self.body,
            "保存自动清理设置本次不删文件。以后仅在发布有变化且草稿处理完成后执行。手动清理只执行一次，不改变保留设置。",
            "Muted",
            wraplength=690,
        )
        self.auto_btn = button(
            self.actions,
            "更新自动清理设置" if plan["enabled"] else "确认开启自动清理",
            self.configure_auto,
            key="auto",
        )
        self.present("仅清理本次…", self.manual)
        self.trace = self.limit.trace_add("write", self.invalidate)
        self.render(plan)

    def destroy(self):
        if getattr(self, "trace", None):
            self.limit.trace_remove("write", self.trace)
            self.trace = None
        super().destroy()
        # Release Tcl variables on this UI callback, even if widgets keep the dialog in a cycle.
        self.limit = self.summary = self.detail = None

    def invalidate(self, *_):
        self.plan = None
        self.summary.set("保留数量已改变，请重新预览。")
        self.detail.set("未执行清理")
        enable(self.auto_btn, False)
        enable(self.accept, False)

    def preview(self):
        value = self.limit.get().strip()
        require(
            value.isdecimal() and len(value) <= 4 and int(value) > 0, "保留数量应为 1 到 9999 之间的整数"
        )
        self.app.later(
            "重新计算可释放空间", lambda: history.preview(self.app.folder, int(value)), self.render, self
        )

    def render(self, plan):
        self.plan = plan
        self.summary.set(totals(plan))
        resume = "上次清理中断，确认后先处理已核验的剩余项目。" if plan["pending_cleanup"] else ""
        self.detail.set(
            resume
            + f"本次可移除 {plan['drop_versions']} 个完整版本、{plan['drop_backups']} 份备份。"
            + f"恢复引用保护 {plan['protected']} 个版本。跳过 {plan['ignored']} 个未识别项。"
        )
        enable(self.auto_btn, True)
        enable(self.accept, plan["free"] > 0 or plan["pending_cleanup"])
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
            self.destroy()
            self.app.later(
                "复核并清理本地存档",
                lambda: history.cleanup(self.app.folder, plan, True),
                lambda result: self.bar.completed(result_text(result)),
            )

        confirm(
            self,
            "确认一次性清理",
            ("将先完成上次已确认的清理，即使只剩空目录或清理记录。" if plan["pending_cleanup"] else "")
            + f"本次选中 {plan['drop_versions']} 个完整旧版本和 {plan['drop_backups']} 份旧备份，"
            + f"预计释放 {amount(plan['free'])}。此操作不可撤销，自动清理设置不变。",
            "确认清理",
            go,
            True,
        )
