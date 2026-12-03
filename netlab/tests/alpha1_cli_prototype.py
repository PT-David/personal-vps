"""Render three static Chinese Rich screens with entirely synthetic values."""
import argparse
import os
import sys

from rich import box
from rich.console import Console
from rich.padding import Padding
from rich.panel import Panel
from rich.table import Table
from rich.text import Text


def fields(console, rows, label_width=14):
    grid = Table.grid(padding=(0, 2))
    grid.add_column(width=label_width, style="cyan")
    grid.add_column()
    for label, value in rows:
        grid.add_row(Text(label), Text(value))
    console.print(Padding(grid, (0, 2)))


def action_menu(console, actions, leaving):
    console.print()
    for key, label in actions:
        console.print(Text(f"  [{key}] {label}", style="cyan"))
    console.print()
    for key, label in leaving:
        console.print(Text(f"  [{key}] {label}"))
    console.print("  输入编号后按回车", style="dim")


def main_screen(console):
    fields(console, [
        ("当前线路", "CS 日常（演示）"), ("代理协议", "Hysteria 2（HY2）"),
        ("本地连接", "127.0.0.1:10808 / 显式 SOCKS5"), ("接入网络", "演示 Wi-Fi"),
        ("TUN 声明", "关闭"), ("最近测试", "20:29  完成 / 6.51 Mbps"),
    ])
    action_menu(console, [
        ("1", "快测当前线路"), ("2", "切换线路"), ("e", "设置接入环境"),
        ("4", "历史与报告"), ("3", "管理档案"), ("5", "工具与设置"),
    ], [("0", "退出")])


def result_screen(console):
    console.print(Text("  检测完成", style="bold green"))
    console.print("  HTTPS 4/4 成功。高峰表现需持续观察。")
    console.print()
    fields(console, [
        ("线路", "CS 日常（演示） / HY2"), ("应用下载", "6.51 Mbps"),
        ("首字节", "367 ms"), ("本地网关", "9 ms"),
        ("代理与 HTTPS", "SOCKS5 握手成功 / HTTPS 4/4"),
        ("历史参考", "5 次参考 / 中位 6.43 Mbps"),
    ])
    action_menu(console, [
        ("1", "打开本次报告"), ("2", "再测一次"), ("3", "切换线路再测"),
        ("4", "历史与报告"), ("d", "测量详情"), ("m", "更多操作"),
    ], [("0", "返回主菜单"), ("q", "退出")])


def profile_screen(console):
    console.print(Text("  本地连接  2/6", style="bold cyan"))
    console.print()
    if console.width >= 64:
        table = Table(box=box.SIMPLE, expand=False, padding=(0, 1))
        for label, size in (("编号", 4), ("字段", 14), ("当前值", 14), ("含义 / 单位", 24)):
            table.add_column(label, width=size)
        table.add_row("12", "本地代理端口", "10808", "客户端监听的端口")
        table.add_row("13", "本地入口类型", "Mixed", "客户端声明；快测使用 SOCKS5")
        table.add_row("14", "底层传输", "QUIC / UDP", "按节点配置填写")
        console.print(Padding(table, (0, 1)))
    else:
        fields(console, [("12 本地端口", "10808"),
                         ("13 本地入口", "Mixed"), ("14 底层传输", "QUIC / UDP")])
    action_menu(console, [
        ("p", "上一页"), ("n", "下一页"), ("f", "搜索字段（IP / 端口 / 带宽 / TUN）"),
        ("s", "预览更改并保存"),
    ], [("0", "返回")])
    console.print("  可直接输入字段编号", style="dim")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("screen", choices=("main", "result", "profile"))
    parser.add_argument("--hold", action="store_true", help="wait for Enter on a real terminal")
    args = parser.parse_args()
    console = Console(highlight=False, force_terminal=False if "NO_COLOR" in os.environ else None)
    console.print(Padding(Panel(
        Text({"main": "主菜单", "result": "本次快测", "profile": "完整档案预览"}[args.screen],
             style="bold cyan"),
        title="NetLab", title_align="left", border_style="cyan",
        box=box.ASCII if os.environ.get("NO_COLOR") else box.ROUNDED,
    ), (0, 1)))
    {"main": main_screen, "result": result_screen, "profile": profile_screen}[args.screen](console)
    if args.hold and sys.stdin.isatty():
        input()


if __name__ == "__main__":
    main()
