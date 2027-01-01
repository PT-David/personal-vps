"""Read-only offline viewer. No elevation request, network operations, imports or client launches."""

import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import examples28  # noqa: E402
import matrix_device28 as m  # noqa: E402
import review28 as check  # noqa: E402


def status():
    empty = check.review([])
    demos = examples28.records()
    raw = [check.encode(d) for d in demos]
    replay = check.review(raw)
    m.require(replay["next"] == empty["next"] == "workbench" and not replay["accepted"], "模拟与实测混淆")
    faults = {}
    for name, i, changed in examples28.faults(demos):
        m.require(name not in faults, "反例重复")
        try:
            check.review(raw[:i] + [check.encode(changed)])
        except check.Rejected as e:
            faults[name] = str(e)
        else:
            raise m.Rejected("有反例未能停止")
    m.require(len(faults) >= 100, "反例缺失")
    return dict(actual=empty, synthetic=replay, refused=faults, pinned=m.PINS)


def show(result, capture=None):
    import tkinter as tk

    paper = "#ffffff"
    ink, muted, teal, border = "#142e47", "#465e73", "#006858", "#cfdce4"
    gold, tint, soft = "#884600", "#e5f4f1", "#f4f7f9"
    family = "Microsoft YaHei UI" if sys.platform == "win32" else "Noto Sans CJK SC"
    root = tk.Tk()
    root.title("单核心隔离验收　·　只读")
    root.geometry("932x589+18+20")
    root.resizable(False, False)
    root.configure(bg=paper)
    err = {}
    root.report_callback_exception = lambda *args: err.update(failed=True)

    def label(box, value, x, y, width, h=28, *, color=ink, bold=False, bg=paper, size=14):
        label = tk.Label(
            box,
            text=value,
            font=(family, -size, "bold" if bold else "normal"),
            fg=color,
            bg=bg,
            anchor="w",
            borderwidth=0,
            padx=9,
        )
        label.place(x=x, y=y, width=width, height=h)
        m.require(label.winfo_reqwidth() <= width, "检查标签排版")

    label(root, "工作台　/　独立验证　/　#28", 16, 12, 433, color=teal, bold=True)
    label(root, "真实网卡待验", 781, 17, 128, 32, color=gold, bg="#fff3db", bold=True)
    label(root, "单核心接管与恢复", 14, 43, 596, 42, size=23, bold=True)
    label(root, "仅核对离线资料。本窗口不启停核心、网卡或 PPM。", 16, 89, 720, color=muted)
    table = tk.Frame(root, bg=paper)
    table.place(x=24, y=134, width=884, height=377)
    footer = tk.Frame(root, bg=paper)
    footer.place(x=24, y=526, width=884, height=44)
    rejected = len(result["refused"])
    steps = (
        (
            "待验顺序",
            [
                ("项目", "现有证据", "下一步", "结论"),
                ("普通版", "原版程序切换、双监听", "沿用 #32 记录", "已有对照"),
                ("同一条目", "开关不改完整文件", "保留两个独立绑定", "不支持"),
                ("工作台独立", "缺少可还原网卡", "普通 → 原生 → 普通", "先验"),
                ("退出与故障", "基线与停止条件已定义", "核对 DNS、双栈与防护", "待验"),
                ("PPM 固定", "需要独立接收端", "先验 A、B 与应用 C", "待验"),
                ("PPM 方案", "已固定 01、02 原件", "同一字节导入及回退", "待验"),
            ],
            "无真实记录。需授权隔离 Windows 和独立控制台。",
        ),
        (
            "离线反例",
            [
                ("检查", "异常示例", "判定依据", "回放"),
                ("实例", "新旧核心并行、前置", "创建及退出、父进程", "拒绝"),
                ("入口", "两监听分属不同核心", "实例与监听对应", "拒绝"),
                ("接管", "显式 SOCKS 冒充网卡", "应用、接口和接收回执", "拒绝"),
                ("协议", "跳跃缺换端口、无 H3 响应", "同一流与接收端", "拒绝"),
                ("恢复", "超时、DNS 或防护残留", "逐项比较初始快照", "拒绝"),
                ("共存", "双端口串线或重复代理", "旧连接、新请求及来源", "拒绝"),
            ],
            f"{rejected} 个合成反例被拒绝。仅验证检查逻辑。",
        ),
        (
            "故障回退",
            [
                ("顺序", "隔离机操作", "必查证据", "条件"),
                ("01　中止", "停止新请求，保存证据", "看护仍可用", "先停止"),
                ("02　切回", "选择已核实的普通版", "原文件和绑定一致", "确认后"),
                ("03　重载", "等待旧实例退出", "主次入口同一新实例", "确认后"),
                ("04　关开关", "关闭 TUN 并复核", "运行文件无原生入口", "确认后"),
                ("05　对照", "复查网卡、路由和 DNS", "代理、防护与基线一致", "确认后"),
                ("06　异常", "用独立控制台恢复快照", "保留故障前后证据", "停测"),
            ],
            "不要清空无关路由、结束同名进程或关闭防护。",
        ),
    )

    def page(which):
        for parent in table, footer:
            for w in parent.winfo_children():
                w.destroy()
        _, rows, note = steps[which]
        for y, row in enumerate(rows):
            left = 0
            for i, (item, width) in enumerate(zip(row, (174, 265, 292, 153), strict=True)):
                background = tint if y == 0 else soft if y % 2 == 1 else paper
                color = teal if y == 0 else gold if i == 3 and y > 2 else ink
                label(
                    table, item, left, y * 49, width, 49, bg=background, color=color, bold=i == 0 or not y
                )
                left += width
        label(table, note, 0, 349, 875, color=muted)
        for k, (name, _, _) in enumerate(steps):
            active = k == which
            box = tk.Frame(footer, bg=teal if active else border)
            box.place(x=k * 128, y=0, width=117, height=39)
            tk.Button(
                box,
                text=name,
                relief="flat",
                borderwidth=0,
                bg=teal if active else soft,
                fg=paper if active else ink,
                command=lambda k=k: page(k),
                font=(family, -14, "bold" if active else "normal"),
            ).pack(fill="both", expand=True, padx=1, pady=1)
        label(footer, "只读　·　无设备操作", 707, 4, 175, color=muted)

    try:
        page(0)
        root.update()
        if not capture:
            root.mainloop()
        else:
            for index, name in enumerate(("stages", "negative", "return")):
                if index:
                    footer.winfo_children()[index].winfo_children()[0].invoke()
                root.update()
                m.require(not err, "检查窗口未正确显示")
                capture(root, name)
    finally:
        if capture:
            root.destroy()


if __name__ == "__main__":
    data = status()
    if sys.argv[1:] == ["--json"]:
        print(json.dumps(data, sort_keys=True, indent=2))
    elif len(sys.argv) == 1:
        show(data)
    else:
        raise SystemExit("desk28.py [--json]")
