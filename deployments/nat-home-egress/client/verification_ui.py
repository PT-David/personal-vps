"""Persistent, explicit Windows egress checks. Only the two network buttons may start requests."""

import math
import queue
import re
import threading
import tkinter as tk
from tkinter import ttk

import books
import egress
import editor
import probes
import probe_ui
import publish
import sampling
import verify_windows as verify
from common import Refused, reason, require
from widgets import Dialog, button, combo, enable, grid, line, sync, text

OK = "两个出口均符合各自预期"
REASONS = {
    "ordinary": "未选用",
    "other": "未选用",
    "outdated": "文件待更新",
    "deferred": "TUN 待核对",
    "process": "进程未确认",
    "transition": "切换待核对",
    "reload": "已选中，待重载",
    "drift": "绑定异常",
    "wrong_copy": "活动文件不符",
    "missing": "未找到副本",
    "unverified": "归属未确认",
    "ambiguous": "多个候选待核对",
    "unknown": "活动项未确认",
    "config": "本机核对失败",
    "source": "已加载，来源有变",
    "ready": "正在使用，配置一致",
}

IDLE = "独立取样前请回普通版、关闭 TUN 并从托盘退出 v2rayN。"
TAGS = {"LC": "莱卡云", "HOME": "家宽"}


def supported(project, mid):
    mode = project["modes"].get(mid)
    if not mode:
        return False
    view = books.for_mode(project, mid)
    return bool(egress.required(view) and not egress.missing(view, mode))


def statuses(label, tags):
    return {k: label for k in tags}


def verdict(app, mid):
    state = app.validation
    project = app.draft.saved
    mode = app.draft.project["modes"].get(mid)
    if (
        state
        and state.get("mid") == mid
        and state.get("version") == app.draft.base
        and app.draft.generated(mid)
    ):
        if (
            state.get("runtime")
            and state.get("code") == "ready"
            and app.reference
            and app.reference.remaining() > 0
            and app.reference.targets == probes.targets(books.for_mode(project, mid))
            and app.codes.get(mid) == "ready"
        ):
            label = app.tests.get(mid)
            if label and (label != "符合预期" or state.get("outcome") == "通过"):
                return label
    if mid in app.recheck:
        return "需重验"
    return (
        "待验证" if mode and egress.legacy_pair(books.for_mode(app.draft.project, mid), mode) else "未核验"
    )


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


def guard(app, panel=None):
    """Retire a visible comparison when local evidence changes. Never initiate a new sample."""
    state = app.validation
    if (
        app.busy
        or getattr(app, "checking_result", False)
        or not state.get("comparedUTC")
        or not state.get("runtime")
        or not app.reference
    ):
        return
    ref = app.reference
    checked = state["comparedUTC"]
    app.checking_result = True
    job = app.pool.submit(verify.unchanged, app.folder, state["mid"], state["version"], state["runtime"])

    def finish():
        if not job.done():
            app.root.after(160, finish)
            return
        app.checking_result = False
        if (
            app.busy
            or app.validation is not state
            or ref is not app.reference
            or state.get("comparedUTC") != checked
            or job.result()
        ):
            return
        # A new panel may have replaced the old one while the worker was running.
        waiting = app.root.children.get("network")
        if waiting is not None and waiting is not panel:
            return
        notice = "活动项、来源或加载状态已变，旧实测已失效。请重新核对加载并建立对照。"
        app.clear_loading()
        app.report = {}
        app.recheck.add(state["mid"])
        invalidate(app, notice)
        app.notice(notice)
        if waiting is not None:
            waiting.state_info = None
            waiting.activity.set("活动项待重新核对")
            waiting.loading.set("请点「重新核对加载」。")
            waiting.rules.set("")
            waiting.render()

    app.root.after(160, finish)


