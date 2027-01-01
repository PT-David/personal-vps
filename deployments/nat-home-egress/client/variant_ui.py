"""Opt-in #27 path. No network, file imports, privilege changes or service controls."""

from copy import deepcopy
import tkinter as tk
from tkinter import ttk

import single_core
import variants
from common import require
from widgets import Dialog, PAPER, button, enable, hint, line, text


def stamp(record):
    if not record:
        return "版本未核实"
    return f"规则 v{record['revision']}　·　生成 {record['version'][:8]}"


def details(app, mid):
    modes = app.draft.project["modes"]
    info = app.scanned.get(mid, {})
    local = info.get("local_stamp")
    kind = (
        "TUN 版"
        if (local or {}).get("native") or "tun_of" in modes[mid]
        else ("普通版" if local else "待核对")
    )
    result = [("入口", kind), ("本地版本", stamp(local) if local else "尚无可核对的版本")]
    if local:
        result.append(("生成时间", local["utc"][:19].replace("T", " ") + " UTC"))
    note = {
        "bound": "内容一致",
        "outdated": "仍用旧版",
        "deferred": "保留旧文件，未同步" if mid in app.managed else "未绑定，旧版暂停导入",
        "drift": "文件有变化，请重新核对",
        "found": "已识别，未绑定",
        "unverified": "未绑定，请核对导入",
        "new": "未导入，未绑定",
    }.get(info.get("status"), "未核对")
    if info.get("copy_stamp"):
        note += "　·　" + stamp(info["copy_stamp"])
    result.append(("绑定副本", note))
    pending = app.draft.info.get("deferred", {}).get(mid)
    if pending:
        result.extend([("待核对", variants.REASONS[pending["reason"]]), ("如何处理", variants.REVIEW)])
    parent = modes[mid].get("tun_of")
    child = variants.related(app.draft.project, mid)
    if parent:
        result.extend(
            [
                ("共用线路", modes[parent]["name"] + "　·　从普通版编辑"),
                ("回到普通版", "先选普通版并重启服务，再关 TUN，复查网卡、DNS 和路由。"),
                ("卸下此版", "回到普通版后解除此项绑定，再从项目移除。外部 Custom 需另行核对和移除。"),
            ]
        )
    elif child:
        result.append(("共用线路", modes[child]["name"] + "　·　两版独立绑定"))
    elif kind == "TUN 版":
        result.append(("已有配置", "保留原有原生入口。回普通版请选用原先的普通节点。"))
    else:
        result.append(("增加条件", "请先在 v2rayN 选中已绑定的普通版，关闭 TUN 并重启服务。"))
    return result


def attach(win, app, mid):
    m = app.draft.project["modes"][mid]
    local = app.scanned.get(mid, {}).get("local_stamp")
    if mid in app.draft.saved["modes"]:
        action = button(win.actions, "切换检查", lambda: _audit(win, app, mid), None, "audit_pair")
        hint(action, "只读核对活动项、绑定、主次监听和网卡，区分进入与退出。不会启动核心。")
        win.fit()
    if m.get("tun_of") and mid in app.draft.saved["modes"]:
        def check():
            win.destroy()
            current = deepcopy(app.draft)
            app.later("核对普通版与原生 TUN 来源", lambda: variants.recheck(current, mid),
                      lambda plan: rebuild_preview(app, current, plan))

        action = button(win.actions, "重新核对", check, None, "recheck_tun")
        hint(action, "请先更新并重载普通版，关闭 TUN。核对后仅预览这一份，确认前不写文件。")
        win.fit()
        return
    if m.get("tun_of") or variants.related(app.draft.project, mid) or (local or {}).get("native"):
        return

    def start():
        win.destroy()
        current = deepcopy(app.draft)
        app.later(
            "核对普通版、入口来源和防护",
            lambda: variants.prepare(current, mid),
            lambda value: preview(app, *value),
        )

    action = button(win.actions, "增加 TUN 版", start, None, "add_tun")
    hint(action, "实验功能。先核对版本和普通版加载状态。确认后只生成一个本地文件，不切换节点。")
    win.fit()


def _audit(win, app, mid, remember=False):
    win.destroy()
    current = deepcopy(app.draft)
    ref = getattr(app, "switch_reference", None)

    def show(value):
        data, app.switch_reference = value
        app.notice("切换检查完成。本次未切换节点或发送请求。")
        _pair(app, mid, data)

    app.later("只读核对绑定、监听和系统路由",
              lambda: single_core.inspect(current, mid, ref, remember), show)


