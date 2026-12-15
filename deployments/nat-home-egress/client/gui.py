"""P3D desktop shell. All v2rayN and publication logic lives in the service modules."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from modes import LABEL, ROLES, require
import sources
import sync
from verify_windows import Verifier

INK, MUTED, TEAL = "#152e3b", "#526a78", "#006b62"
PAPER, LINE, TINT = "#ffffff", "#d3e1e3", "#ecf6f3"
FONT = "Microsoft YaHei UI" if os.name == "nt" else "Noto Sans CJK SC"
ACTIONS = ("同步 GUI 规则", "打开 / 导入三种组合", "验证当前模式", "恢复上版")
IMPORT = ("在 v2rayN 中分别添加自定义配置，选 Xray，前置 SOCKS 留空。"
          "导入 HY2、VLESS、HY2-hop 三个 JSON，保留旧版。选中一个，等核心加载后验证。")
MASTER = "同步前先启用普通固定 HY2 和所选主本。日常用组合时无需保持主本活动。"


def title(parent, text, size=12, color=INK, bold=False, **kwargs):
    return tk.Label(parent, text=text, fg=color, bg=parent["bg"], justify="left", anchor="w",
                    font=(FONT, size, "bold" if bold else "normal"), **kwargs)


def button(parent, text, fn, primary=False):
    return tk.Button(parent, text=text, command=fn, padx=12, pady=6, cursor="hand2",
                     font=(FONT, 10, "bold"), relief="flat", bd=0, highlightthickness=1,
                     highlightbackground=LINE, bg=TEAL if primary else TINT, fg=PAPER if primary else TEAL,
                     activeforeground=PAPER, activebackground="#075a56")


def windows_open(path):
    require(os.name == "nt", "Windows 资源管理器仅可在 Windows 使用")
    os.startfile(str(path))


class App:
    def __init__(self, root, folder=sync.DEFAULT, smoke=False):
        self.root, self.folder = root, folder
        self.smoke = smoke
        self.jobs = ThreadPoolExecutor(max_workers=1)
        self.verifier = Verifier(folder)
        self.busy = False
        self.reports = []
        root.title("双出口分流  ·  P3D")
        root.configure(bg=PAPER)
        root.option_add("*TCombobox*Listbox.font", (FONT, 10))
        root.option_add("*Font", (FONT, 10))
        width = min(788, root.winfo_screenwidth() - 40)
        self.wrap = width - 84
        root.geometry(f"{width}x{min(640, root.winfo_screenheight() - 80)}")
        root.minsize(min(580, width), 400)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.report_callback_exception = lambda typ, err, tb: self.fail(err)
        self.body = tk.Frame(root, bg=PAPER)
        self.body.pack(fill="both", expand=True, padx=28, pady=(19, 14))
        if self.ready():
            self.home()
        else:
            self.wizard()

    def ready(self):
        return (self.folder / "settings.json").is_file()

    def close(self):
        if self.busy:
            self.note("正在完成本次操作，请稍候再关闭。")
            return
        self.jobs.shutdown(wait=False)
        self.root.destroy()

    def page(self, name, subtitle):
        for child in self.body.winfo_children():
            child.destroy()
        head = tk.Frame(self.body, bg=PAPER)
        head.pack(fill="x")
        title(head, name, 18, INK, True).pack(side="left")
        title(head, "P3D    /    2.0", 10, TEAL, True).pack(side="right")
        title(self.body, subtitle, 10, MUTED, wraplength=self.wrap).pack(fill="x", pady=(3, 11))
        bar = tk.Frame(self.body, bg=TINT)
        bar.pack(side="bottom", fill="x", pady=(8, 0))
        self.status = title(bar, "", 10, TEAL, wraplength=self.wrap - 14, padx=10, pady=9)
        self.status.pack(fill="x")
        self.scroll = tk.Canvas(self.body, highlightthickness=0, bg=PAPER)
        track = ttk.Scrollbar(self.body, orient="vertical", command=self.scroll.yview)
        self.scroll.configure(yscrollcommand=track.set)
        track.pack(side="right", fill="y")
        self.scroll.pack(side="left", expand=True, fill="both")
        self.panel = tk.Frame(self.scroll, bg=PAPER)
        w = self.scroll.create_window(0, 0, anchor="nw", window=self.panel)
        self.panel.bind("<Configure>", lambda e: self.scroll.configure(scrollregion=self.scroll.bbox("all")))
        self.scroll.bind("<Configure>", lambda e: self.scroll.itemconfigure(w, width=e.width))
        self.root.bind("<MouseWheel>", lambda e: self.scroll.yview_scroll(-int(e.delta / 120), "units"))

    def note(self, msg, error=False):
        self.status.configure(text=msg, fg="#943b21" if error else TEAL)

    def fail(self, exc):
        self.note(sync.reason(exc), True)

    def invoke(self, job, done):
        if self.busy:
            return
        self.busy = True
        self.note("正在核对，请稍候…")
        self.root.configure(cursor="watch")
        task = self.jobs.submit(job)

        def poll():
            if not task.done():
                self.root.after(60, poll)
                return
            self.busy = False
            self.root.configure(cursor="")
            try:
                done(task.result())
            except Exception as exc:
                self.fail(exc)
        poll()

    def row(self):
        frame = tk.Frame(self.panel, bg=PAPER)
        frame.pack(fill="x", pady=4)
        return frame

    def wizard(self):
        if self.busy:
            return
        self.page("选择规则与节点", "第 1 步  /  请先导入六个原生节点，复制并保存一份分流主本。只读访问 v2rayN。")
        try:
            old = sync.settings(self.folder) if self.ready() else {}
        except Exception:
            old = {}
        self.path = tk.StringVar(value=old.get("root", ""))
        row = self.row()
        button(row, "浏览…", self.browse).pack(side="right")
        button(row, "读取", self.load).pack(side="right", padx=6)
        ttk.Entry(row, textvariable=self.path).pack(side="left", fill="x", expand=True, ipady=4)
        self.selectors = {}
        for key in ("rules", *ROLES):
            row = self.row()
            title(row, LABEL.get(key, "GUI 规则主本"), 10, INK, True, width=18).pack(side="left")
            field = ttk.Combobox(row, state="readonly", font=(FONT, 10))
            field.pack(side="left", fill="x", expand=True, ipady=1, padx=(0, 6))
            field.set(old.get("rules", "") if key == "rules" else old.get("names", {}).get(key, ""))
            self.selectors[key] = field
        row = self.row()
        title(row, "私下的部署校验码", 10, INK, True, width=18).pack(side="left")
        self.code = tk.StringVar(value=old.get("code", ""))
        ttk.Entry(row, textvariable=self.code, show="*").pack(fill="x", expand=True, ipady=3, padx=(0, 6))
        self.consent = tk.BooleanVar()
        tk.Checkbutton(self.panel, text="我确认按出口映射。指定任一家宽固定节点代表 HOME，普通固定节点或 proxy 代表 LC。",
                       variable=self.consent, anchor="w", bg=PAPER, fg=INK, font=(FONT, 10),
                       wraplength=self.wrap - 26, justify="left").pack(fill="x", pady=(6, 0))
        title(self.panel, "两条首段协议随组合一起切换。需要单条规则锁定协议时，请保留原生规则，勿使用本工具。",
              9, MUTED, wraplength=self.wrap).pack(fill="x", pady=2)
        row = self.row()
        button(row, "核对并继续", self.save, True).pack(side="left")
        if self.ready():
            button(row, "返回", self.home).pack(side="right", padx=5)
        self.note("请选择 v2rayN.exe 所在的文件夹。校验码来自私有对话，无需粘贴任何链接。")
        if self.path.get():
            self.load()
        elif not self.smoke:
            self.invoke(sources.discover, self.found)

    def found(self, roots):
        if len(roots) == 1:
            self.path.set(str(roots[0]))
            self.load()
        else:
            self.note("未能唯一定位，请浏览并选择 v2rayN.exe 所在文件夹。")

    def browse(self):
        if self.busy:
            return
        path = filedialog.askdirectory(title="选择 v2rayN.exe 所在文件夹", mustexist=True)
        if path:
            self.path.set(path)
            self.load()

    def load(self):
        if self.busy:
            return
        try:
            options = sources.catalog(Path(self.path.get()))
        except Exception as exc:
            self.fail(exc)
            return
        for key, field in self.selectors.items():
            items = options["rules"] if key == "rules" else options["choices"][key]
            field.configure(values=items)
            if field.get() not in items:
                field.set(options["active"] if key == "rules" and options["active"] in items else "")
        self.note("当前 GUI 活动规则集为 " + (options["active"] or "未选择") + "。请核对主本，按角色选择六个不同的节点。")

    def save(self):
        if self.busy:
            return
        names = {k: self.selectors[k].get() for k in ROLES}
        args = Path(self.path.get()), self.selectors["rules"].get(), names, self.code.get().strip(), self.consent.get()

        def worker():
            prefs = sources.setup(*args)
            self.folder.mkdir(mode=0o700, exist_ok=True, parents=True)
            sync.atomic(self.folder / "settings.json", prefs)

        self.invoke(worker, lambda _: self.prepare())

    def prepare(self):
        if self.busy:
            return
        self.page("让主本包含六个出站", "第 2 步  /  首次补齐后，日常只需同步、重新导入。")
        self.tests = tk.BooleanVar(value=True)
        tk.Checkbutton(self.panel, text="同时补充两条无登录出口验证规则（建议）", variable=self.tests,
                       bg=PAPER, fg=INK, anchor="w", font=(FONT, 10)).pack(fill="x")
        for index, msg in enumerate((
            "点击下方按钮，复制缺少的规则。取参只用保留域名 .invalid，不含密钥。已有的具名出站无需重复添加。",
            "编辑刚选的主本，选「从剪贴板中导入规则」。弹窗问是否追加时务必选「是」，选「否」会替换全部规则。",
            "将两条 P3 核对规则放在一般分流规则之前，保留原安全阻断。保存并启用主本，选普通固定 HY2，等待核心就绪。",
            "回到首页同步，再点「验证当前模式」记录原生基准。保持本工具打开，导入三个组合后逐个选择并验证。"
        ), 1):
            step = self.row()
            title(step, str(index).zfill(2), 11, TEAL, True, width=4).pack(side="left", anchor="n", pady=5)
            title(step, msg, 10, INK, wraplength=self.wrap - 49).pack(fill="x", pady=5)
        row = self.row()
        button(row, "复制缺少的规则", self.copy_rules, True).pack(side="left")
        button(row, "返回设置", self.wizard).pack(side="left", padx=8)
        button(row, "到首页", self.home).pack(side="right", padx=6)
        self.note("只会在你点击后写剪贴板。请在 v2rayN 手动追加到副本，工具不会修改原规则。")

    def copy_rules(self):
        rows = sources.additions(sync.settings(self.folder), self.tests.get())
        if not rows:
            self.note("已有所需引用。请核对验证规则位置，启用普通固定 HY2 和主本，然后到首页同步。")
            return
        self.copy(json.dumps(rows, ensure_ascii=False, indent=2))
        self.note(f"已复制 {len(rows)} 条。请在主本选择追加，保存后再同步。")

    def copy(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def home(self):
        if self.busy:
            return
        self.page("双出口分流", "手动选择两条首段的协议。家宽第二段始终使用 VLESS。")
        self.info = title(self.panel, "", 10, MUTED, wraplength=self.wrap)
        self.info.pack(fill="x", pady=(0, 10))
        grid = self.row()
        grid.columnconfigure((0, 1), weight=1, uniform="a")
        commands = (lambda: self.action("sync"), self.open_release, self.check, self.restore)
        for i, (label, fn) in enumerate(zip(ACTIONS, commands)):
            button(grid, label, fn, i == 0).grid(row=i // 2, column=i % 2, sticky="ew", padx=(0, 8), pady=4, ipady=8)
        title(self.panel, MASTER + "\n同步或恢复后要重新导入。工具不会替你选择节点或重载核心。",
              10, MUTED, wraplength=self.wrap).pack(fill="x", pady=9)
        self.details = title(self.panel, "首次验收    原生基准  →  固定 HY2  →  固定 VLESS  →  HY2 跳跃",
                             10, INK, True, wraplength=self.wrap)
        self.details.pack(fill="x", pady=6)
        row = self.row()
        button(row, "设置向导", self.wizard).pack(side="left")
        button(row, "补充规则", self.prepare).pack(side="left", padx=6)
        button(row, "高级 ▾", self.toggle).pack(side="right", padx=6)
        self.extra = tk.Frame(self.panel, bg=PAPER)
        for label, fn in (("预览差异", lambda: self.action("preview")), ("比对运行文件", lambda: self.action("check")),
                          ("复制脱敏结果", self.report), ("使用说明", lambda: windows_open(Path(__file__).with_name("README.md")))):
            button(self.extra, label, fn).pack(side="left", padx=3)
        self.note("验证会经本机 Xray 访问两个 IPv4 检测站。先在主本下建立基准，再选择组合。")
        try:
            self.refresh()
        except Exception as exc:
            self.fail(exc)

    def refresh(self):
        prefs = sync.settings(self.folder)
        active = sources.catalog(Path(prefs["root"]))["active"] or "未选择"
        ident = sync.current(self.folder / "releases")["active"]
        ver = sync.file_json(self.folder / "releases" / ident / "manifest.json")["rules"][:12] if ident else "尚未生成"
        self.info.configure(text=f"规则主本    {prefs['rules']}      ·      GUI 当前    {active}\n本地快照    {ver}      ·      与运行文件分开核对")

    def toggle(self):
        if self.extra.winfo_manager():
            self.extra.pack_forget()
        else:
            self.extra.pack(fill="x", pady=6)

    def report(self):
        require(self.reports, "请先验证当前模式")
        self.copy(json.dumps(self.reports, ensure_ascii=False, indent=2))
        self.note("已复制本次会话的脱敏验证结果。")

    def action(self, name):
        if name in ("sync", "preview"):
            self.refresh()
        def done(result):
            self.refresh()
            if name == "check":
                self.note("运行文件与 " + result["mode"] + " 一致。尚需核实实际流量及日志。")
            elif name == "rollback":
                self.note("已恢复本地上版。请重新导入并选择，当前运行文件未改变。")
            else:
                self.details.configure(text=f"共 {result['count']} 条，启用 {result['enabled']} 条。变更组合  "
                                       + ("、".join(result["changed"]) or "无"))
                self.note("语法通过，预览未发布。" if name == "preview" else
                          ("本地版本已生成，请先验证原生基准，再打开并导入三个组合。" if result["published"]
                           else "配置无变化，已保留当前版本。可验证原生基准。"))
        self.invoke(lambda: sync.run(name, self.folder), done)

    def open_release(self):
        def done(path):
            windows_open(path)
            self.note(IMPORT)
        self.invoke(lambda: sync.release(self.folder)[0], done)

    def restore(self):
        if not self.busy and messagebox.askyesno("恢复上版", "只切换本地版本。需重新导入，旧证书过期后可能无法连接。继续吗？"):
            self.action("rollback")

    def check(self):
        try:
            self.refresh()
        except Exception as exc:
            self.fail(exc)
            return
        def done(report):
            self.reports.append(report)
            self.details.configure(text=(report["mode"] or "待核对") + "    " + "    ".join(
                r["expected"] + " → " + r["observed"] for r in report["results"]))
            self.note(report["reason"] or ("已记录本次原生基准。请在半小时内逐个选择组合并验证。" if
                      report["status"] == "reference" else "运行文件匹配，两个 IPv4 出口符合基准。请另查日志、跳跃和防漏。"),
                      report["status"] == "error")
        self.invoke(self.verifier.check, done)


def smoke_test():
    with tempfile.TemporaryDirectory() as td:
        root = tk.Tk()
        app = App(root, Path(td) / "中文 测试", smoke=True)
        root.update()
        require(len(app.selectors) == 7 and root.title().startswith("双出口"), "界面未初始化")
        app.prepare()
        root.update()
        require("剪贴板" in app.status["text"], "指引加载失败")
        app.close()
        print("P3D Tk smoke OK")


if __name__ == "__main__":
    if "--smoke" in sys.argv:
        smoke_test()
    else:
        app = App(tk.Tk())
        app.root.mainloop()
