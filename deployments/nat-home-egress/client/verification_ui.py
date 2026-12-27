"""Persistent, explicit Windows egress checks. Only the two network buttons may start requests."""

import math
import queue
import re
import tkinter as tk
from copy import deepcopy
from tkinter import ttk

import editor
import policy
import verify_windows as verify
from common import Refused, reason, require
from widgets import Dialog, button, combo, confirm, enable, line, text

OK = "两个出口均符合各自预期"
REASONS = {
    "ordinary": "普通节点活动",
    "other": "另一组合活动",
    "outdated": "文件待更新",
    "process": "进程未确认",
    "reload": "等待重载",
    "drift": "绑定文件已改变",
    "wrong_copy": "活动文件不符",
    "missing": "尚未导入",
    "ambiguous": "请确认绑定",
    "unknown": "活动项未确认",
    "config": "本机核对失败",
    "ready": "已匹配",
}

IDLE = "请先建立独立对照。可保持普通节点活动，无需开启 TUN。"
TAGS = {"LC": "莱卡云", "HOME": "家宽"}


def statuses(label):
    return {k: label for k in policy.EXITS}


def clear(app, message=""):
    if getattr(app, "validation", None):
        app.log_text(message)
    app.reference = None
    app.tests = {}
    app.validation = {}
    app.validation_note = message


def invalidate(app, message):
    if not app.validation and not app.reference:
        return
    clear(app, message)
    app.paint_home()


def expire(app):
    if app.reference and app.reference.remaining() <= 0:
        invalidate(app, "对照已过 30 分钟，旧结果已失效。请为当前组合重新建立对照。")
        return True
    return False


def redacted(app):
    # Only explicitly classified fields cross the clipboard boundary. In particular, no raw
    # exception messages, selected names, node IDs, mode IDs, paths, or baseline values.
    source = app.report
    result = {key: source[key] for key in ("schema", "tun", "strictRequested", "draft") if key in source}
    stamp = source.get("generatedUTC")
    if isinstance(stamp, str) and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?\+00:00", stamp
    ):
        result["generatedUTC"] = stamp
    result["steps"] = {k: ("通过" if v == "通过" else "未通过") for k, v in source.get("steps", {}).items()}
    result["modes"] = []
    for mid, row in zip(sorted(app.p["modes"]), source.get("modes", [])):
        safe = {key: row[key] for key in ("number", "copies", "managed", "loaded", "code") if key in row}
        safe["egress"] = app.tests.get(mid, "未验证")
        result["modes"].append(safe)
    if app.error:
        result["lastError"] = "上一步未完成，请在本机查看原因"
    data = app.validation
    result["network"] = "未执行"
    if data:
        ref = app.reference
        result["network"] = dict(
            target=sorted(app.p["modes"]).index(data["mid"]) + 1,
            activity=data["code"],
            baseline="有效" if ref and ref.remaining() > 0 else "未建立或无效",
            reference=data["sample"],
            comparison=data["comparison"],
            result=data["outcome"],
        )
    return result


