"""Persistent, explicit Windows egress checks. Only the two network buttons may start requests."""

import math
import queue
import re
import tkinter as tk
from tkinter import ttk

import books
import egress
import editor
import policy
import publish
import verify_windows as verify
from common import Refused, reason, require
from widgets import Dialog, button, combo, enable, line, text

OK = "两个出口均符合各自预期"
REASONS = {
    "ordinary": "未选用",
    "other": "未选用",
    "outdated": "文件待更新",
    "process": "进程未确认",
    "reload": "已选中，待重载",
    "drift": "绑定异常",
    "wrong_copy": "活动文件不符",
    "missing": "未找到副本",
    "unverified": "归属未确认",
    "ambiguous": "多个候选待核对",
    "unknown": "活动项未确认",
    "config": "本机核对失败",
    "ready": "正在使用，配置一致",
}

IDLE = "请先建立独立对照。可保持普通节点活动，无需开启 TUN。"
TAGS = {"LC": "莱卡云", "HOME": "家宽"}


def supported(project, mid):
    mode = project["modes"].get(mid)
    return bool(mode and egress.legacy_pair(books.for_mode(project, mid), mode))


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


def observe_activity(app, code, runtime, checked, rules_ok=True):
    """Keep a comparison only while its mode, version and actual listener still match."""
    state = app.validation
    changed = code != "ready" or not rules_ok or not runtime or state.get("runtime") != runtime
    state.update(code=code, runtime=runtime, checkedUTC=checked)
    if changed:
        if state["outcome"] in ("通过", "不一致") or state["measured"]:
            state.update(
                comparison=statuses("待重新比较"),
                measured={},
                outcome="未比较",
                summary="加载、进程或规则已变化，请核对后重新比较。",
                detail="",
            )
        state.pop("comparedUTC", None)
        app.tests.pop(state["mid"], None)


def _stamp(value):
    return isinstance(value, str) and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?\+00:00", value
    )


def redacted(app):
    # Never copy labels, paths, observations, exceptions or addresses. No I/O on export.
    data, source = app.validation, app.report
    if data and data.get("checkedUTC") != source.get("checkedUTC"):
        source = {}
    result = {key: source[key] for key in ("schema", "tun", "strictRequested", "draft") if key in source}
    for key, value in (
        ("generatedUTC", source.get("generatedUTC")),
        ("checkedUTC", (data or source).get("checkedUTC")),
    ):
        if _stamp(value):
            result[key] = value
    result["steps"] = {k: ("通过" if v == "通过" else "未通过") for k, v in source.get("steps", {}).items()}
    result["modes"] = []
    for row in source.get("modes", []):
        safe = {key: row[key] for key in ("number", "copies", "managed", "loaded", "code") if key in row}
        result["modes"].append(dict(safe, egress="未验证"))
    if app.error:
        result["lastError"] = "上一步未完成，请在本机查看原因"
    result["network"] = "未执行"
    if data:
        target = sorted(app.draft.saved["modes"]).index(data["mid"]) + 1
        code = data["code"]
        ref = app.reference
        valid = bool(
            ref
            and ref.remaining() > 0
            and ref.mid == data["mid"]
            and ref.version == data["version"] == app.draft.base
        )
        row = next((r for r in result["modes"] if r["number"] == target), None)
        if row is None:
            row = dict(number=target)
            result["modes"].append(row)
        outcome = data["outcome"]
        comparison = data["comparison"]
        if outcome in ("通过", "不一致") and not (valid and code == "ready" and data.get("runtime")):
            outcome, comparison = "未比较", statuses("待重新比较")
        row.update(
            code=code,
            loaded=code == "ready",
            egress={"通过": "符合预期", "不一致": "不一致", "未完成": "未完成"}.get(outcome, "未验证"),
        )
        result["network"] = dict(
            target=target,
            activity=code,
            baseline="有效" if valid else "未建立或无效",
            reference=data["sample"],
            comparison=comparison,
            result=outcome,
        )
        if outcome in ("通过", "不一致") and _stamp(data.get("comparedUTC")):
            result["network"]["comparedUTC"] = data["comparedUTC"]
    return result


