"""Explicit, offline PPM plan handoff. Opened lazily from a generated combination's details."""

from __future__ import annotations

import tkinter as tk
from copy import deepcopy
from pathlib import Path
from tkinter import filedialog

import egress
import exchange
import ppm_plan
import toolbar
from common import reason, require
from rules_ui import _details
from widgets import Dialog, button, combo, confirm, enable, entry, grid, hint, line, sync, text

JSON = (("JSON", "*.json"),)
NO_LINE = "请选择对应线路"
INTRO = [
    "仅处理已生成版本",
    ("第一步", "点击首列或按空格选择组合。可设对外名称。草稿请先处理，TUN 派生版沿用普通组合。"),
    ("第二步", "选择 PPM 提供的无凭据线路清单 v1。按出口和协议逐项指定，别名相同请核对编号。"),
    ("第三步", "核对来源、组合修订、映射和规则，确认后另存新文件。请把原文件交 PPM 预览。"),
    "兼容范围",
    ("可交接", "AsIs、仅路由、完整域名与后缀、代理出口与阻断。保持原顺序和停用状态。"),
    ("无法交接", "有不兼容条件时点「查看原因」。整包停止，请保留现有分流，不要删除防护。"),
    (
        "本机保留",
        "首次成功导出才记住映射。换机或线路有变需重新核对。清单来自 PPM 端，勿选订阅或配置文件。",
    ),
    ("试用范围", "清单为候选格式。接收端导入、实际出口和回退须由 PPM 另验。本窗口不启动其他软件。"),
]


def attach(win, app, mid):
    def start(fork=False):
        current = deepcopy(app.draft)

        def prepare():
            try:
                return exchange.Session(current, fork=fork)
            except exchange.Copied:
                return None

        def ready(session):
            if session is None:
                return confirm(
                    app.root,
                    "检测到工作区副本或换机",
                    "导出将使用独立来源和新的修订序列，需重新匹配线路。若要继续原项目，请取消并回原目录核对记录。",
                    "按新项目预览",
                    lambda: start(True),
                )
            app.notice("仅预览工作台已生成版本。确认另存后才会记录本次映射。")
            Panel(app, session, mid)

        app.later("核对已生成版本", prepare, ready)

    def open_panel():
        win.destroy()
        start()

    control = button(win.actions, "导出 PPM 方案", open_panel, key="ppm_export")
    hint(control, "离线试用。选择一组或多组已生成版本，核对线路后另存，不启动 PPM。")
    win.fit()


def _page(parent, title, key, rows, start=0):
    """Keep large reviews responsive. Every row remains accessible without a second export."""
    end = start + 60
    win = _details(parent, title, key, rows[start:end])

    def go(index):
        win.destroy()
        _page(parent, title, key, rows, index)

    if len(rows) > 60:
        prev = button(win.actions, "上一页", lambda: go(start - 60), key="previous")
        nxt = button(win.actions, "下一页", lambda: go(end), key="next")
        enable(prev, start > 0)
        enable(nxt, end < len(rows))
        text(win.actions, f"{start + 1}–{min(end, len(rows))} / {len(rows)}", "Muted", "left")
    return win


def version(number):
    return f"v{number}" if number else "—"


def short_ids(ids):
    """Shortest nonambiguous suffix, even with identically named catalog entries."""
    for n in range(6, 33):
        if len({k[-n:] for k in ids}) == len(ids):
            return {k: k[-n:] for k in ids}
    raise ValueError


