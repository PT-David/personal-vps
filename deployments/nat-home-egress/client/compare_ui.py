"""One shared, vertically scrolling comparison. The inputs are in-memory snapshots."""

import tkinter as tk
from tkinter import font

import comparison
import egress
from common import Refused, reason
from result_ui import ResultWindow, cell, grid, paragraph, label, HEADER, BLUE, BLUE_INK
from widgets import clear, ACCENT, INK, MUTE, PAPER, WARN, button, combo, enable


class Compare(ResultWindow):
    def __init__(self, book):
        app = book.app
        self.choices = comparison.choices(app.draft.project)
        super().__init__(app, app.root, "比较规则与组合", "compare", "比较同一目标", self.evaluate)
        self.accept = self.actions.children["cancel"]
        self.accept.configure(text="返回", style="TButton")
        button(self.run.master, "清空", lambda: self.target.set(""), "Link", "clear_target")
        first = (app.draft.sid, book.mid)
        a = next((k for k, v in self.choices.items() if v == first), next(iter(self.choices)))
        b = next(
            (k for k, (sid, mid) in self.choices.items() if sid != first[0] and bool(mid) == bool(first[1])),
            next((k for k in self.choices if k != a), a),
        )
        self.left, self.right = tk.StringVar(self, a), tk.StringVar(self, b)
        self.header = grid(self.inner, (3, 7, 7))
        cell(self.header, 0, 0, "比较项", "Strong", MUTE, HEADER)
        self.selectors = []
        for i, var in enumerate((self.left, self.right)):
            group = tk.Frame(self.header, bg=HEADER)
            group.grid(row=0, column=i + 1, sticky="nsew", pady=(0, 1))
            group.columnconfigure(0, weight=1)
            field = combo(group, var, self.choices, 12, "compare_" + "ab"[i])
            field.pack_forget()
            field.grid(row=0, column=0, padx=8, pady=7, sticky="ew")
            field.bind("<FocusIn>", lambda _: self.canvas.yview_moveto(0), add="+")
            self.selectors.append(field)
        self.table = grid(self.inner, (3, 7, 7))
        self.notices = tk.Frame(self.inner, bg=PAPER)
        self.notices.pack(fill="x", pady=(5, 0))
        self.testing = False
        self.traces = [
            (v, v.trace_add("write", cb))
            for v, cb in (
                (self.left, self.refresh),
                (self.right, self.refresh),
                (self.target, self.clear_result),
                (self.port, self.clear_result),
                (self.net, self.clear_result),
            )
        ]
        self.refresh()
        self.ready()

    def clear_result(self, *_):
        if self.testing:
            self.testing = False
            self.refresh()

    def evaluate(self):
        self.testing = bool(self.target.get().strip())
        self.refresh()

    def assess(self):
        # A problem with one book must never erase or borrow the other result.
        outcomes, issues = [], []
        for side in self.sides:
            try:
                result = side.assess(self.target.get(), self.port.get(), self.net.get())
            except (KeyError, ValueError, IndexError, TypeError) as exc:
                outcomes.append(None)
                issues.append(reason(exc))
            else:
                outcomes.append(result)
                issues.append("")
        if all(issues):
            if issues[0] == issues[1]:
                raise Refused(issues[0])
            raise Refused(f"左侧　{issues[0]}\n右侧　{issues[1]}")
        self.issues = issues
        self.outcomes = tuple(outcomes)
        if not any(issues):
            self.results = self.outcomes

    def refresh(self, *_):
        self.results = self.outcomes = ()
        self.issues = ["", ""]
        self.view = None
        clear(self.table)
        clear(self.notices)
        self.set_more("展开详情　完整规则、基础节点和更新状态")
        enable(self.details, False)
        # A read-only combobox cannot wrap. Preserve the complete original
        # name in a separate, wrapping line whenever its text might be clipped.
        for item in self.selectors:
            self._long_value(item)
        try:
            self.sides = [
                comparison.Side(self.app.draft, self.choices[v.get()], self.app.scanned, self.app.codes)
                for v in (self.left, self.right)
            ]
            a, b = self.sides
            self.diff = comparison.difference(a.book, b.book)
            if self.testing:
                self.assess()
            v = self.view = comparison.presentation(a, b, self.diff, *self.outcomes)
        except (KeyError, ValueError, IndexError, TypeError) as exc:
            self.results = ()
            self.result("暂时无法比较", warn=True)
            paragraph(self.notices, reason(exc), "Body", WARN)
            return
        warn = any(side.missing for side in self.sides) or any(not r or not r.tag for r in self.outcomes)
        self.result(v.title, v.shared, warn)
        enable(self.details, True)
        identical = self.left.get() == self.right.get()
        for i, (caption, left, right, different) in enumerate(v.rows):
            bg = BLUE if different else PAPER
            ink = BLUE_INK if different else INK
            cell(
                self.table,
                i,
                0,
                caption + ("  不同" if different else ""),
                "Strong" if different else "Text",
                BLUE_INK if different else MUTE,
                bg,
            )
            values = (left,) if identical else (left, right)
            for j, value in enumerate(values):
                if caption == "命中规则" and len(value) > 18:
                    value = value.replace("条「", "条\n「", 1)
                pending = self.outcomes and (not self.outcomes[j] or not self.outcomes[j].tag)
                item = cell(
                    self.table,
                    i,
                    j + 1,
                    value,
                    "Strong" if different or i == 0 else "Text",
                    WARN if pending else ink,
                    bg,
                    span=2 if identical else 1,
                )
                if identical:
                    item.configure(anchor="center", justify="center")
        # Show only the actual node of a determinate target. Keep the four
        # existing comparison rows and use the same columns for the names.
        if any(r and r.tag and r.tag not in egress.ACTIONS for r in self.outcomes):
            names = [s.node_name(r) for s, r in zip(self.sides, self.outcomes)]
            i = len(v.rows)
            cell(self.table, i, 0, "基础节点", "Text", MUTE)
            if identical:
                item = cell(self.table, i, 1, names[0], span=2)
                item.configure(anchor="center", justify="center")
            else:
                for j, value in enumerate(names, 1):
                    cell(self.table, i, j, value)
        for side, problem in zip(("左侧", "右侧"), self.issues):
            if problem:
                paragraph(self.notices, side + "　" + problem, "Body", WARN)
        notes = list(v.notes)
        if not self.testing and not self.diff.prompt:
            notes.append("输入同一目标，可查看哪条规则先命中。")
        for msg in dict.fromkeys(notes):
            attention = any(
                k in msg
                for k in ("缺少线路", "待写入", "未通过", "异常", "待重载", "不同步", "未发布", "无法")
            )
            paragraph(self.notices, msg, "Body", WARN if attention else MUTE)
        self.canvas.yview_moveto(0)

    def _long_value(self, item):
        parent = item.master
        if not hasattr(item, "full"):
            item.full = label(parent, "", "Body", MUTE, HEADER)
            item.bind("<Configure>", lambda _: self._measure(item), add="+")
        self._measure(item)

    def _measure(self, item):
        wide = item.winfo_width()
        # During a write trace Tcl has committed the variable but the widget
        # may still return the previous selection until traces finish.
        current = str(item.getvar(item["textvariable"]))
        length = font.nametofont("TkDefaultFont", root=self).measure(current)
        if wide > 1 and length > wide - 36:
            item.full.configure(text=current.split("　", 1)[-1])
            item.full.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 6))
        else:
            item.full.configure(text="")
            item.full.grid_remove()

    def show_more(self):
        a, b = self.sides
        paragraph(self.more, comparison.summary(a, b, self.diff), "Strong", ACCENT, 10)
        groups = [("所用规则集", [s.title for s in self.sides])]
        if self.outcomes:
            reasons = [
                problem or r.describe(s.p, s.mode)
                for problem, r, s in zip(self.issues, self.outcomes, self.sides)
            ]
            groups.append(("判断过程", reasons))
        groups.extend(
            [
                (
                    "基础节点",
                    [
                        "\n".join(s.lines) or ("不使用代理线路" if s.mode else "未选择组合，线路未定")
                        for s in self.sides
                    ],
                ),
                ("更新状态", [s.source + "\n" + s.status for s in self.sides]),
                ("规则集引用", ["、".join(s.refs) or "暂无引用组合" for s in self.sides]),
                (
                    "共享节点",
                    [
                        "\n".join(s.scope) or ("暂无共享节点" if s.mode else "选择组合后查看")
                        for s in self.sides
                    ],
                ),
                ("默认出口", [s.exits[s.book["default"]] for s in self.sides]),
                ("域名策略", [s.book["domainStrategy"] for s in self.sides]),
                (
                    "规则概况",
                    [comparison.exceptions(s.rows, s.book["default"], s.exits) for s in self.sides],
                ),
            ]
        )
        table = grid(self.more, (2, 5, 5), 10)
        for i, (key, values) in enumerate(groups):
            self._pair(table, i, key, *values)
        paragraph(self.more, "完整规则顺序", "Strong", ACCENT, 14)
        paragraph(self.more, "按原序号列出。相同内容合并显示，重复条件不推断来源。", "Body", MUTE)
        left = self.diff.links
        right = {v: k for k, v in left.items()}
        rules = grid(self.more, (2, 5, 5), 8)
        for i in range(1, max(len(a.rows), len(b.rows)) + 1):
            values = []
            for s, links in zip(self.sides, (left, right)):
                if i > len(s.rows):
                    values.append("—")
                    continue
                line = comparison.row_text(i, s.rows[i - 1], s.exits)
                if i in links and links[i] != i:
                    line += f"\n对应另一侧第 {links[i]} 条"
                values.append(line)
            self._pair(rules, i - 1, f"第 {i} 条", *values)

    @staticmethod
    def _pair(table, i, key, left, right):
        cell(table, i, 0, key, "Strong", MUTE, HEADER)
        if left == right:
            cell(table, i, 1, left, span=2)
        else:
            cell(table, i, 1, left)
            cell(table, i, 2, right)

    def destroy(self):
        for var, trace in self.traces:
            var.trace_remove("write", trace)
        super().destroy()


def show(book):
    return Compare(book)