class Panel(Dialog):
    def __init__(self, app):
        self.app = app
        app.draft._check()
        require(
            supported(app.draft.project, app.mode_choices.get(app.pick.get())),
            "当前组合未核验。本版联网对照仅支持原双出口。",
        )
        ready = [
            name
            for name, mid in app.mode_choices.items()
            if app.draft.generated(mid) and supported(app.draft.saved, mid)
        ]
        self.tags = {k: app.draft.saved.get("exits", {}).get(k, v) for k, v in TAGS.items()}
        require(app.pick.get() in ready, "请先保存生成所选组合，再进行出口验证")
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
        self.picker = combo(row, self.selection, ready, 21, "target_mode", self.changed)
        self.local_btn = button(row, "重新核对加载", lambda: self.run("inspect"), key="recheck")
        self.tun = tk.StringVar()
        text(row, self.tun, "Muted", "right")
        text(self.body, self.activity, "Strong", wraplength=805)
        text(self.body, self.loading, "Body", wraplength=804)
        control = line(self.body, space=3)
        self.rule_btn = button(control, "核对规则", self.target_rules, "Link", "targets", True)
        self.rule_note = text(control, self.rules, "Muted", "left", "x", wraplength=640)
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
            ttk.Label(row, text=self.tags[tag] + "　" + domain, style="Body.TLabel").grid(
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
            self.baseline.set(f"对照已建立。所属组合「{name}」。剩余 {m:02d}:{s:02d}")
        else:
            self.baseline.set("尚无有效对照。按组合及生成版本隔离，有效期 30 分钟")

    def display_local(self, info):
        self.state_info = info
        state = self.model()
        stamp = publish.now()
        observe_activity(self.app, info["code"], info["runtime"], stamp, info["rules_ok"])
        self.app.local_status(info, stamp, {info["mid"]: info["code"]})
        self.activity.set(
            f"v2rayN 当前选中　{info['kind']}「{info['active']}」　核对目标「{info['target']}」"
        )
        self.tun.set("TUN 已启用" if info["tun"] else "TUN 未开启，无需开启")
        self.loading.set(
            REASONS.get(info["code"], "未核对")
            + "。"
            + ("已核对运行文件和监听进程。" if info["code"] == "ready" else info["detail"])
        )
        self.rule_note.configure(style="Muted.TLabel" if info["rules_ok"] else "Warning.TLabel")
        if info["rules_ok"]:
            self.rules.set("两条检测规则已就绪，无需再添加。")
            self.rule_btn.configure(text="规则已就绪")
        else:
            checks = editor.probe_checks(
                books.for_mode(self.app.draft.saved, info["mid"]), info["rule_positions"]
            )
            labels = []
            for tag, check in checks.items():
                row = f"第 {check['number']} 条" if check["number"] else ""
                labels.append(self.tags[tag] + row + check["reason"].split("、")[0])
            self.rules.set("暂不能比较　" + "。".join(labels))
            self.rule_btn.configure(text="预览修复")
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
        self.app.loaded = {info["mid"]: "已匹配" if info["code"] == "ready" else "未匹配"}

    def next_step(self):
        info = self.state_info
        if not info:
            return ""
        if not self.app.reference:
            return "" if info["rules_ok"] else "建议先点「预览修复」核对规则，避免更新后重复取样。"
        if not info["rules_ok"]:
            return "点「预览修复」核对规则。修改后保存并更新，在 v2rayN 重启服务，再重新建立对照。"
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
            self.baseline.get().split("。剩余")[0],
        ]
        for tag in policy.EXITS:
            parts = [self.tags[tag]]
            for key, label in (("sample", "对照"), ("comparison", "实测")):
                ip = self.ips[key][tag].get()
                status = state[key][tag]
                parts.append(f"{label} {ip}（{status}）" if ip else status)
            lines.append("　".join(parts))
        lines.append(self.detail.get())
        app.log_text("\n".join(filter(None, lines)))
        app.notice(self.summary.get())
        app.paint_home()

    def target_rules(self):
        info, app = self.state_info, self.app
        if app.busy or not info or info["rules_ok"]:
            return
        app.draft._check()
        require(
            info["version"] == app.draft.base and app.draft.generated(info["mid"]),
            "配置已变化，请重新核对加载",
        )
        sid = app.draft.saved["modes"][info["mid"]]["rule_set"]
        selected_view = books.view(app.draft.project, sid)
        checks = editor.probe_checks(selected_view, info["rule_positions"])
        draft, selected = editor.probe_draft(selected_view, checks, info["rule_inbounds"])
        numbers = sorted({n for check in checks.values() for n in check["matches"]})
        original = [selected_view["rule_ids"][n - 1] for n in numbers]
        preview = Dialog(self, "修复检测规则", "repair_rules", 690)
        text(
            preview.body,
            "当前组合需要两条独立的检测规则，排在有效分流规则的最前面。",
            "Body",
            wraplength=640,
        )
        actions = {"reuse": "复用并置顶", "keep": "沿用原规则", "add": "新增一条专用规则并置顶"}
        for tag, check in checks.items():
            title = line(preview.body, style="Bar", pad=(10, 6))
            text(title, self.tags[tag] + "　" + policy.TARGETS[tag], "Bar", "left")
            text(title, actions[check["action"]], "Bar", "right")
            row = f"第 {check['number']} 条" if check["number"] else ""
            other = len(check["matches"]) - 1
            suffix = f"。另有 {other} 条含此域名，保持原样" if other > 0 else ""
            text(preview.body, row + check["reason"] + suffix, "Body", wraplength=640)
        ttk.Separator(preview.body).pack(fill="x", pady=8)
        text(
            preview.body,
            f"仅修改「{app.draft.labels()[sid]}」，共 {len(books.refs(app.draft.project, sid))} 个组合引用。两个域名将优先于已有直连和阻断规则。",
            "Warning",
            wraplength=640,
        )
        text(
            preview.body,
            "本次只改本地草稿，可撤销。核对后点「保存并更新」，勾选目标组合。在 v2rayN 重启服务后，回到这里重新建立对照。",
            "Muted",
            wraplength=640,
        )

        def show_rows(ids):
            preview.destroy()
            self.destroy()
            app.tabs.select(2)
            app.book.choose(sid, info["mid"])
            app.book.refresh(ids)
            if ids:
                app.book.tree.see(ids[0])

        def apply():
            app.draft.select(sid)
            app.commit(
                draft,
                "检测规则已写入草稿，可撤销。核对后点「保存并更新」，再到 v2rayN 重启服务，重新建立对照。",
                rule_ids=selected,
            )
            app.book.last = original
            show_rows(selected)

        if original:
            button(preview.actions, "仅查看原规则", lambda: show_rows(original), key="locate")
        preview.present("应用到草稿", apply)

    def run(self, stage):
        app = self.app
        require(not app.busy, "请等当前检查完成")
        if expire(app) and stage == "compare":
            self.render()
            return
        state = self.model()
        mid = state["mid"]
        # A panel observation supersedes the last all-mode report, even if this check fails.
        app.report = {}
        ref = app.reference
        if stage != "inspect":
            state.pop("comparedUTC", None)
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
                return verify.compare(
                    app.folder, mid, ref, progress, on_ip=on_ip, expected_runtime=local["runtime"]
                )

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
                    self.summary.set(self.tags[tag] + "　" + value)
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
                    state["comparedUTC"] = publish.now()
                    app.recheck.discard(mid)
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
                    state.update(
                        code=getattr(exc, "code", "unknown"), runtime=None, checkedUTC=publish.now()
                    )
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