class Panel(Dialog):
    def __init__(self, app, session, mid):
        super().__init__(app.root, "导出 PPM 方案", "ppm", 928, 608)
        self.app, self.session = app, session
        self.selected = {mid}
        self.names = {}
        self.choices = {}
        self.catalog = self.preview = None
        self.options = {}
        self.remote = {}
        self.labels = {}
        self.timer = self.job = None
        self.done = False
        p = self.session.project
        self.items = {k: m for k, m in p["modes"].items() if not m.get("tun_of")}
        self.used = self.session.usage
        self.catalog_title = ""
        top = line(self.body, space=(2, 4))
        text(top, "选择组合", "Strong", "left")
        text(top, "点击首列勾选　·　生成版 " + session.version[:8], "Muted", "left")
        self.count = text(top, "", "Accent", "left")
        name = button(top, "公开名称", self.rename, key="rename_public", right=True)
        hint(name, "修改选中行在交换文件中的名称。留空沿用组合名，重名时按稳定编号区分。")
        self.modes = grid(
            self.body,
            [
                ("选用", 53),
                ("工作台组合", 160),
                ("公开名称", 140),
                ("组合修订", 84),
                ("规则集", 144),
                ("规则修订", 88),
                ("默认出口", 124),
            ],
            key="ppm_modes",
            height=3,
        )
        toolbar.panel(self.modes, (1, 2, 4, 6))
        self.modes.bind("<Button-1>", self._click)
        self.modes.bind("<space>", self.toggle)
        self.modes.bind("<Return>", lambda _: self.rename())
        self.refresh_modes(mid)

        bar = line(self.body, space=(10, 1))
        text(bar, "对应线路", "Strong", "left")
        self.match = text(bar, "请选择 PPM 的无凭据清单", "Muted", "left")
        load = button(bar, "选择线路清单", self.pick, key="pick_catalog", right=True)
        hint(load, "仅接受 PPM 无凭据线路清单 v1。不要选择客户端配置、订阅或数据库。")
        self.lines = grid(
            self.body,
            [("出口", 126), ("工作台节点", 170), ("协议", 101), ("PPM 本机线路", 244), ("状态", 126)],
            key="ppm_lines",
            height=3,
        )
        toolbar.panel(self.lines, (0, 1, 3))
        self.lines.bind("<<TreeviewSelect>>", self._line)
        row = line(self.body)
        text(row, "对应到", "Strong", "left")
        self.choice = tk.StringVar(self)
        self.box = combo(row, self.choice, [], 34, "map_choice", self.choose)
        self.line_id = text(row, "", "Muted", "left", "x")
        footer = line(self.body, space=(8, 0), style="Bar", pad=(8, 5))
        self.note = text(footer, "", "Bar", "left", "x")
        self.diagnosis = button(footer, "查看原因", self.issues, key="ppm_issues", right=True)
        button(
            self.actions,
            "交接说明",
            lambda: _details(self, "PPM 离线交接", "ppm_help", INTRO),
            "Link",
            "ppm_help",
        )
        if session.store.pending:
            text(self.actions, "上次交付中断，已预留修订。请核对原文件摘要。", "Warning", "left")
        self.present("预览方案", self.review)
        self.modes.focus_set()
        self.refresh()

    def refresh_modes(self, start=None):
        current = self.preview.summaries if self.preview else {}
        p = self.session.project
        rows = []
        for k, m in self.items.items():
            checked = k in self.selected
            item = current.get(k, {})
            book = p["rule_sets"][m["rule_set"]]
            rows.append(
                (
                    k,
                    (
                        "✓" if checked else "□",
                        m["name"],
                        self.names.get(k, self.session.alias(k)) or m["name"],
                        version(item.get("revision")),
                        book["name"],
                        version(item.get("ruleRevision")),
                        egress.labels(p, True)[book["default"]],
                    ),
                    "good" if checked else "",
                )
            )
        sync(self.modes, rows, [start] if start else None, reveal=bool(start))
        self.count.configure(text=f"已选 {len(self.selected)} 个")

    def _click(self, event):
        key = self.modes.identify_row(event.y)
        if key and self.modes.identify_column(event.x) == "#1":
            self.modes.selection_set(key)
            self.modes.focus(key)
            self.modes.focus_set()
            return self.toggle()

    def toggle(self, _event=None):
        if self.modes.selection():
            self.selected.symmetric_difference_update(self.modes.selection())
            self.refresh()
        return "break"

    def rename(self):
        if not self.modes.selection():
            return
        mid = self.modes.selection()[0]
        win = Dialog(self, "公开名称", "ppm_name", 512)
        text(win.body, self.items[mid]["name"], "Strong", wraplength=458)
        value = tk.StringVar(win, value=self.names.get(mid, self.session.alias(mid)))
        field = entry(line(win.body), value, key="public_name", expand=True)
        text(win.body, "仅用于交换文件。留空沿用组合名，不要填写地址或凭据。", "Muted", wraplength=455)

        def change():
            name = value.get().strip()
            require(
                not name or ppm_plan.public_name(name),
                "名称请用 1 到 64 个常用字符，勿含链接、编号或凭据",
            )
            self.names[mid] = name
            win.destroy()
            self.refresh()

        win.present("应用到预览", change)
        field.focus_set()
        field.selection_range(0, "end")

    def pick(self, path=None):
        path = path or filedialog.askopenfilename(
            parent=self, filetypes=JSON, title="选择 PPM 无凭据线路清单"
        )
        if not path:
            return
        self.catalog = None
        self.choices = {}
        self.options = {}
        self.remote = {}
        self.labels = {}
        self.refresh()

        def ready(result):
            self.catalog, self.remote, self.labels, self.options, self.catalog_title = result
            self.app.notice("已读取清单。请核对所选组合的出口、协议和对应线路。")
            self.refresh()

        self.app.later("读取无凭据线路清单", lambda: catalog_options(path), ready, self)

    def _line(self, _event=None):
        self.line_id.configure(text="")
        self.choice.set(NO_LINE)
        self.box.configure(values=[])
        enable(self.box, False)
        if not (self.preview and self.lines.selection() and self.catalog):
            return
        nid = self.lines.selection()[0]
        if nid not in self.preview.lines:
            return
        item = self.preview.lines[nid]
        values = self.options.get(item.kind, ())
        if values:
            self.box.configure(values=[NO_LINE] + [self.labels[key] for key in values])
            enable(self.box, True)
            if item.selected:
                self.choice.set(self.labels[item.selected])
                self.line_id.configure(text="编号  " + item.selected)
        else:
            self.line_id.configure(text="清单中没有相同协议的线路，请核对来源。")

    def choose(self):
        if self.preview and self.lines.selection() and self.box.current() >= 0:
            nid = self.lines.selection()[0]
            values = self.options[self.preview.lines[nid].kind]
            n = self.box.current()
            self.choices[nid] = values[n - 1] if n else ""
            self.refresh(jump=bool(n))

    def refresh(self, jump=False):
        self.done = False
        self.preview = None
        enable(self.accept, False)
        enable(self.diagnosis, False)
        self.note.configure(text="正在核对所选组合…")
        self.refresh_modes()
        self._line()
        self.cancel_pending()
        if not self.selected:
            return self.render(None, "请选择至少一个已生成组合")
        mids = tuple(self.selected)
        used = set().union(*(self.used[k] for k in mids))
        args = (
            mids,
            self.catalog,
            {k: v for k, v in self.choices.items() if k in used},
            {k: v for k, v in self.names.items() if k in mids},
        )

        def begin():
            self.job = self.app.pool.submit(self.session.preview, *args)
            poll()

        def poll():
            if not self.job.done():
                self.timer = self.after(16, poll)
                return
            self.timer = None
            try:
                result = self.job.result()
            except Exception as error:
                self.render(None, reason(error))
            else:
                self.render(result, jump=jump)

        self.timer = self.after(38, begin)

    def cancel_pending(self):
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        if self.job:
            self.job.cancel()
            self.job = None

    def destroy(self):
        self.cancel_pending()
        super().destroy()

    def render(self, plan, failure="", *, jump=False):
        self.preview = plan
        self.refresh_modes()
        rows = []
        if plan:
            for nid, item in plan.lines.items():
                rows.append(
                    (
                        nid,
                        (
                            item.label,
                            item.alias,
                            item.kind,
                            self.labels.get(item.selected, "—"),
                            item.status,
                        ),
                        "warn" if not item.selected or "替换" in item.status else "",
                    )
                )
        mark = self.lines.selection()
        focus = mark[0] if mark and plan and mark[0] in plan.lines else None
        if plan and plan.missing and (jump or not focus):
            focus = plan.missing[0]
        focus = focus or (rows[0][0] if rows else None)
        sync(self.lines, rows, [focus] if focus else [], reveal=bool(focus))
        self._line()
        self.match.configure(text=self.catalog_title if self.catalog else "请选择 PPM 的无凭据清单")
        if failure:
            msg = failure
        elif not self.catalog:
            msg = "请选择线路清单。不会读取 PPM 的配置或数据库。"
        elif plan.missing:
            msg = f"还有 {len(plan.missing)} 条待核对。选择上方工作台节点，再指定对应的 PPM 线路。"
        elif plan.issues:
            msg = f"整包暂停　·　{len(plan.issues)} 处需要处理。原方案不变。"
        else:
            msg = f"已对应 {len(rows)} 条线路　·　请预览 {len(plan.selected)} 个组合及规则后确认。"
        self.note.configure(text=msg)
        if plan and plan.issues:
            self.diagnosis.pack(side="right")
            enable(self.diagnosis, True)
        else:
            self.diagnosis.pack_forget()
        enable(self.accept, bool(plan and plan.blob))
        self.done = True

    def issues(self):
        if self.preview and self.preview.issues:
            rows = ["本次未导出，原有规则与映射保持不变"]
            rows.extend((f"问题 {i}", msg) for i, msg in enumerate(self.preview.issues, 1))
            _page(self, "不能完整交接", "ppm_reasons", rows)

    def review(self):
        plan = self.preview
        require(plan and plan.blob, "请先完成线路核对")
        review(self, plan)