def _scroll(win):
    """Preserve the fixed action row on compact screens and high DPI."""
    area = ttk.Frame(win.body)
    area.pack(fill="both", expand=True)
    canvas = win.canvas = tk.Canvas(area, bg=PAPER, bd=0, highlightthickness=0, width=1, height=1)
    bar = ttk.Scrollbar(area, command=canvas.yview)
    canvas.configure(yscrollcommand=bar.set)
    canvas.pack(side="left", fill="both", expand=True)
    inner = ttk.Frame(canvas)
    frame = canvas.create_window(0, 0, window=inner, anchor="nw")

    def resize(*_):
        canvas.itemconfigure(frame, width=canvas.winfo_width())
        canvas.configure(scrollregion=canvas.bbox("all"))
        if inner.winfo_reqheight() > canvas.winfo_height():
            if not bar.winfo_manager():
                bar.pack(side="right", fill="y")
        else:
            bar.pack_forget()
            canvas.yview_moveto(0)

    canvas.bind("<Configure>", resize)
    inner.bind("<Configure>", resize)
    win.bind("<MouseWheel>", lambda e: canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"))
    for key, n in (("Prior", -1), ("Next", 1), ("Button-4", -1), ("Button-5", 1)):
        win.bind("<" + key + ">", lambda e, n=n: canvas.yview_scroll(n, "pages"))
    return inner


def _pair(app, mid, data):
    win = Dialog(app.root, "普通版与 TUN 版 · 切换检查", "pair_check", 748)
    win.result = data
    win.actions.children["cancel"].pack_forget()
    machine = data["machine"]
    alert = data["state"] != "ordinary" or machine["problem"] or "有变化" in machine["delta"]
    body = _scroll(win)
    text(body, data["headline"], "Warning" if alert else "Pick")
    if data.get("enter"):
        _field(body, "准备进入", data["enter"])
        _field(body, "准备退出", data["leave"])
    else:
        text(body, data["next"], "Body", wraplength=660)
    _band(body, "同一套线路和规则" if len(data["pair"]) == 2 else "当前副本 · 未配对")
    labels = ("普通版", "TUN 版") if len(data["pair"]) == 2 else ("本地版本",)
    for label, (name, status) in zip(labels, data["pair"], strict=True):
        _field(body, label, f"{status}　·　{name}")
    _band(body, "客户端")
    _field(body, "v2rayN 选中", data["active"] + "　·　TUN 开关 " + data["gui"])
    _field(body, "运行文件", data["runtime"])
    front = "同一 v2rayN 仅见主核心" if data["front"] == "未见同源前置进程" else data["front"]
    ownership = data["ports"] + "　·　" + front
    if data["ports"] == front == "未核实":
        ownership = "暂未核实，先处理上方提示"
    _field(body, "代理监听", ownership)
    _band(body, "Windows · 只读快照")
    _field(body, "系统路由", "xray_tun " + data["adapter"] + "　·　" + machine["route"])
    _field(body, "系统代理", machine["proxy"])
    _field(body, "与普通版比", machine["delta"], warn="有变化" in machine["delta"])
    if machine["problem"] and machine["problem"] not in data["next"]:
        text(body, machine["problem"], "Warning", wraplength=650)
    if not data.get("enter") and data["stage"] != "ordinary":
        text(body, data["back"], "Body", wraplength=665)
    again = button(win.actions, "再次检查", lambda: _audit(win, app, mid), None, "repeat_audit")
    hint(again, "重新读取活动项、所有代理监听及系统状态。前缀范围不代表实际选路。")
    save = button(win.actions, "记录普通基线", lambda: _audit(win, app, mid, True), None, "remember_plain")
    enable(save, machine["record"])
    hint(save, "仅在已核实的普通版记录。对比接口、路由、DNS、代理和防护设置。本次会话有效。")
    win.update_idletasks()
    win.height = win.winfo_reqheight() + body.winfo_reqheight() + 3
    win.present("关闭", win.destroy)
    again.focus_set()


def _band(parent, label):
    text(line(parent, style="Bar", space=(9, 4), pad=(10, 3)), label, "Bar")


def _field(parent, label, value, *, warn=False):
    row = line(parent, space=3)
    text(row, label, "Muted", "left", width=12)
    text(row, value, "Warning" if warn else "Text", "left", fill="x", wraplength=510)


def rebuild_preview(app, draft, plan):
    child = plan["rebuild"]
    draft._check()
    app.draft._check()
    require(app.mode_id() == child, "所选组合已改变，请重新核对")
    m = draft.saved["modes"][child]
    entry = plan["entries"][child]
    win = Dialog(app.root, "重新核对 TUN 版", "recheck_tun", 712)
    text(win.body, "仅重建本地 TUN 版　·　普通版和所有绑定副本不变", "Accent")
    _band(win.body, m["name"])
    _field(win.body, "普通版", draft.saved["modes"][m["tun_of"]]["name"])
    _field(win.body, "保留的版本", stamp(plan["stamps"][child]["local_stamp"]))
    _field(win.body, "目标规则", draft.labels()[m["rule_set"]] + "　v" +
           str(draft.saved["rule_sets"][m["rule_set"]]["revision"]))
    _field(win.body, "原生入口", ("有变化" if entry["entry"] else "不变") + f"　·　MTU {entry['mtu']}")
    _field(win.body, "入口 DNS", "有变化" if entry["dns"] else "不变")
    _field(win.body, "路由覆盖", "IPv4 " + entry["routes"][0] + "　·　IPv6 " + entry["routes"][1])
    text(win.body, "不启用网卡。返回首页后，需要时在「保存并更新」中单独勾选这一份副本。", "Muted", wraplength=620)

    def confirm():
        app.draft._check()
        draft._check()
        require(app.mode_id() == child, "所选组合已改变，请重新核对")
        win.destroy()
        app.write_plan(plan, [], candidate=draft)

    win.present("确认重建本地版" if plan["changed"] else "确认核对结果", confirm)
    win.actions.children["cancel"].focus_set()


def preview(app, draft, plan):
    draft._check()
    mid = plan["addition"]
    m = draft.project["modes"][mid]
    parent = draft.project["modes"][m["tun_of"]]
    entry = plan["entries"][mid]
    win = Dialog(app.root, "增加 TUN 版　·　实验功能", "add_tun", 712)
    text(win.body, f"仅新增 1 份本地配置　·　原有 {len(plan['files']) - 1} 份不变　·　不写绑定副本", "Accent")
    _band(win.body, "共用规则和线路，单独导入与恢复")
    _field(win.body, "新增组合", m["name"])
    _field(win.body, "来源普通版", parent["name"])
    _field(win.body, "共用规则集", draft.labels()[m["rule_set"]] + f"　·　{len(m['selected'])} 个代理出口")
    _band(win.body, "原生入口　·　已核对 v2rayN 7.25.6 与 Xray 26.10.10")
    _field(win.body, "路由配置", "IPv4 " + entry["routes"][0] + "　·　IPv6 " + entry["routes"][1])
    items = []
    for tag, sniff, route in entry["mixed"]:
        how = "嗅探关闭" if not sniff else ("仅路由" if route else "允许改写目标")
        items.append(("主代理与 TUN" if tag == "socks" else "第二代理") + " " + how)
    _field(win.body, "嗅探", "　·　".join(items))
    _field(win.body, "入口 DNS", "模板指定 1.1.1.1 和 8.8.8.8，保留项目解析设置")
    _field(win.body, "匹配顺序", "原生 5 条保护 → 内部 DNS → 业务规则 → 默认出口")
    text(win.body, "尚未验证真实网卡接管。请仅在可恢复的隔离 Windows 上试用。", "Warning", wraplength=625)

    def save():
        app.draft._check()
        draft._check()
        require(app.draft.base == plan["base"] and app.mode_id() == m["tun_of"], "所选组合已变，请重新核对")
        win.destroy()
        app.write_plan(plan, [], candidate=draft)

    win.present("仅生成 TUN 版", save)
    win.actions.children["cancel"].focus_set()
    app.notice("请核对新增范围。取消不会保存或改动原有组合。")


def receipt(app, mid):
    name = app.draft.saved["modes"][mid]["name"]
    win = Dialog(app.root, "已生成 TUN 版", "tun_import", 700)
    text(win.body, name, "Accent", wraplength=635)
    text(win.body, "原组合与绑定保持不变。尚未导入、加载或验证接管。", "Body")
    _band(win.body, "首次导入　·　保持普通版活动，TUN 关闭")
    _field(win.body, "1　添加", "复制导入路径，在 v2rayN 添加自定义配置，浏览并粘贴路径。")
    _field(win.body, "2　核对", "选 Xray，前置端口留空，备注使用上方名称。保存后先不切换。")
    _field(win.body, "3　绑定", "回到首页重新识别，核对文件尾号后绑定这一份。")
    _band(win.body, "仅限隔离环境　·　切换前先备份并准备恢复")
    _field(win.body, "启用", "由 v2rayN 管理唯一 TUN。按试用说明切换、重载并复核网卡。")
    _field(win.body, "返回", "先选普通版并重启服务，再关闭 TUN。仅关开关可能仍有原生入口。")
    status = text(win.body, "路径和文件含私人信息，请勿分享。", "Muted")

    def copy():
        require(app.mode_id() == mid, "所选组合已变化，请重新核对")
        app.show_file()
        status.configure(text="已复制路径。请在 v2rayN 的浏览窗口中粘贴。", style="Accent.TLabel")

    button(win.actions, "复制导入路径", copy, None, "copy_path")
    win.actions.children["cancel"].pack_forget()
    win.present("知道了", win.destroy)
