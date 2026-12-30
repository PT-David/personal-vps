"""Offline receipt viewer. The captures are real Tk windows, distinct from the Workbench."""

from pathlib import Path
import sys
import time
import tkinter as tk

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from audit28 import audit, ORD, TAG, STOCK, NONE  # noqa: E402

NAVY = "#142F4B"
TEAL = "#006C61"
MUTED = "#465F73"
LIGHT = "#EEF4F7"
SAND = "#925608"
FONT = "Microsoft YaHei UI"


def paths(rows, ordinary, controls):
    items = []

    def add(pool, kind, via, case, desc):
        record = next(x for x in pool if x["combination"] == kind and x["entry"] == via and x["case"] == case)
        rule = {NONE: "不指定代理", ORD: "普通 SOCKS", TAG: "模拟标签", STOCK: "WPF 普通版"}[via]
        expected = {"block": "阻断", "unavailable": "上游不可用", "bypass": "直连监测"}.get(
            record["expected"], record["expected"]
        )
        actual = {"none": "无回执", "bypass": "直连监测"}.get(record["received"], record["received"])
        proof = {
            "rule": "命中规则",
            "default": "默认出口",
            "no-proxy": "原生套接字",
            "receiver-only": "端点对照",
            "reuse": "原连接",
            "A-record": "应答一致",
        }.get(record["decision"], record["decision"])
        if record["case"] == "existing-stream-after-hop":
            proof = "源 / 目标各 ≥ 2"
        items.append(
            (record["id"].replace("lab-", ""), kind.split("-upstream")[0], rule, desc, expected, actual, proof)
        )

    add(ordinary, "VLESS", STOCK, "specified-a", "域名 A")
    add(ordinary, "HY2", STOCK, "specified-b", "域名 B")
    add(rows, "HY2", NONE, "no-proxy-during-listener", "域名 B")
    add(rows, "VLESS", ORD, "h3-visible-name", "HTTP/3 GET")
    add(rows, "VLESS", TAG, "sni-denied", "限制域名")
    add(rows, "HY2", TAG, "only-http-host", "HTTP Host")
    add(rows, "HY2", TAG, "resolved-ip-no-name", "解析后无域名")
    add(rows, "HY2", TAG, "dns-success", "内部 DNS")
    add(rows, "HY2", TAG, "quic-initial-denied", "UDP 443")
    add(rows, "HY2-hop", TAG, "existing-stream-after-hop", "跳跃后复用")
    add(rows, "MULTI", TAG, "specified-d", "第四出口")
    add(rows, "VLESS-upstream-down", TAG, "upstream-down", "指定出口断开")
    return (
        "协议与接收端",
        f"{len(ordinary)} 条 WPF 普通版记录    ·    {len(rows)} 条独立实验记录",
        ["编号", "组合", "入口", "请求", "预期", "实到", "依据"],
        [105, 101, 136, 152, 119, 109, 159],
        items,
        "模拟标签使用显式 SOCKS。无代理请求直达监测端。完整逐条记录见 ordinary.json 和 receipts.json。",
    )


def states(rows, ordinary, controls):
    data = controls["views"] + controls["supervisor"]
    items = []
    for key, label in (
        ("supervisor-before", "基线"),
        ("supervisor-timeout-clean", "看护超时清理"),
        ("three-imported", "导入三个普通版"),
        ("stock-HY2", "普通 HY2 已选"),
        ("simulated-permission-denied", "模拟文件写入拒绝"),
        ("workbench-normal-close", "工作台正常关闭"),
        ("stock-forced-exit-HY2", "WPF 强制退出"),
        ("stock-reload-bind-failed", "普通版端口被占"),
        ("core-init-rejected", "无效配置拒绝"),
        ("HY2-mixed-with-tun-tag", "HY2 模拟标签"),
        ("stock-returned", "普通版重新加载"),
        ("supervisor-after", "结束复核"),
    ):
        r = next(x for x in data if x["case"] == key)
        assert all(r["unchanged"].values())
        items.append(
            (
                label,
                str(r["gui"]),
                str(r["xray"]),
                str(r["deviceCount"]),
                str(r.get("bindings_unchanged", "—")),
                str(len(r["unchanged"])) + " 项一致",
            )
        )
    return (
        "退出与恢复",
        f"Windows {data[0]['os']}    ·    {len(data)} 次只读记录    ·    未启用 TUN",
        ["阶段", "v2rayN", "Xray", "目标设备", "绑定", "系统对照"],
        [261, 101, 102, 128, 113, 176],
        items,
        "进程列为实例数。系统对照包含网络与防护的可见字段。真实接管、UAC、系统恢复和防漏未验。",
    )


def render(path, *, capture=True):
    import desktop

    result = audit(path)
    assert result[-1]["windows"]
    root = tk.Tk()
    root.title("独立验收记录  ·  #28")
    root.geometry("930x627+16+20")
    root.configure(bg="white")
    root.resizable(False, False)

    def text(s, x, y, w, h, *, bg="white", color=NAVY, size=10, bold=False, anchor="w"):
        widget = tk.Label(
            root,
            text=s,
            fg=color,
            bg=bg,
            font=(FONT, size, "bold" if bold else "normal"),
            anchor=anchor,
            padx=10,
            borderwidth=0,
        )
        widget.place(x=x, y=y, width=w, height=h)
        assert widget.winfo_reqwidth() <= w, (s, widget.winfo_reqwidth(), w)

    def show(which):
        for w in root.winfo_children():
            w.destroy()
        name, info, headers, widths, items, hint = (paths, states)[which](*result)
        text("工作台  /  Windows 隔离验收", 14, 12, 450, 24, color=TEAL, bold=True)
        text(name, 12, 40, 620, 38, bold=True, size=17)
        text(info, 14, 81, 732, 26, color=MUTED)
        text("未测网卡接管", 757, 45, 144, 32, bg="#FFF4E0", color=SAND, bold=True, anchor="center")
        for index, line in enumerate([headers, *items]):
            x = 24
            for n, (width, cell) in enumerate(zip(widths, line, strict=True)):
                last = n == len(line) - 1
                bg = "#E1F1EF" if index == 0 else (LIGHT if index % 2 == 0 else "white")
                emphasis = n == (5 if which == 0 else 0)
                text(
                    cell,
                    x,
                    120 + index * 31,
                    width,
                    31,
                    bg=bg,
                    color=TEAL if index == 0 or emphasis else NAVY,
                    bold=not index or emphasis,
                    anchor="w" if n in (0, 3) or last else "center",
                )
                x += width
        text(hint, 14, 531, 900, 32, color=MUTED)
        text("仅离线查看   ·   无系统操作", 14, 579, 380, 28, color=MUTED)
        for i, title in enumerate(("接收记录", "恢复记录")):
            tk.Button(
                root,
                text=title,
                fg="white" if which == i else NAVY,
                bg=TEAL if which == i else LIGHT,
                relief="flat",
                font=(FONT, 10, "bold"),
                command=lambda i=i: show(i),
            ).place(x=670 + 119 * i, y=573, width=112, height=36)
        root.update()

    try:
        show(0)
        if not capture:
            root.mainloop()
            return
        for page, image in enumerate(["windows-paths.png", "windows-recovery.png"]):
            show(page)
            for attempt in range(8):
                root.lift()
                root.update()
                time.sleep(0.14)
                root.update()
                if desktop.print_window(root, path / image, 3 if attempt % 2 == 0 else 1):
                    break
            else:
                raise AssertionError("missing viewer window")
    finally:
        if capture:
            root.destroy()


if __name__ == "__main__":
    render(Path(sys.argv[1]), capture=False)