class Panel(Dialog):
    def __init__(self, app):
        self.app = app
        app.draft._check()
        require(not app.draft.dirty and app.draft.base, "请先保存生成，再进行出口验证")
        expire(app)
        super().__init__(app.root, "双出口验证", "network", 870, 580)
        self.timer = None
        self.state_info = None
        self.selection = tk.StringVar(value=app.pick.get())
        self.activity = tk.StringVar(value="正在读取 v2rayN 的活动记录…")
        self.loading = tk.StringVar()
        self.rules = tk.StringVar()
        self.baseline = tk.StringVar()
        self.summary = tk.StringVar()
        self.detail = tk.StringVar()
        self.values = {
            group: {tag: tk.StringVar(value="待检查") for tag in policy.EXITS}
            for group in ("sample", "comparison")
        }
        self.ips = {group: {tag: tk.StringVar() for tag in policy.EXITS} for group in self.values}
        row = line(self.body)
        text(row, "目标组合", "Strong", "left")
        self.picker = combo(row, self.selection, list(app.mode_choices), 21, "target_mode", self.changed)
        self.local_btn = button(row, "重新核对加载", lambda: self.run("inspect"), key="recheck")
        self.tun = tk.StringVar()
        text(row, self.tun, "Muted", "right")
        text(self.body, self.activity, "Strong", wraplength=805)
        text(self.body, self.loading, "Body", wraplength=804)
        control = line(self.body, space=3)
        self.rule_btn = button(control, "核对规则", self.target_rules, "Link", "targets", True)
        text(control, self.rules, "Muted", "left", "x", wraplength=580)
        ttk.Separator(self.body).pack(fill="x", pady=5)
        text(self.body, self.baseline, "Accent", wraplength=804)
        head = line(self.body, style="Bar", pad=(10, 6), space=1)
        head.columnconfigure((0, 1, 2), weight=1, uniform="exit")
        for i, label in enumerate(("出口与回显站", "① 独立对照 IP", "② 当前组合实测 IP")):
            ttk.Label(head, text=label, style="Bar.TLabel").grid(row=0, column=i, sticky="w")
        ttk.Style(self).configure("IP.TEntry", padding=(4, 1))
        for tag, domain in policy.TARGETS.items():
            row = line(self.body, pad=(10, 1), space=2)
            row.columnconfigure((0, 1, 2), weight=1, uniform="exit")
            ttk.Label(row, text=TAGS[tag] + "  ·  " + domain, style="Body.TLabel").grid(
                row=0, column=0, sticky="w"
            )
            for i, field in enumerate(self.values, 1):
                cell = ttk.Frame(row)
                cell.grid(row=0, column=i, sticky="ew")
                ip = ttk.Entry(
                    cell,
                    textvariable=self.ips[field][tag],
                    width=16,
                    state="readonly",
                    style="IP.TEntry",
                    font="TkTextFont",
                    exportselection=False,
                )
                ip.pack(side="left", padx=(0, 8))
                ip.bind("<ButtonRelease-1>", lambda e: e.widget.selection_range(0, tk.END))
                text(cell, self.values[field][tag], "Strong", "left")
        ttk.Separator(self.body).pack(fill="x", pady=6)
        self.result = text(self.body, self.summary, "Accent", wraplength=802)
        text(self.body, self.detail, "Body", wraplength=802)
        text(
            self.body,
            "仅点击联网按钮时访问这两站。点选 IP 后按 Ctrl+C 可复制。脱敏结果不含 IP，分享截图前请遮挡。",
            "Muted",
            wraplength=803,
        )
        self.start_btn = button(self.actions, "联网建立对照", lambda: self.run("establish"), key="baseline")
        self.actions.children["cancel"].configure(text="关闭")
        self.present("联网比较当前组合", lambda: self.run("compare"))
        self.run("inspect")
        self.tick()

    def destroy(self):
        if self.app.busy:
            return
        if self.timer:
            self.app.root.after_cancel(self.timer)
            self.timer = None
        super().destroy()
        # Results live on app.validation. Closed widgets must not leave Tk finalizers to a worker.
        self.values.clear()
        self.ips.clear()
        self.selection = self.activity = self.loading = self.rules = None
        self.baseline = self.summary = self.detail = self.tun = None

    def changed(self):
        if self.app.busy:
            return
        selected = self.selection.get()
        if selected == self.app.pick.get():
            return
        self.app.pick.set(selected)
        self.app.change_target()
        self.state_info = None
        self.run("inspect")

    def model(self):
        app = self.app
        mid = app.mode_choices[self.selection.get()]
        if app.validation.get("mid") != mid:
            if app.validation:
                invalidate(app, "组合已切换。请为新组合重新建立对照。")
            app.validation = dict(
                mid=mid,
                version=app.draft.base,
                sample=statuses("待建立"),
                comparison=statuses("未请求"),
                measured={},
                code="unknown",
                outcome="未比较",
                summary=app.validation_note or IDLE,
                detail="",
            )
        return app.validation

    def tick(self):
        if not self.app.busy and expire(self.app):
            self.render()
        else:
            self.clock()
        # App.close cancels remaining timers through the root, so it must own the Tcl command.
        self.timer = self.app.root.after(1000, self.tick)

    def clock(self):
        ref = self.app.reference
        if ref and ref.remaining() > 0:
            m, s = divmod(math.ceil(ref.remaining()), 60)
            name = self.app.p["modes"][ref.mid]["name"]
            self.baseline.set(f"对照已建立  ·  所属组合「{name}」  ·  剩余 {m:02d}:{s:02d}")
        else:
            self.baseline.set("尚无有效对照　·　按组合及生成版本隔离，有效期 30 分钟")

    def display_local(self, info):
        self.state_info = info
        state = self.model()
        state["code"] = info["code"]
        self.activity.set(
            f"v2rayN 活动项　{info['kind']} · {info['active']}　　目标自定义配置 · {info['target']}"
        )
        self.tun.set("TUN 已启用" if info["tun"] else "TUN 未开启 · 无需开启")
        self.loading.set(info["detail"])
        if info["rules_ok"]:
            self.rules.set("两条检测规则已就绪，无需再添加。")
            self.rule_btn.configure(text="规则已就绪")
        elif info["missing"]:
            self.rules.set("缺少检测规则。仅比较组合需要，独立建立对照不需要。")
            self.rule_btn.configure(text=f"补充 {len(info['missing'])} 条规则")
        else:
            self.rules.set("已有检测域名。请核对出口并将两条无限制的检测规则置顶。")
            self.rule_btn.configure(text="查看已有规则")
        if info["code"] != "ready" or not info["rules_ok"]:
            state["measured"].clear()
        if info["code"] == "config" and self.app.reference:
            self.app.reference = None
            self.app.tests = {}
            state.update(
                sample=statuses("已失效"),
                comparison=statuses("待重新比较"),
                outcome="未完成",
                summary="本机配置无法核实，旧对照已失效。请按上方提示处理后重新建立对照。",
                detail="",
            )
        elif info["code"] != "ready" or not info["rules_ok"]:
            if state["outcome"] in ("通过", "不一致"):
                state.update(
                    comparison=statuses("待重新比较"),
                    outcome="未比较",
                    summary="当前加载或规则已变化，请核对后重新比较。",
                    detail="",
                )
                self.app.tests = {}
        self.app.loaded = {info["mid"]: "已匹配" if info["code"] == "ready" else "未匹配"}

    def next_step(self):
        info = self.state_info
        if not info or not self.app.reference:
            return ""
        if not info["rules_ok"]:
            return "请先核对上方检测规则。更改后保存并更新、手动重载，再为新版本建立对照。"
        if info["code"] != "ready":
            return "请按上方提示处理，完成后点「重新核对加载」。本次不会通过其他线路发出比较请求。"
        return "下一步点「联网比较当前组合」。"

    def controls(self):
        busy = self.app.busy
        info = self.state_info
        enable(self.local_btn, not busy)
        enable(self.picker, not busy)
        enable(self.actions.children["cancel"], not busy)
        enable(self.rule_btn, not busy and info and not info["rules_ok"])
        enable(self.start_btn, not busy and info and info["code"] != "config")
        enable(
            self.accept,
            not busy
            and info
            and info["code"] == "ready"
            and info["rules_ok"]
            and self.app.reference
            and self.app.reference.remaining() > 0,
        )

    def show_stages(self):
        state = self.model()
        ref = self.app.reference
        for key, results in self.values.items():
            addresses = (ref.values if key == "sample" else state["measured"]) if ref else {}
            for tag, var in results.items():
                var.set(state[key][tag])
                self.ips[key][tag].set(str(addresses.get(tag, "")))

    def render(self):
        app = self.app
        state = self.model()
        self.clock()
        self.show_stages()
        self.controls()
        self.summary.set(state["summary"])
        self.detail.set(state["detail"] or self.next_step())
        self.result.configure(
            style="Warning.TLabel" if state["outcome"] in ("未完成", "不一致") else "Accent.TLabel"
        )
        lines = [
            self.summary.get(),
            self.activity.get(),
            self.loading.get(),
            self.baseline.get().split("  ·  剩余")[0],
        ]
        for tag in policy.EXITS:
            parts = [TAGS[tag]]
            for key, label in (("sample", "对照"), ("comparison", "实测")):
                ip = self.ips[key][tag].get()
                status = state[key][tag]
                parts.append(f"{label} {ip}（{status}）" if ip else status)
            lines.append("　·　".join(parts))
        lines.append(self.detail.get())
        app.log_text("\n".join(filter(None, lines)))
        app.notice(self.summary.get())
        app.paint_home()

    def target_rules(self):
        if not self.state_info or self.state_info["rules_ok"]:
            return
        missing = self.state_info["missing"]
        if not missing:
            self.destroy()
            self.app.tabs.select(2)
            return

        def add():
            draft = deepcopy(self.app.p)
            for tag in reversed(missing):
                row = dict(
                    enabled=True,
                    ruleType=1,
                    remarks="出口检测 " + editor.EXITS[tag],
                    outboundTag=tag,
                    domain=["full:" + policy.TARGETS[tag]],
                )
                editor.edit_rule(draft, row, kind="手动添加的出口检测", index=0)
            self.app.commit(
                draft, "仅添加了缺少的本地检测规则。核对优先级，保存更新后手动重载，再建立对照。"
            )
            self.destroy()
            self.app.tabs.select(2)

        confirm(
            self,
            "确认补充检测规则",
            "仅在本工具置顶缺少的域名。它们优先于阻断和直连，不改原规则集。\n"
            + "\n".join(policy.TARGETS[k] + " → " + TAGS[k] for k in missing),
            "确认添加",
            add,
            True,
        )

    def run(self, stage):
        app = self.app
        require(not app.busy, "请等当前检查完成")
        if expire(app) and stage == "compare":
            self.render()
            return
        state = self.model()
        mid = state["mid"]
        ref = app.reference
        if stage != "inspect":
            state.update(comparison=statuses("未请求"), measured={}, outcome="未比较", detail="")
            app.log_text("正在重新验证出口…")
            app.tests = {}
        if stage == "establish":
            app.reference = None
            state["sample"] = statuses("等待取样")
        app.busy = True
        self.controls()
        self.clock()
        self.show_stages()
        self.summary.set(
            {
                "inspect": "正在本机核对，不请求公网…",
                "establish": "正在独立建立两条线路的对照…",
                "compare": "正在核对加载状态和检测规则…",
            }[stage]
        )
        self.detail.set("请保留当前选择，等待结果。")
        updates = queue.SimpleQueue()

        def progress(tag, message):
            updates.put(("sample" if stage == "establish" else "comparison", tag, message))

        def on_ip(tag, ip):
            updates.put(("measured", tag, ip))

        def work():
            app.draft._check()
            local = verify.inspect_mode(app.folder, mid)
            updates.put(("local", None, local))
            if stage == "establish":
                require(local["code"] != "config", local["detail"])
                return verify.establish(app.folder, mid, progress)
            if stage == "compare":
                require(local["code"] == "ready", local["detail"])
                require(local["rules_ok"], "请先核对检测规则，未发送比较请求")
                return verify.compare(app.folder, mid, ref, progress, on_ip=on_ip)

        job = app.pool.submit(work)

        def finish():
            ready = job.done()
            while not updates.empty():
                key, tag, value = updates.get()
                if key == "local":
                    self.display_local(value)
                elif key == "measured":
                    state["measured"][tag] = value
                    self.ips["comparison"][tag].set(str(value))
                else:
                    state[key][tag] = value
                    self.values[key][tag].set(value)
                    self.summary.set(TAGS[tag] + " · " + value)
            if not ready:
                self.after(70, finish)
                return
            app.busy = False
            try:
                value = job.result()
                if stage == "establish":
                    app.reference = value
                    state["summary"] = "已为当前组合建立两个可区分的出口对照。"
                elif stage == "compare":
                    ok = set(value.values()) == {"与对照一致"}
                    state["summary"] = OK if ok else "有出口不符合预期，请核实节点归属和规则。"
                    state["detail"] = (
                        "本次核对完成。此结果不验证全机防漏、协议或端口跳跃。"
                        if ok
                        else "不要据此切换线路。请核对分流规则和节点归属，再重新取样。"
                    )
                    state["outcome"] = "通过" if ok else "不一致"
                    app.tests[mid] = "符合预期" if ok else "不一致"
                elif state["outcome"] == "未完成":
                    state.update(summary="已重新核对本机状态。", detail="", outcome="未比较")
            except Exception as exc:
                state["outcome"] = "未完成"
                state["summary"] = {
                    "inspect": "本机核对未完成",
                    "establish": "建立对照未完成",
                    "compare": "比较未完成",
                }[stage]
                state["detail"] = reason(exc)
                for tag in policy.EXITS:
                    if state["sample"][tag] == "等待取样":
                        state["sample"][tag] = "未取样"
                if stage == "inspect":
                    app.tests = {}
                    state["comparison"] = statuses("待重新核对")
                if stage == "compare":
                    app.tests[mid] = "未完成"
                if isinstance(exc, verify.Gate) or stage == "inspect" or not self.state_info:
                    state["code"] = getattr(exc, "code", "unknown")
                    self.state_info = None
                    self.loading.set("请检查当前节点和本机配置，再点「重新核对加载」。")
                    app.loaded = {}
                if (
                    isinstance(exc, Refused)
                    and not isinstance(exc, verify.Gate)
                    and ("版本" in str(exc) or "过 30 分钟" in str(exc) or "另一窗口" in str(exc))
                ):
                    app.reference = None
                    state["sample"] = statuses("已失效")
                if not app.reference or stage == "inspect" or isinstance(exc, verify.Gate):
                    state["measured"].clear()
            self.render()

        self.after(70, finish)