def catalog_options(path):
    listing = exchange.read_catalog(path)
    doc = listing.document()
    caption = f"清单 …{doc['catalogId'][-8:]}　·　v{doc['revision']}　·　{len(doc['nodes'])} 条线路"
    remote = {row["nodeId"]: row for row in doc["nodes"]}
    marks = short_ids(remote)
    labels = {k: "…" + marks[k] + "　" + row["name"] for k, row in remote.items()}
    options = {kind: [k for k, row in remote.items() if row["kind"] == kind] for kind in ppm_plan.KINDS}
    return listing, remote, labels, options, caption


def _rules(plan):
    doc = ppm_plan.validate(plan.blob)
    rows = []
    for item in doc["ruleSets"]:
        p = item["policy"]
        labels = egress.labels(p, True)
        rows.extend(
            [
                item["name"] + "　·　v" + str(item["revision"]),
                ("规则编号", item["id"]),
                ("默认出口", labels[p["default"]] + "　·　仅路由　·　AsIs"),
            ]
        )
        for i, rule in enumerate(p["rules"], 1):
            name = labels[rule["outboundTag"]]
            state = "启用" if rule["enabled"] else "停用"
            rows.append((f"{i}　{state}", name + "　←　" + "、".join(rule["domain"])))
    return rows