def observe_activity(app, code, runtime, checked, rules_ok=True):
    """Keep a comparison only while its mode, version and actual listener still match."""
    state = app.validation
    changed = code != "ready" or not rules_ok or not runtime or state.get("runtime") != runtime
    state.update(code=code, runtime=runtime, checkedUTC=checked)
    if changed:
        if (
            state["outcome"] in ("通过", "不一致", "部分完成", "无法区分")
            or state["measured"]
            or state.get("comparedUTC")
        ):
            state.update(
                comparison=statuses("待重新比较", state["sample"]),
                measured={},
                outcome="未比较",
                summary="加载、进程或规则已变化，请核对后重新比较。",
                detail="",
            )
        if code in ("source", "config"):
            app.reference = None
            state.update(
                sample=statuses("已失效", state["sample"]),
                comparison=statuses("待重新核对", state["sample"]),
                measured={},
                outcome="未完成",
                summary="所用来源或配置已变化，旧对照已失效。",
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
    if source.get("inboundCheck"):
        result["inboundCheck"] = source["inboundCheck"]
    if source.get("hy2Sources"):
        result["hy2Sources"] = source["hy2Sources"]
    if getattr(app, "hy2_checked", None):
        result["lastHy2Check"] = [item.safe() for item in app.hy2_checked]
    if source.get("sourceChanges"):
        result["sourceChanges"] = source["sourceChanges"]
    for row in source.get("modes", []):
        safe = {
            key: row[key]
            for key in ("number", "copies", "managed", "loaded", "code", "sourceChanged")
            if key in row
        }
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
        if outcome in ("通过", "不一致", "部分完成", "无法区分") and not (
            valid and code == "ready" and data.get("runtime")
        ):
            outcome, comparison = "未比较", statuses("待重新比较", data["sample"])
        row.update(
            code=code,
            loaded=code in ("ready", "source"),
            egress={"通过": "符合预期", "不一致": "不一致", "未完成": "未完成"}.get(outcome, "未验证"),
        )
        result["network"] = dict(
            target=target,
            activity=code,
            baseline="有效" if valid else "未建立或无效",
            reference={str(i): v for i, v in enumerate(data["sample"].values(), 1)},
            comparisonPath="本机主 mixed",
            tunTraffic="未核实",
            comparison={str(i): comparison[k] for i, k in enumerate(data["sample"], 1)},
            result=outcome,
        )
        if outcome in ("通过", "不一致", "部分完成", "无法区分") and _stamp(data.get("comparedUTC")):
            result["network"]["comparedUTC"] = data["comparedUTC"]
    return result


class Panel(Dialog):
    def __init__(self, app):
        self.app = app
        app.draft._check()
        require(
            supported(app.draft.project, app.mode_choices.get(app.pick.get())),
            "所选组合缺少可核验的代理出口。请先核对规则和线路。",
        )
        ready = [
            name
            for name, mid in app.mode_choices.items()
            if app.draft.generated(mid) and supported(app.draft.saved, mid)
        ]
        self.tags, self.targets = {}, {}
        require(app.pick.get() in ready, "请先保存生成所选组合，再进行出口验证")
        expire(app)
        super().__init__(app.root, "出口核验", "network", 934, 600)
        self.minsize(820, 526)
        self.timer = None
        self.cancel_sample = None
        self.ticks = 0
        self.state_info = None
        self.selection = tk.StringVar(value=app.pick.get())
        self.activity = tk.StringVar(value="正在读取 v2rayN 的活动记录…")
        self.loading = tk.StringVar()
        self.rules = tk.StringVar()
        self.baseline = tk.StringVar()
        self.summary = tk.StringVar()
        self.detail = tk.StringVar()
        self.values = {}
        self.ips = {}
        row = line(self.body)
        text(row, "目标组合", "Strong", "left")
        self.picker = combo(row, self.selection, ready, 21, "target_mode", self.changed)
        self.local_btn = button(row, "重新核对加载", lambda: self.run("inspect"), key="recheck")
        self.tun = tk.StringVar()
        text(row, self.tun, "Muted", "right")
        text(self.body, self.activity, "Strong", wraplength=805)
        text(self.body, self.loading, "Body", wraplength=804)
        control = line(self.body, space=3)
        self.source_btn = button(control, "查看哪些节点变了", self.sources, "Action", "sources", True)
        self.source_btn.pack_forget()
        self.rule_btn = button(control, "核对规则", self.target_rules, "Action", "targets", True)
        self.rule_note = text(control, self.rules, "Muted", "left", "x", wraplength=640)
        ttk.Separator(self.body).pack(fill="x", pady=2)
        text(self.body, self.baseline, "Accent", wraplength=804)
        foot = line(self.body, side="bottom", space=(6, 1))
        self.result = text(foot, self.summary, "Accent", wraplength=812)
        text(foot, self.detail, "Body", wraplength=812)
        text(
            foot,
            "点出口查看关联规则。点 IP 后 Ctrl+C 复制，分享截图前请遮挡。只有点击联网按钮才访问检测站。",
            "Muted",
            wraplength=818,
        )
        self.rows = probe_ui.Rows(self)
        self.bind_rows()
        self.history_btn = button(
            self.actions, "本次记录", lambda: probe_ui.history(self), "Link", "records"
        )
        self.start_btn = button(self.actions, "联网建立对照", lambda: self.run("establish"), key="baseline")
        self.actions.children["cancel"].configure(text="关闭")
        self.present("联网比较当前组合", lambda: self.run("compare"))
        self.run("inspect")
        self.tick()

    def bind_rows(self):
        app = self.app
        mid = app.mode_choices[self.selection.get()]
        before = len(self.targets)
        self.targets = probes.targets(books.for_mode(app.draft.saved, mid))
        if len(self.targets) != before:
            self.height = 456 + 62 * min(len(self.targets), 6)
            if before:
                self.fit()
        self.tags = {k: app.draft.saved.get("exits", {}).get(k, TAGS.get(k, k)) for k in self.targets}
        self.rows.configure(self.targets, self.tags, app.draft.saved["modes"][mid])

    def destroy(self):
        if self.app.busy:
            if self.cancel_sample is not None:
                self.cancel_sample.set()
                self.summary.set("正在取消取样并清理临时核心…")
                self.controls()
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
        self.bind_rows()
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
                sample=statuses("待建立", self.targets),
                comparison=statuses("未请求", self.targets),
                measured={},
                code="unknown",
                outcome="未比较",
                summary=app.validation_note or IDLE,
                detail="",
            )
        return app.validation

    def tick(self):
        self.ticks += 1
        if self.ticks % 5 == 0:
            guard(self.app, self)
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
        self.model()
        stamp = publish.now()
        observe_activity(self.app, info["code"], info["runtime"], stamp, bool(info["rule_positions"]))
        self.app.local_status(info, stamp, {info["mid"]: info["code"]})
        name = self.app.draft.saved["modes"][info["mid"]]["name"]
        suffix = f"（组合「{name}」）" if name != info["target"] else ""
        self.activity.set(
            f"v2rayN 当前选中　{self.app.active_summary}　核对目标「{info['target']}」{suffix}"
        )
        warning = info.get("switch", {}).get("label")
        self.tun.set(warning or "本机 mixed，无需开启 TUN")
        self.loading.set(
            REASONS.get(info["code"], "未核对")
            + "。"
            + ("已核对运行文件和监听进程。" if info["code"] == "ready" else info["detail"])
        )
        self.rule_note.configure(style="Muted.TLabel" if info["rules_ok"] else "Warning.TLabel")
        ready = info["rule_positions"]
        count = len(self.targets)
        self.source_btn.pack_forget()
        self.rule_btn.pack_forget()
        if info.get("source_changed"):
            self.source_btn.pack(side="right")
        if info["protected"] and not ready and not self.repairable():
            rows = info["guardRows"][info["protected"][0]]
            self.rules.set(f"可比较 0/{count}　" + verify.guard_reason(rows))
            if self.app.validation["summary"] == IDLE:
                self.app.validation["summary"] = "仅可独立取样，保留原生 TUN 防护"
        elif info["rules_ok"]:
            self.rules.set(f"{count} 个出口的检测规则就绪，仅请求下表 HTTPS 回显站")
            self.rule_btn.configure(text="规则已就绪")
        else:
            labels = []
            view = books.for_mode(self.app.draft.saved, info["mid"])
            checks = editor.probe_checks(view, ready, self.targets)
            destinations = egress.labels(view, True)
            for tag in self.targets:
                if tag in ready:
                    continue
                if not self.targets[tag]:
                    msg = "未分配检测站"
                elif tag in info["protected"]:
                    msg = verify.guard_reason(info["guardRows"][tag])
                else:
                    check = checks[tag]
                    row = f"第 {check['number']} 条" if check["number"] else ""
                    if conflict := info["conflicts"].get(tag):
                        number, other = conflict
                        earlier = f"第 {number} 条可能先走" + probe_ui.compact(destinations[other], 88)
                        msg = (row + " 之前，" if row and number < check["number"] else "") + earlier
                        if row and number == check["number"]:
                            msg = row + " " + check["reason"].split("、")[0]
                    else:
                        msg = (row + " " + check["reason"].split("、")[0]).strip()
                labels.append(probe_ui.compact(self.tags[tag], 104) + " " + msg)
            self.rules.set(
                f"可比较 {len(ready)}/{count}　" + "。".join(labels[:2]) + ("…" if len(labels) > 2 else "")
            )
            self.rule_btn.configure(text="预览修复")
            if self.repairable() and info["code"] not in ("source", "config"):
                self.rule_btn.pack(side="right")
        if info["code"] in ("source", "config"):
            self.app.reference = None
            self.app.tests = {}
        self.app.loaded = {info["mid"]: "已匹配" if info["code"] in ("ready", "source") else "未匹配"}

    def eligible(self):
        ref = self.app.reference
        return (
            self.state_info["rule_positions"].keys() & ref.values.keys()
            if ref and self.state_info
            else set()
        )

    def repairable(self):
        info = self.state_info
        return bool(
            info
            and any(
                domain and tag not in info["rule_positions"] and tag not in info["protected"]
                for tag, domain in self.targets.items()
            )
        )

    def next_step(self):
        info = self.state_info
        if not info:
            return ""
        if info["code"] == "transition":
            return "暂停请求，请到「组合详情 → 切换检查」核实当前状态。"
        if info["code"] in ("source", "config"):
            return "先核实当前组合的来源和设置，再重新建立对照。"
        if info["protected"] and not info["rule_positions"]:
            return verify.NO_PROOF + "。独立取样需先回普通版、关 TUN 并从托盘退出 v2rayN。"
        if not self.app.reference:
            return "仅建立对照需退出客户端。取样结束后重开、重载目标普通版，再点「重新核对加载」。"
        if info["code"] != "ready":
            return "请重开 v2rayN，核实并重载目标普通版，再点「重新核对加载」。"
        if self.eligible():
            return f"将通过已核对的当前组合请求 {len(self.eligible())} 个检测站。跳过未就绪的出口。"
        if self.repairable():
            return "请先预览修复。确认后仅改草稿，保存并更新、重载后再核对。"
        return "没有可比较的出口。请核对回显站、对照和前置规则。"

    def controls(self):
        busy = self.app.busy
        info = self.state_info
        enable(self.local_btn, not busy)
        enable(self.source_btn, not busy)
        enable(self.history_btn, not busy and self.app.validation_history)
        enable(self.picker, not busy)
        cancel = self.actions.children["cancel"]
        cancel.configure(text="取消取样" if self.cancel_sample is not None else "关闭")
        enable(cancel, not busy or (self.cancel_sample is not None and not self.cancel_sample.is_set()))
        enable(self.rule_btn, not busy and self.repairable())
        enable(
            self.start_btn,
            not busy and info and info["code"] not in ("config", "source") and any(self.targets.values()),
        )
        enable(
            self.accept,
            not busy
            and info
            and info["code"] == "ready"
            and self.eligible()
            and self.app.reference.remaining() > 0,
        )

    def show_stages(self):
        state = self.model()
        ref = self.app.reference
        for key, results in self.values.items():
            addresses = (ref.values if key == "sample" else state["measured"]) if ref else {}
            for tag, var in results.items():
                status = state[key][tag]
                if key == "comparison" and status in ("未请求", verify.UNPROVEN) and self.state_info:
                    status = verify.unavailable(tag, self.state_info, ref) or "未请求"
                    # The same protected row must remain explicit in the safe export.
                    state[key][tag] = verify.UNPROVEN if status == verify.UNPROVEN else "未请求"
                var.set(status)
                self.ips[key][tag].set(str(addresses.get(tag, "")))
        self.rows.styles()

    def render(self):
        app = self.app
        state = self.model()
        self.clock()
        self.show_stages()
        self.controls()
        self.summary.set(state["summary"])
        self.detail.set(state["detail"] or self.next_step())
        self.result.configure(
            style="Strong.TLabel" if state["outcome"] not in ("通过", "未比较") else "Accent.TLabel",
            foreground=probe_ui.WARN if state["outcome"] not in ("通过", "未比较") else probe_ui.ACCENT,
        )
        lines = [
            self.summary.get(),
            self.activity.get(),
            self.loading.get(),
            self.baseline.get().split("。剩余")[0],
        ]
        for tag in self.targets:
            parts = [self.tags[tag]]
            for key, label in (("sample", "对照"), ("comparison", "实测")):
                ip = self.ips[key][tag].get()
                status = self.values[key][tag].get()
                parts.append(f"{label} {ip}（{status}）" if ip else status)
            lines.append("　".join(parts))
        lines.append(self.detail.get())
        app.log_text("\n".join(filter(None, lines)))
        app.notice(self.summary.get())
        app.paint_home()

    def sources(self):
        import source_ui

        if not self.app.busy:
            self.destroy()
            source_ui.review(self.app)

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
        checks = editor.probe_checks(
            selected_view,
            info["rule_positions"],
            {k: v for k, v in self.targets.items() if k not in info["protected"]},
        )
        draft, selected = editor.probe_draft(selected_view, checks, info["rule_inbounds"])
        numbers = sorted(
            {n for check in checks.values() for n in check["matches"]}
            | {n for n, _ in info["conflicts"].values()}
        )
        original = [selected_view["rule_ids"][n - 1] for n in numbers]
        preview = Dialog(self, "预览检测规则", "repair_rules", 865, 475)
        text(
            preview.body,
            f"仅改「{app.draft.labels()[sid]}」草稿　·　涉及 {len(books.refs(app.draft.project, sid))} 个组合",
            "Strong",
            wraplength=790,
        )
        actions = {"reuse": "复用并置顶", "keep": "保持原位", "add": "新增并置顶"}
        table = grid(
            preview.body, [("出口", 105), ("检测站", 186), ("现状与可能冲突", 303), ("确认后", 145)], "plan"
        )
        rows = []
        labels = egress.labels(selected_view, True)
        for tag, check in checks.items():
            row = f"第 {check['number']} 条" if check["number"] else ""
            conflict = info["conflicts"].get(tag)
            description = row + check["reason"]
            action = actions[check["action"]]
            if conflict:
                description = f"第 {conflict[0]} 条可能先走{labels[conflict[1]]}"
                if check["action"] == "reuse":
                    action = "置顶" + row
                elif check["number"]:
                    action = "新增，保留" + row
            rows.append(
                (tag, (self.tags[tag], check["domain"], description, action), "warn" if conflict else "")
            )
        sync(table, rows)
        text(
            preview.body,
            "仅对置顶的检测站生效，会优先于原有直连、阻断等规则。无法核对的出口保持原状。",
            "Warning",
            wraplength=780,
        )
        text(
            preview.body,
            "可撤销。确认后仍需保存并更新，在 v2rayN 重启服务后重新建立对照。",
            "Muted",
            wraplength=780,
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
            app.draft._check()
            require(
                app.draft.generated(info["mid"]) and app.draft.base == info["version"],
                "预览已变化，请重新核对",
            )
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
        expected_runtime = state.get("runtime")
        if stage != "inspect":
            state.pop("comparedUTC", None)
            state.update(
                comparison=statuses("未请求", self.targets), measured={}, outcome="未比较", detail=""
            )
            app.log_text("正在重新验证出口…")
            app.tests = {}
        cancel = self.cancel_sample = threading.Event() if stage == "establish" else None
        if stage == "establish":
            app.reference = None
            state["sample"] = statuses("等待取样", self.targets)
        app.busy = True
        self.controls()
        self.clock()
        self.show_stages()
        self.summary.set(
            {
                "inspect": "正在本机核对，不请求公网…",
                "establish": "正在按出口独立取样…",
                "compare": "正在核对加载状态和检测规则…",
            }[stage]
        )
        self.detail.set("请保持 v2rayN 退出。可随时取消取样。" if cancel else "请保留当前选择，等待结果。")
        updates = queue.SimpleQueue()

        def progress(tag, message):
            updates.put(("sample" if stage == "establish" else "comparison", tag, message))

        def on_ip(tag, ip):
            updates.put(("measured", tag, ip))

        def work():
            app.draft._check()
            local = verify.inspect_mode(app.folder, mid)
            require(
                local["version"] == state["version"] and local["targets"] == self.targets,
                "组合版本或检测目标已改变，请重新打开",
            )
            updates.put(("local", None, local))
            if stage == "establish":
                require(local["code"] not in ("config", "source"), local["detail"])
                return verify.establish(app.folder, mid, progress, cancel=cancel)
            if stage == "compare":
                require(local["code"] == "ready", local["detail"])
                if not expected_runtime or local["runtime"] != expected_runtime:
                    raise verify.Gate("reload", "核对后监听进程发生变化，请重新核对加载。未发送比较请求")
                verify.require_comparable(local)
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
            self.cancel_sample = None
            try:
                if cancel and cancel.is_set():
                    raise verify.Gate("process", sampling.CANCEL)
                value = job.result()
                app.draft._check()
                if stage == "establish":
                    app.reference = value
                    count = len(value.values)
                    state["summary"] = f"已取得 {count}/{len(self.targets)} 个独立对照"
                    if verify.repeated(value.values):
                        state["summary"] += "　·　部分对照相同，仅凭 IP 无法区分"
                    if count < len(self.targets):
                        state["summary"] += "　·　缺少对照的出口将跳过"
                elif stage == "compare":
                    summary, detail, outcome, label = self.explain(value)
                    state.update(summary=summary, detail=detail, outcome=outcome, comparedUTC=publish.now())
                    app.recheck.discard(mid)
                    app.tests[mid] = label
                    first_issue = next((k for k in self.targets if value[k] != verify.MATCH), None)
                    if first_issue:
                        self.rows.reveal(first_issue)
                elif state["outcome"] == "未完成" and state["code"] not in ("source", "config"):
                    state.update(summary="已重新核对本机状态。", detail="", outcome="未比较")
            except Exception as exc:
                state["outcome"] = "未完成"
                state["summary"] = {
                    "inspect": "本机核对未完成",
                    "establish": "建立对照未完成",
                    "compare": "比较未完成",
                }[stage]
                state["detail"] = reason(exc)
                if stage == "establish":
                    state["sample"] = statuses("已取消" if cancel.is_set() else "未建立", self.targets)
                for tag in self.targets:
                    if state["sample"][tag] == "等待取样":
                        state["sample"][tag] = "未取样"
                if stage == "inspect":
                    app.tests = {}
                    state["comparison"] = statuses("待重新核对", self.targets)
                if stage == "compare":
                    app.tests[mid] = "未完成"
                if isinstance(exc, verify.Gate) or stage == "inspect" or not self.state_info:
                    state.update(
                        code=getattr(exc, "code", "unknown"), runtime=None, checkedUTC=publish.now()
                    )
                    if stage == "establish" and self.state_info and state["code"] == "process":
                        # Retry always starts with a new inspection. Invalidate the previous listener.
                        self.state_info = dict(self.state_info, code="process", runtime=None)
                        self.loading.set("确认 v2rayN 已退出后可重新取样。比较前需重新核对加载。")
                    else:
                        self.state_info = None
                        self.loading.set("请检查当前节点和本机配置，再点「重新核对加载」。")
                    app.loaded = {}
                if (
                    isinstance(exc, Refused)
                    and not isinstance(exc, verify.Gate)
                    and ("版本" in str(exc) or "过 30 分钟" in str(exc) or "另一窗口" in str(exc))
                ):
                    app.reference = None
                    state["sample"] = statuses("已失效", self.targets)
                if isinstance(exc, verify.Gate) and exc.code in ("source", "config"):
                    app.reference = None
                    state["sample"] = statuses("已失效", self.targets)
                if not app.reference or stage == "inspect" or isinstance(exc, verify.Gate):
                    state["measured"].clear()
                if stage == "compare":
                    state["measured"].clear()
                    state["comparison"] = statuses("待重新核对", self.targets)
            probe_ui.remember(app, state, self.targets, stage)
            self.render()

        self.after(70, finish)

    def explain(self, result):
        counts = list(result.values())
        total = len(self.targets)
        matched = counts.count(verify.MATCH)
        if matched == total:
            title = OK if total == 2 else f"{total} 个出口本次观测均与对照一致"
            return title, "经本机主 mixed 比较检测站 IP，未验证 TUN 接管。", "通过", "符合预期"
        if verify.FAILED in counts or any(
            x in counts for x in (verify.NO_SAMPLE, verify.NO_STATION, verify.UNPROVEN, verify.BLOCKED)
        ):
            issues = [
                self.tags[k]
                for k in self.targets
                if result[k] not in (verify.MATCH, verify.CHANGED, verify.SAME)
            ]
            names = "、".join(probe_ui.compact(n, 125) for n in issues[:2])
            if len(issues) > 2:
                names += f" 等 {len(issues)} 个出口"
            return (
                f"比较未完成　·　{matched}/{total} 个出口与对照一致",
                (verify.NO_PROOF + "。点出口查看原因。" if verify.UNPROVEN in counts
                 else f"{names} 未完成。请核对线路、检测规则或重新取样。"),
                "部分完成",
                "部分完成",
            )
        if verify.SAME in counts:
            return (
                "仅凭 IP 无法区分　·　部分出口回显相同",
                "共享公网地址也会出现这种情况。核实节点归属，必要时重新建立对照。",
                "无法区分",
                "同 IP",
            )
        return (
            "地址变化，需重新核对",
            "原对照已保留。请核实动态地址与节点归属，再主动重建对照。",
            "不一致",
            "需复核",
        )
