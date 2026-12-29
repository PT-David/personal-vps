"""Read-only comparison of proposed, current and generated business routes."""

from copy import deepcopy
import tkinter as tk

import books
import comparison
import editor
import egress
import matcher
import policy
from common import Refused
from result_ui import ResultWindow, cell, detail, grid, paragraph, HEADER
from widgets import clear, button, enable, ACCENT, INK, MUTE, PAPER, SOFT, WARN


def _decision(p, result):
    if not result:
        return "无法判断"
    return comparison.destination(egress.labels(p, True), result.tag)


def _basis(result):
    first = result.path[0]
    if result.tag is None:
        return first.reason + "，无法排除" + first.title
    if result.number is None:
        return "没有规则命中，按默认出口处理"
    return first.title + "先命中"


def _heading(p, result, prefix):
    if result.tag is None:
        return prefix + "暂时无法确定去向"
    if result.tag == "block":
        return prefix + "预计阻断连接"
    if result.tag == "direct":
        return prefix + "预计由本机直连"
    return prefix + "预计走" + _decision(p, result)


def _focus(view, key, result):
    if key not in view["rule_ids"]:
        return ""
    index = view["rule_ids"].index(key) + 1
    row = view["rules"][index - 1]
    if not row["enabled"]:
        return f"第 {index} 条已停用，不参与业务路由。"
    if row.get("ruleType") == 2:
        return f"第 {index} 条仅用于 DNS，不参与业务路由。"
    if not result.number or index <= result.number:
        return ""
    if result.tag == "block":
        return f"第 {result.number} 条已阻断，第 {index} 条不会执行。"
    if not result.tag:
        return f"第 {result.number} 条可能先命中，第 {index} 条未必生效。"
    return f"第 {result.number} 条先命中，第 {index} 条不会执行。"


