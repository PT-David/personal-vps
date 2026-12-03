"""Windows entry point for the NetLab quick-check workflow."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import errno
import ipaddress
import json
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import ssl
import struct
import sys
import time
from uuid import uuid4
import webbrowser

if sys.version_info < (3, 10):
    sys.exit("VPS NetLab requires Python 3.10 or newer.")

from https_probe import READ_BLOCK, transfer
from probes import (LINE_BUDGET, QUICK_DOWNLOAD, QUICK_LIGHT, ProcessGroup, curl_diagnostics,
                    icmp_probe, interface_usage, skipped, socket_probe, utc_now, windows_snapshot)
from profiles import PROTOCOLS, TRANSPORTS, entry_checks, normalize_settings, protocol_label
from report import number, status_text, summary_text, target_text, write_report
from storage import Store, import_alpha1


VERSION = "0.1.0-alpha.2"


def data_directory():
    program = Path(__file__).resolve().parent
    return program.parent if program.name == "app" else program


def legacy_directory():
    base = os.environ.get("LOCALAPPDATA")
    return Path(base) / "VPS-NetLab" if base else None


def runtime_info():
    return {"backend": "Python 标准库 HTTPS / SOCKS5", "python": platform.python_version(),
            "path": sys.executable, "architecture": f"{platform.machine()} / {struct.calcsize('P') * 8}-bit",
            "tls": ssl.OPENSSL_VERSION, "capabilities": "显式 SOCKS5、证书与主机名校验、响应限量、绝对截止",
            "curl": "无需 curl"}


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


def choose_option(prompt, options, default):
    print("  ".join(f"{index} {label}" for index, label in enumerate(options.values(), 1)), flush=True)
    keys = list(options)

    def convert(value):
        try:
            index = int(value)
        except ValueError:
            raise ValueError("请输入列表中的编号。") from None
        if 1 <= index <= len(keys):
            return keys[index - 1]
        raise ValueError("请输入列表中的编号。")

    return ask(prompt, str(keys.index(default) + 1), convert)


def edit_profile(store, previous):
    old = previous["settings"] if previous else {}
    local = store.latest_profile()
    device = local["settings"] if local else {}
    name = ask("线路名称", old.get("name", "当前线路"))
    protocol = choose_option("代理协议", {key: value.name for key, value in PROTOCOLS.items()},
                             old.get("protocol", "other"))
    raw = old["protocol_raw"] if protocol == old.get("protocol") else protocol
    transports = PROTOCOLS[protocol].transports
    transport = transports[0]
    if len(transports) > 1:
        transport = choose_option("底层传输（按代理配置选择）", {key: TRANSPORTS[key][0] for key in transports},
                                  old["transport"] if old.get("transport") in transports else transport)
    port = ask("本地 SOCKS 端口", str(old.get("port", 10808)), port_number)
    tun = ask("当前 TUN 状态（on / off / 未知）", old.get("tun", "未知"), tun_state)
    entry = ask("入口 IP（可选，- 清空）", old.get("entry", ""), entry_address)
    entry_port = None
    entry_allowed = False
    if entry:
        entry_port = ask("入口端口（可选，- 清空）", str(old.get("entry_port") or ""),
                         lambda value: port_number(value) if value not in ("", "-") else None)
        entry_allowed = ask("允许向此入口发起探针？请输入 yes", "") == "yes"
    ids = {key: old.get(key) or device.get(key) or uuid4().hex for key in ("device_id", "network_id")}
    ids["line_id"] = old.get("line_id") or uuid4().hex
    same_node = all(old.get(key) == value for key, value in (
        ("protocol", protocol), ("entry", entry), ("entry_port", entry_port)
    ))
    ids["node_id"] = (old.get("node_id") if same_node else None) or uuid4().hex
    settings = normalize_settings({
        **ids, "name": name, "protocol": protocol, "protocol_raw": raw, "transport": transport, "port": port,
        "tun": tun, "entry": entry, "entry_port": entry_port, "entry_allowed": entry_allowed, "hops": [ids["node_id"]],
    })
    return store.save_profile(settings, previous)


def choose_profile(store):
    profiles = store.profiles()
    if not profiles:
        return edit_profile(store, None)
    labels = {p["id"]: f"{p['settings']['name']} · {protocol_label(p['settings'])} · SOCKS {p['settings']['port']}"
              for p in profiles}
    profile_id = choose_option("选择当前代理已切换到的档案", labels, profiles[0]["id"])
    selected = next(p for p in profiles if p["id"] == profile_id)
    store.select_profile(selected)
    return selected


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
    if sample.get("error"):
        fields.append(sample["error"])
    show("  ".join(fields))


def run_quick(store, profile, show):
    wall_start = time.monotonic()
    settings = profile["settings"]
    show(f"线路 {settings['name']} | {protocol_label(settings)} | {TRANSPORTS[settings['transport']][0]} | TUN {settings['tun']}（档案声明）")
    show(f"正在检查本地网卡和 SOCKS 127.0.0.1:{settings['port']}。节点待核验，默认预算 10 MB。")
    run_id, started = store.begin_run(profile["revision"])
    processes = ProcessGroup(wall_start + 45)
    snapshot = {"status": "unknown", "interfaces": [], "owners": [], "queries": []}
    ending = snapshot
    jobs = {}
    saved = {}
    pool = ThreadPoolExecutor(max_workers=7)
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
            except OSError as error:
                sample = {"target": key, "status": "unavailable", "utc": utc_now(), "error": type(error).__name__}
            record(sample)

    def submit(key, function, *arguments):
        future = pool.submit(function, *arguments)
        jobs[future] = key
        return future

    remaining_budget = LINE_BUDGET

    def reserve(target):
        nonlocal remaining_budget
        # Keep the reservation even after failure to cover one read buffer and one TLS record.
        amount = target.limit + READ_BLOCK + 16_384
        if amount > remaining_budget:
            return False
        remaining_budget -= amount
        return True

    quick_targets = (*QUICK_LIGHT, QUICK_DOWNLOAD)
    network = pool.submit(windows_snapshot, settings["port"], processes)
    try:
        local_socks = socket_probe("socks_port", "127.0.0.1", settings["port"])
        record(local_socks)
        entry = settings.get("entry")
        checks = entry_checks(settings)
        if entry:
            suffix = f":{settings['entry_port']}" if settings.get("entry_port") else ""
            show(f"入口 {entry}{suffix}（档案声明，{'已授权探测' if checks else '本次未授权探测'}）")
        if "icmp" in checks:
            submit("entry_icmp", icmp_probe, "entry_icmp", entry, processes)
        else:
            record({"target": "entry_icmp", "status": "not_measured", "utc": utc_now(),
                    "error": "入口未填写或未授权"})
        if "tcp" in checks:
            submit("entry_tcp", socket_probe, "entry_tcp", entry, settings["entry_port"])
        for check, target, reason in (
            ("quic_unmeasured", "entry_quic", "没有可核验的 QUIC 应答或核心统计，TCP 探针不适用"),
            ("udp_unmeasured", "entry_udp", "没有可核验的 UDP 应答"),
            ("transport_unknown", "entry_transport", "配置的底层传输未知"),
            ("tcp_port_unknown", "entry_tcp", "入口 TCP 端口未知"),
        ):
            if check in checks:
                record({"target": target, "status": "not_measured", "utc": utc_now(), "error": reason})
        if local_socks["status"] != "ok":
            for target in quick_targets:
                record(skipped(target, "not_measured"))
        else:
            show("正在并行测量出口和 HTTPS 小对象…")
            light_jobs = []
            for target in QUICK_LIGHT:
                if reserve(target):
                    light_jobs.append(submit(target.key, transfer, settings["port"], target, processes))
                else:
                    record(skipped(target, "budget_exhausted"))
            collect(as_completed(light_jobs))
            if reserve(QUICK_DOWNLOAD):
                show("正在测量 4 MB HTTPS 下载，最多 12 秒…")
                collect([submit(QUICK_DOWNLOAD.key, transfer, settings["port"], QUICK_DOWNLOAD, processes)])
            else:
                record(skipped(QUICK_DOWNLOAD, "budget_exhausted"))
        snapshot = network.result()
        for adapter in snapshot["interfaces"]:
            gateways = ", ".join(adapter.get("gateways") or [])
            show(f"网卡 {adapter['name']} · 网关 {gateways or '未知'}")
        if not snapshot["interfaces"]:
            show(f"Windows 网卡数据 · {status_text(snapshot['status'])}")
        if snapshot["owners"]:
            show("观察到 SOCKS 监听进程 " + " / ".join(snapshot["owners"]) + "。节点仍待核验。")
        gateway = next((address for adapter in snapshot["interfaces"] for address in adapter.get("gateways") or []
                        if "." in address), None)
        if gateway:
            submit("gateway_icmp", icmp_probe, "gateway_icmp", gateway, processes)
        else:
            record({"target": "gateway_icmp", "status": "not_measured", "utc": utc_now()})
        ending = windows_snapshot(settings["port"], processes, counters_only=True)
        collect(as_completed(jobs))
    except KeyboardInterrupt:
        interrupted = True
        processes.cancelled.set()
        show("正在结束探针并保存已取得的数据…")
    finally:
        pool.shutdown(wait=True)
        collect(jobs)
        if interrupted:
            snapshot = network.result()
    if interrupted:
        for target in quick_targets:
            if target.key not in saved:
                record(skipped(target, "not_measured"))

    samples = store.samples(run_id)
    status = "cancelled" if interrupted else (
        "complete" if all(saved.get(target.key, {}).get("status") == "ok" for target in quick_targets) else "partial"
    )
    used = sum(sample.get("actual_bytes") or 0 for sample in samples)
    usage = interface_usage(snapshot, ending)
    queries = [{**item, "phase": phase}
               for phase, capture in (("start", snapshot), ("end", ending)) for item in capture["queries"]]
    for item in queries:
        show(f"网卡查询 {item['query']} / {item['phase']} · {status_text(item['status'])}"
             f" · {item['seconds']:.2f} 秒" + (f" · {item['reason']}" if item["reason"] else ""))
    elapsed = time.monotonic() - wall_start
    details = {
        "tool_version": VERSION, "runtime": runtime_info(), "socks_owners": snapshot["owners"],
        "interfaces": snapshot["interfaces"] or ending["interfaces"], "interface_usage": usage,
        "windows_queries": queries, "application_bytes": used, "budget_bytes": LINE_BUDGET,
        "elapsed_seconds": elapsed, "local_time": datetime.fromisoformat(started).astimezone().isoformat(),
        "path_verification": "unknown", "mode": "explicit_socks", "timing_target_exceeded": elapsed > 45,
    }
    report = None
    try:
        report = write_report(store.root, run_id, started, status, profile, details, samples,
                              store.previous_run(profile["revision"], run_id))
    finally:
        store.finish_run(run_id, status, details, report)
    logs = store.root / "logs"
    try:
        logs.mkdir(exist_ok=True)
        (logs / f"{run_id}.json").write_text(json.dumps({
            "utc": started, "status": status, "elapsed_seconds": elapsed, "windows_queries": queries,
            "samples": [{"target": sample["target"], "status": sample["status"], "error": sample.get("error")}
                        for sample in samples],
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        show("日志目录不可写，报告和历史已保存。")
    for row in usage:
        show(f"网卡 {row['name']} · RX {number(row['rx'], 0)} B · TX {number(row['tx'], 0)} B"
             + (" · 计数重置" if row.get("reset") else ""))
    show(f"{status_text(status)} · 应用载荷 {used:,} / {LINE_BUDGET:,} B · {elapsed:.1f} 秒")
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
    parser.add_argument("command", nargs="?", choices=["start", "quick", "report", "folder", "curl-info"], default="start")
    args = parser.parse_args()
    show = output(args.plain)
    show(f"VPS NetLab {VERSION}")
    if args.command == "curl-info":
        path = shutil.which("curl.exe" if os.name == "nt" else "curl")
        info = curl_diagnostics(path, ProcessGroup())
        show("兼容性诊断（快测不依赖 curl）：" + status_text(info["status"]))
        show(" · ".join(str(value) for value in (info["path"], info["version"], info.get("exit")) if value is not None))
        return 0 if info["status"] == "ok" else 1
    try:
        store = Store(args.data_dir)
        command = args.command
        while True:
            if command == "start":
                latest = store.latest_profile()
                if latest:
                    show(f"当前档案 {latest['settings']['name']} · {protocol_label(latest['settings'])}")
                show("1 快测   2 编辑档案   3 打开最新报告   4 打开数据目录")
                show("5 切换档案并快测   6 新建档案   7 导入 alpha.1   0 退出")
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
                elif action == "5":
                    return run_quick(store, choose_profile(store), show)
                elif action == "6":
                    edit_profile(store, None)
                    show("新档案已保存。")
                    continue
                elif action == "7":
                    default = legacy_directory()
                    source = ask("alpha.1 数据目录", str(default) if default else "")
                    if not source:
                        continue
                    try:
                        import_alpha1(Path(source), store)
                    except (OSError, ValueError, sqlite3.Error) as error:
                        show(f"导入未完成。{error}")
                    else:
                        show("旧档案和报告已导入，原文件保留。")
                    continue
                elif action == "0":
                    return 0
                else:
                    show("请输入 0 至 7。")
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
        if (isinstance(error, OSError) and error.errno in {errno.EACCES, errno.EPERM, errno.EROFS}
                or getattr(error, "sqlite_errorcode", None) == getattr(sqlite3, "SQLITE_READONLY", 8)):
            show("数据目录不可写。请解压到可写目录，或用 --data-dir 指定可写目录。")
            return 1
        show(f"NetLab 无法完成操作。{error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