def review(panel, plan):
    session = panel.session
    ids = short_ids(plan.selected)
    catalog = plan.state["catalog"]
    contents = [
        f"{len(plan.selected)} 个组合　·　{len(plan.lines)} 条映射　·　仅另存新文件",
        (
            "工作台来源",
            f"项目 …{session.project_id[-8:]}　·　生成版 {session.version[:8]}　·　清单 …{catalog[-8:]}",
        ),
    ]
    proof = [
        "工作台来源与方案摘要",
        ("项目编号", session.project_id),
        ("生成版本", session.version),
        ("清单编号", catalog + "　·　v" + str(plan.state["catalogs"][catalog]["revision"])),
        ("清单摘要", plan.state["catalogs"][catalog]["hash"]),
        ("方案摘要", plan.checksum),
    ]
    if session.store.pending:
        proof.append(("上次中断", session.store.pending))
        contents.append(("", "上次交付中断。请点「来源与摘要」核对上次预留的修订。"))
    for mid in plan.selected:
        m = panel.items[mid]
        item = plan.summaries[mid]
        title = f"{item['name']}　·　组合 v{item['revision']}　·　…{ids[mid]}"
        contents.extend(
            [
                title,
                ("工作台组合", m["name"] + "　·　默认走" + item["default"]),
                (
                    "网站规则",
                    f"{item['rule']}　·　交换 v{item['ruleRevision']}　·　本地 v{item['savedRevision']}",
                ),
            ]
        )
        proof.extend([title, ("组合编号", mid), ("规则编号", m["rule_set"])])
        for nid in plan.lines:
            if nid not in panel.used[mid]:
                continue
            row = plan.lines[nid]
            contents.append(
                (
                    "出口对应",
                    f"{row.label}　·　{row.kind}　·　{row.alias}　→　{panel.labels[row.selected]}",
                )
            )
            if "替换" in row.status:
                contents.append(("", "确认将替换原映射，原工作台节点下次需重新选择。"))
            proof.extend([("出口", row.label), ("PPM 线路编号", row.selected)])
    contents.append(
        ("", "请核对公开名称、出口、线路和规则。节点凭据不随文件导出，接收端须再核对本机线路。")
    )
    win = _details(panel, "确认 PPM 方案", "ppm_preview", contents)
    win.width = 836
    win.height = 586
    win.actions.children["cancel"].configure(text="返回")
    win.actions.children["cancel"].pack(side="right")
    win.accept.configure(text="确认并另存", command=lambda: deliver(win, panel, plan))
    button(
        win.actions,
        "核对规则",
        lambda: panel.app.later(
            "整理交换规则",
            lambda: _rules(plan),
            lambda rows: _page(win, "按原顺序交接", "ppm_rules", rows),
            win,
        ),
        key="ppm_rules",
    )
    button(
        win.actions, "来源与摘要", lambda: _page(win, "来源与摘要", "ppm_source", proof), key="ppm_source"
    )
    win.fit()


def deliver(win, panel, plan):
    name = filedialog.asksaveasfilename(
        parent=win,
        title="另存新的 PPM 方案",
        filetypes=JSON,
        defaultextension=".json",
        initialfile="PPM-" + plan.checksum[:10] + ".json",
        confirmoverwrite=False,
    )
    if not name:
        return
    require(panel.preview is plan, "预览已失效，请重新核对")
    app, session = panel.app, panel.session

    def finish(checksum):
        win.destroy()
        panel.destroy()
        app.notice("PPM 方案已另存，未启动 PPM。请在接收端核对同一摘要。")
        done = _details(
            app.root,
            "方案已另存",
            "ppm_saved",
            [
                (f"已导出 {len(plan.selected)} 个组合　·　待 PPM 核对"),
                ("文件名", Path(name).name),
                ("SHA-256", checksum),
                ("下一步", "用同一份文件在 PPM 预览并核对线路。请勿手改，保留原方案直至独立验证。"),
            ],
        )
        done.height = 333
        done.width = 784
        done.fit()

    app.later("复查来源并另存", lambda: session.export(plan, name, confirmed=True), finish, win)
