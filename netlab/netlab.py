"""Windows entry point for the NetLab quick-check workflow."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import ipaddress
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import time
from uuid import uuid4
import webbrowser

if sys.version_info < (3, 10):
    sys.exit("VPS NetLab requires Python 3.10 or newer.")

from probes import (LINE_BUDGET, MIN_CURL, QUICK_DOWNLOAD, QUICK_LIGHT, ProcessGroup,
                    curl_version, icmp_probe, interface_usage, skipped, socket_probe,
                    transfer, utc_now, windows_snapshot)
from report import number, status_text, summary_text, target_text, write_report
from storage import Store


VERSION = "0.1.0-alpha.1"


def data_directory():
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "VPS-NetLab"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "vps-netlab"


def output(plain):
    if not plain and not os.environ.get("NO_COLOR") and sys.stdout.isatty():
        try:
            from rich.console import Console
        except ImportError:
            pass
        else:
            console = Console()

            def show(message):
                console.print(message, markup=False, highlight=False)

            return show

    def show(message):
        print(message, flush=True)

    return show


def ask(label, default="", convert=str):
    while True:
        entered = input(f"{label} [{default or '可留空'}] ").strip()
        entered = default if not entered else entered
        try:
            return convert(entered)
        except ValueError as error:
            print(str(error), flush=True)


def port_number(value):
    try:
        port = int(value)
    except (TypeError, ValueError):
        port = 0
    if not 1 <= port <= 65535:
        raise ValueError("请输入 1 到 65535 之间的端口。")
    return port


def tun_state(value):
    state = str(value).lower()
    if state in {"on", "off", "未知"}:
        return state
    raise ValueError("请输入 on、off 或 未知。")


def entry_address(value):
    if not value or value == "-":
        return ""
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        raise ValueError("请输入 IPv4／IPv6 地址，或用 - 清空。") from None


def edit_profile(store, previous):
    old = previous["settings"] if previous else {}
    name = ask("线路名称", old.get("name", "当前线路"))
    protocol = ask("协议名称（未知可留空，- 清空）", old.get("protocol", ""))
    port = ask("本地 SOCKS 端口", str(old.get("port", 10808)), port_number)
    tun = ask("当前 TUN 状态（on / off / 未知）", old.get("tun", "未知"), tun_state)
    entry = ask("入口 IP（可选，填写即允许直接探测该入口，- 清空）", old.get("entry", ""), entry_address)
    entry_port = ask("入口 TCP 端口（可选，- 清空）", str(old.get("entry_port") or ""),
                     lambda value: port_number(value) if value not in ("", "-") else None) if entry else None
    ids = {key: old.get(key) or uuid4().hex for key in ("device_id", "network_id", "line_id", "node_id")}
    settings = {**ids, "name": name, "protocol": "" if protocol == "-" else protocol, "port": port,
                "tun": tun, "entry": entry, "entry_port": entry_port, "hops": [ids["node_id"]]}
    return store.save_profile(settings, previous)


def show_sample(show, sample):
    fields = [f"{target_text(sample['target'])} · {status_text(sample['status'])}"]
    if sample.get("actual_bytes") is not None:
        expected = sample.get("expected_bytes")
        fields.append(f"{sample['actual_bytes']:,}" + (f"/{expected:,} B" if expected is not None else " B"))
    if sample.get("ttfb_s") is not None:
        fields.append(f"TTFB {sample['ttfb_s']:.3f} 秒")
    elapsed = sample.get("total_s", sample.get("wall_s"))
    if elapsed is not None:
        fields.append(f"{elapsed:.2f} 秒")
    if sample.get("mbps") is not None and sample["target"] == "https_download":
        fields.append(f"{sample['mbps']:.2f} Mbps")
    path = " / ".join(sample[key] for key in ("country", "edge", "family") if sample.get(key))
    if path:
        fields.append(path)
    show("  ".join(fields))


def run_quick(store, profile, show):
    wall_start = time.monotonic()
    settings = profile["settings"]
    show(f"线路 {settings['name']} | {settings['protocol'] or '协议未知'} | TUN {settings['tun']}（档案声明）")
    show(f"正在检查本地网卡和 SOCKS 127.0.0.1:{settings['port']}。节点待核验，默认预算 10 MB。")
    run_id, started = store.begin_run(profile["revision"])
    processes = ProcessGroup(wall_start + 45)
    curl = shutil.which("curl.exe" if os.name == "nt" else "curl")
    version = None
    snapshot = {"status": "unknown", "interfaces": [], "owners": []}
    ending = snapshot
    jobs = {}
    saved = {}
    pool = ThreadPoolExecutor(max_workers=6)
    interrupted = False

    def record(sample):
        store.save_sample(run_id, sample)
        saved[sample["target"]] = sample
        show_sample(show, sample)

    def collect(futures):
        for future in futures:
            key = jobs[future]
            if key in saved or future.cancelled():
                continue
            try:
                sample = future.result()
            except OSError:
                sample = {"target": key, "status": "unavailable", "utc": utc_now()}
            record(sample)

    def submit(key, function, *arguments):
        future = pool.submit(function, *arguments)
        jobs[future] = key
        return future

    quick_targets = (*QUICK_LIGHT, QUICK_DOWNLOAD)
    try:
        snapshot = windows_snapshot(settings["port"], processes)
        for adapter in snapshot["interfaces"]:
            gateways = ", ".join(adapter.get("gateways") or [])
            show(f"网卡 {adapter['name']} · 网关 {gateways or '未知'}")
        if not snapshot["interfaces"]:
            show(f"Windows 网卡数据 · {status_text(snapshot['status'])}")
        if snapshot["owners"]:
            show("观察到 SOCKS 监听进程 " + " / ".join(snapshot["owners"]) + "。节点仍待核验。")

        version, version_tuple = curl_version(curl, processes)
        local_socks = socket_probe("socks_port", "127.0.0.1", settings["port"])
        record(local_socks)
        gateway = next((address for adapter in snapshot["interfaces"] for address in adapter.get("gateways") or []
                        if "." in address), None)
        if gateway:
            submit("gateway_icmp", icmp_probe, "gateway_icmp", gateway, processes)
        entry = settings.get("entry")
        if entry:
            submit("entry_icmp", icmp_probe, "entry_icmp", entry, processes)
            if settings["entry_port"]:
                submit("entry_tcp", socket_probe, "entry_tcp", entry, settings["entry_port"])

        if local_socks["status"] != "ok":
            for target in quick_targets:
                record(skipped(target, "not_measured"))
        elif version_tuple < MIN_CURL:
            for target in quick_targets:
                record(skipped(target, "curl_unsupported"))
        elif sum(target.limit for target in quick_targets) > LINE_BUDGET:
            for target in quick_targets:
                record(skipped(target, "budget_limit"))
        else:
            show("正在并行测量出口和 HTTPS 小对象…")
            for target in QUICK_LIGHT:
                submit(target.key, transfer, curl, settings["port"], target, processes)
            collect(as_completed(jobs))
            used = sum(sample.get("actual_bytes") or 0 for sample in saved.values())
            if used + QUICK_DOWNLOAD.limit <= LINE_BUDGET:
                show("正在测量 4 MB HTTPS 下载，最多 12 秒…")
                collect([submit(QUICK_DOWNLOAD.key, transfer, curl, settings["port"], QUICK_DOWNLOAD, processes)])
            else:
                record(skipped(QUICK_DOWNLOAD, "budget_limit"))
        collect(as_completed(jobs))
        ending = windows_snapshot(settings["port"], processes)
    except KeyboardInterrupt:
        interrupted = True
        processes.cancelled.set()
        show("正在结束探针并保存已取得的数据…")
    finally:
        pool.shutdown(wait=True)
        collect(jobs)
    if interrupted:
        for target in quick_targets:
            if target.key not in saved:
                record(skipped(target, "not_measured"))

    samples = store.samples(run_id)
    status = "cancelled" if interrupted else (
        "complete" if all(saved.get(target.key, {}).get("status") == "ok"
                          for target in (*QUICK_LIGHT, QUICK_DOWNLOAD)) else "partial"
    )
    usage = interface_usage(snapshot, ending)
    used = sum(sample.get("actual_bytes") or 0 for sample in samples)
    details = {
        "tool_version": VERSION, "curl_version": version, "socks_owners": snapshot["owners"],
        "interfaces": snapshot["interfaces"], "interface_usage": usage, "application_bytes": used,
        "budget_bytes": LINE_BUDGET, "elapsed_seconds": time.monotonic() - wall_start,
        "local_time": datetime.fromisoformat(started).astimezone().isoformat(), "path_verification": "unknown",
        "mode": "explicit_socks", "timing_target_exceeded": time.monotonic() - wall_start > 45,
    }
    report = None
    try:
        report = write_report(store.root, run_id, started, status, profile, details, samples,
                              store.previous_run(profile["revision"], run_id))
    finally:
        store.finish_run(run_id, status, details, report)
    for row in usage:
        scope = "物理" if row["hardware"] is True else "虚拟或未知"
        show(f"网卡 {row['name']}（{scope}） · RX {number(row['rx'], 0)} B · TX {number(row['tx'], 0)} B"
             + (" · 计数重置" if row.get("reset") else ""))
    show(f"{status_text(status)} · 应用载荷 {used:,} / {LINE_BUDGET:,} B · {details['elapsed_seconds']:.1f} 秒")
    if details["timing_target_exceeded"]:
        show("本次超过 45 秒目标，逐项耗时见报告。")
    show(summary_text(status, samples))
    show(f"离线报告 {report}")
    return 130 if interrupted else 0


def open_path(path):
    if os.name == "nt":
        os.startfile(str(path))
    else:
        webbrowser.open(path.as_uri())


def main():
    parser = ArgumentParser(description="VPS NetLab 日常快测")
    parser.add_argument("--data-dir", type=Path, default=data_directory())
    parser.add_argument("--plain", action="store_true")
    parser.add_argument("command", nargs="?", choices=["start", "quick", "report", "folder"], default="start")
    args = parser.parse_args()
    show = output(args.plain)
    show(f"VPS NetLab {VERSION}")
    try:
        store = Store(args.data_dir)
        command = args.command
        while True:
            if command == "start":
                show("1 快测   2 编辑档案   3 打开最新报告   4 打开数据目录   0 退出")
                action = input("选择 [1] ").strip()
                if action in ("", "1"):
                    command = "quick"
                elif action == "2":
                    edit_profile(store, store.latest_profile())
                    show("档案已保存。")
                    continue
                elif action == "3":
                    command = "report"
                elif action == "4":
                    command = "folder"
                elif action == "0":
                    return 0
                else:
                    show("请输入 0 至 4。")
                    continue
            if command == "quick":
                profile = store.latest_profile() or edit_profile(store, None)
                return run_quick(store, profile, show)
            path = store.latest_report() if command == "report" else store.root
            if path:
                open_path(path)
            else:
                show("暂无报告。请先运行一次快测。")
            return 0
    except (EOFError, KeyboardInterrupt):
        show("已取消。")
        return 130
    except (OSError, ValueError, sqlite3.Error) as error:
        show(f"NetLab 无法完成操作。{error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