class Preview(ResultWindow):
    def __init__(self, book, parent, before, after, focus_id):
        self.book = book
        self.editing = parent is not None
        d = book.app.draft
        self.sid, self.mid = d.sid, book.mid
        self.prior = deepcopy(before) if after is not None else None
        self.current = deepcopy(after if after is not None else before if before is not None else book.app.p)
        self.name = d.labels()[self.sid]
        self.mode = self.selected(self.current)
        generated = d.saved["rule_sets"].get(self.sid) if d.base else None
        dirty = generated != d.project["rule_sets"][self.sid] or bool(self.mid and d.mode_dirty(self.mid))
        self.version = "草稿" if dirty else "已生成"
        self.latest = f"最近生成 v{generated['revision']}" if generated else "尚未生成"
        self.saved = deepcopy(books.view(d.saved, self.sid)) if generated and dirty else None
        self.stamp = "尚未保存" if self.prior else "草稿未发布" if dirty else ""
        self.issue = policy.generation_issue(self.current)
        self.missing = egress.missing(self.current, self.mode) if self.mode else ()
        selection = book.tree.selection()
        self.focus_id = focus_id or (selection[0] if not self.prior and len(selection) == 1 else None)
        super().__init__(
            book.app,
            parent or book.app.root,
            "试匹配前后" if self.prior else "离线试匹配",
            "match",
            "预览结果",
            self.evaluate,
        )
        self.accept = self.run
        self.actions.children["cancel"].configure(text="返回编辑" if self.editing else "返回")
        self.locate = button(self.actions, "定位规则", self.find_rule, key="locate", right=True)
        self.content = tk.Frame(self.inner, bg=PAPER)
        self.content.pack(fill="x")
        self.context = grid(self.inner, (1, 3, 1, 5), 12)
        for i, v in enumerate(
            ["规则集", self.name, "组合", self.mode["name"] if self.mode else "未选组合，线路未定"]
        ):
            cell(
                self.context,
                0,
                i,
                v,
                "Body" if i % 2 == 0 else "Text",
                MUTE if i % 2 == 0 else INK,
                HEADER,
                pady=7,
            )
        if d.warning:
            paragraph(self.inner, "另有不同步草稿，当前按生成版查看。", "Body", WARN)
        self.traces = [(v, v.trace_add("write", self.reset)) for v in (self.target, self.net, self.port)]
        self.reset()
        self.ready()

    def selected(self, p):
        item = p["modes"].get(self.mid)
        return item if item and item.get("rule_set") == self.sid else None

    def reset(self, *_):
        self.rid = None
        self.reports = []
        clear(self.content)
        self.locate.pack_forget()
        enable(self.locate, False)
        self.set_more("查看判断过程")
        enable(self.details, False)
        self.result("输入目标，预览规则去向", self.stamp, issue=self.issue)
        paragraph(self.content, "每次输入一个域名或单个 IPv4、IPv6 地址。网段只用作规则条件。", "Body", MUTE)

    def show_more(self):
        if not self.saved:
            paragraph(self.more, self.latest, "Body", MUTE)
        for title, p, item, problem in self.reports:
            if not item:
                detail(self.more, title, problem)
                continue
            description = item.describe(p, self.selected(p))
            detail(self.more, title, description)

    def find_rule(self):
        book = self.book
        if not self.rid or self.rid not in self.app.p["rule_ids"]:
            return
        if not book.tree.exists(self.rid):
            book.clear_filter()
        book.tree.selection_set(self.rid)
        book.tree.focus(self.rid)
        book.tree.see(self.rid)
        self.destroy()
        book.tree.focus_set()

    def evaluate(self):
        self.reset()
        clear(self.content)
        args = self.target.get(), self.port.get(), self.net.get()
        current = self.current
        old = None
        try:
            result = matcher.analyze(current, *args)
        except Refused as exc:
            self.result("无法预览", self.stamp, True, self.issue)
            paragraph(self.content, str(exc), "Body", WARN)
            return
        if self.prior:
            old = self.another("调整前（" + self.version + "）", self.prior, args)
        self.reports.append(("调整后（尚未保存）" if self.prior else self.version, current, result, ""))
        saved = self.another(self.latest, self.saved, args) if self.saved else None
        self.set_more("查看判断过程和上次生成结果" if self.saved else "查看判断过程")
        enable(self.details, True)
        heading = _heading(current, result, "调整后" if self.prior else "")
        if result.tag in self.missing:
            heading = "规则指向" + _decision(current, result) + "，缺少线路"
        self.result(heading, self.stamp, not result.tag or result.tag in self.missing, self.issue)
        if self.prior:
            self.table = grid(self.content, (2, 3, 8))
            for i, heading in enumerate(("时间", "预计去向", "判断依据")):
                cell(self.table, 0, i, heading, "Strong", MUTE, HEADER)
            for index, (caption, outcome, bg) in enumerate(
                [("调整前", old, PAPER), ("调整后", result, SOFT)], 1
            ):
                ink = (ACCENT if index == 2 else INK) if outcome and outcome.tag else WARN
                basis = _basis(outcome) if outcome else self.reports[0][3]
                cell(self.table, index, 0, caption, "Strong", INK, bg, pady=12)
                cell(
                    self.table,
                    index,
                    1,
                    _decision(self.prior if index == 1 else current, outcome),
                    "Strong",
                    ink,
                    bg,
                    pady=12,
                )
                cell(self.table, index, 2, basis, "Text", ink, bg, pady=12)
        else:
            paragraph(self.content, _basis(result), "Strong", INK if result.tag else WARN)
        focus = _focus(current, self.focus_id, result)
        if focus:
            paragraph(self.content, focus, "Strong", WARN if result.tag in (None, "block") else INK, 12)
        if self.missing:
            problem = egress.problem(current, self.mode)
            paragraph(self.content, problem + "。请编辑组合后再生成。", "Body", WARN, 10)
        if result.tag in egress.labels(current) and self.mode and result.tag not in self.missing:
            paragraph(
                self.content, "预计线路　" + editor.label(current, self.mode, result.tag), "Body", MUTE, 10
            )
        elif result.tag == "direct":
            paragraph(self.content, "不使用代理线路。", "Body", WARN, 10)
        if not focus and old and result.tag and result.tag == old.tag and old.row_id == result.row_id:
            paragraph(
                self.content,
                "调整前后由同一条规则决定。" if result.number else "两次都使用默认出口。",
                "Body",
                MUTE,
            )
        if (
            self.saved
            and saved
            and result.tag in egress.labels(current)
            and result.tag not in self.missing
            and saved.tag == result.tag
        ):
            delta = comparison.line_delta(
                self.saved, self.selected(self.saved), current, self.mode, result.tag
            )
            if delta.changed and self.mode:
                paragraph(self.content, "与上次生成相比，" + delta.note + "。", "Body", WARN)
        self.position(result)

    def another(self, title, p, args):
        try:
            value = matcher.analyze(p, *args)
            self.reports.append((title, p, value, ""))
            return value
        except Refused as exc:
            self.reports.append((title, p, None, str(exc)))
            return None

    def position(self, result):
        rid = result.row_id
        original = self.prior or self.current
        if not rid or rid not in original["rule_ids"]:
            return
        self.rid = rid
        number = original["rule_ids"].index(rid) + 1
        hidden = not self.book.tree.exists(rid)
        if self.editing:
            tip = "清除筛选后" if hidden else ""
            paragraph(self.content, f"返回规则表，{tip}可查看原第 {number} 条。", "Body", MUTE)
        else:
            self.locate.configure(text=("清除筛选并" if hidden else "") + f"定位第 {number} 条")
            enable(self.locate, True)
            self.locate.pack(side="right", padx=(6, 0))

    def destroy(self):
        for var, trace in self.traces:
            var.trace_remove("write", trace)
        super().destroy()


def show(book, parent=None, before=None, after=None, focus_id=None):
    return Preview(book, parent, before, after, focus_id)
