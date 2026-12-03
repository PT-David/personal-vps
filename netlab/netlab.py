"""Windows entry point for the NetLab quick-check workflow."""
from argparse import ArgumentParser
from concurrent.futures import TimeoutError as JobTimeout, as_completed
from datetime import datetime
import errno
import ipaddress
import json
from math import isfinite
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

from backup import create_backup
from data_menu import backup_menu, history_menu, report_menu
from history import observations, partition_interfaces
from https_probe import READ_BLOCK, transfer
from local_check import local_check
from probes import (LINE_BUDGET, QUICK_DOWNLOAD, QUICK_LIGHT, ProcessGroup, curl_diagnostics,
                    background, icmp_probe, skipped, socket_probe, utc_now)
from profiles import PROTOCOLS, TRANSPORTS, entry_checks, normalize_settings, protocol_label
from report import number, reason_text, scope_text, status_text, summary_text, target_text, write_report
from storage import Store, import_alpha1
from windows_metrics import (END_SECONDS, METADATA_SECONDS, START_SECONDS, compare_counters,
                             query_windows, unavailable_query)


VERSION = "0.1.0-beta.1"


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
    inherited = {key: device.get(key) for key in PROFILE_CONTEXT} if previous is None else old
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
        **inherited, **ids, "name": name, "protocol": protocol, "protocol_raw": raw, "transport": transport, "port": port,
        "tun": tun, "entry": entry, "entry_port": entry_port, "entry_allowed": entry_allowed,
        "hops": old.get("hops") or [ids["node_id"]] if same_node else [ids["node_id"]],
    })
    return store.save_profile(settings, previous)


DEVICE_FIELDS = ("device_id", "device_name", "device_region", "device_role")
NETWORK_FIELDS = ("network_id", "network_name", "connection_environment")
PROFILE_CONTEXT = (*DEVICE_FIELDS, *NETWORK_FIELDS)


def choose_profile(store, *, active_only=False):
    profiles = store.profiles(active_only=active_only)
    if not profiles:
        raise ValueError("没有可选档案，请先在 Start.cmd 中新建或启用档案。")
    labels = {p["id"]: f"{p['settings']['name']} · {protocol_label(p['settings'])} · SOCKS {p['settings']['port']}"
              + ("" if p["active"] else " · 已停用") for p in profiles}
    profile_id = choose_option("选择档案", labels, profiles[0]["id"])
    return next(p for p in profiles if p["id"] == profile_id)


def optional_label(prompt, existing):
    return ask(prompt + "（- 清空）", existing or "", lambda value: None if value in {"", "-"} else value)


def optional_amount(prompt, existing):
    def parse(value):
        if value in ("", "-"):
            return None
        try:
            number = float(value)
            if number >= 0 and isfinite(number):
                return number
        except ValueError:
            pass
        raise ValueError("请输入非负数字、留空或用 - 清除。")

    return ask(prompt + "（- 清空）", str(existing) if existing is not None else "", parse)


def configure_context(store, settings, fields, kind):
    key, label = fields[:2]
    available = {}
    for option in store.profiles():
        old = option["settings"]
        if old.get(key):
            available.setdefault(old[key], old)
    options = {"keep": "保留当前身份", "new": "新建身份"}
    options.update({value: f"{snapshot.get(label) or '未命名'} · {value[:8]}"
                    for value, snapshot in available.items() if value != settings.get(key)})
    choice = choose_option(kind, options, "keep")
    if choice == "new":
        settings.update({field: None for field in fields})
        settings[key] = uuid4().hex
    elif choice != "keep":
        settings.update({field: available[choice].get(field) for field in fields})


def edit_advanced(store, previous):
    settings = dict(previous["settings"])
    configure_context(store, settings, DEVICE_FIELDS, "设备身份")
    configure_context(store, settings, NETWORK_FIELDS, "接入网络身份")
    for field, label in (
        ("device_name", "设备名称"), ("device_region", "设备地区"), ("device_role", "设备角色"),
        ("network_name", "接入网络名称"), ("connection_environment", "接入环境（如 Wi-Fi／移动网）"),
        ("node_name", "节点名称"),
    ):
        settings[field] = optional_label(label, settings.get(field))
    if ask("更换节点身份？输入 yes 确认", "") == "yes":
        settings["node_id"] = uuid4().hex
        settings["hops"] = [settings["node_id"]]
    for field, label in (
        ("nominal_down_mbps", "标称下行 Mbps"), ("nominal_up_mbps", "标称上行 Mbps"),
        ("shared_capacity_mbps", "共享容量 Mbps"), ("shared_quota_gb", "共享配额 GB"),
    ):
        settings[field] = optional_amount(label, settings.get(field))
    return store.save_profile(settings, previous)


def profile_menu(store, show):
    show("1 新建   2 编辑基本   3 选择   4 启用／停用   5 编辑高级   6 导入 alpha.1   0 返回")
    action = ask("档案", "3")
    try:
        if action == "1":
            edit_profile(store, None)
            show("新档案已保存并选中。请确认代理已切换到对应线路。")
        elif action == "2":
            edit_profile(store, choose_profile(store))
            show("基本设置已保存。")
        elif action == "3":
            profile = choose_profile(store, active_only=True)
            store.select_profile(profile)
            show(f"已选 {profile['settings']['name']}。请确认代理已手动切换到对应线路。")
        elif action == "4":
            profile = choose_profile(store)
            store.set_active(profile["id"], not profile["active"])
            show("档案已停用，历史仍可查看。" if profile["active"] else "档案已启用，可在档案菜单选中。")
        elif action == "5":
            edit_advanced(store, choose_profile(store))
            show("高级设置已保存。")
        elif action == "6":
            default = legacy_directory()
            source = ask("alpha.1 数据目录", str(default) if default else "")
            if source:
                import_alpha1(Path(source.strip('"')), store)
                show("旧档案和报告已导入，原文件保留。")
    except (OSError, ValueError, sqlite3.Error) as error:
        show(f"档案操作未完成。{error}")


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
    stop_probes = wall_start + 41
    settings = profile["settings"]
    show(datetime.now().astimezone().isoformat(timespec="seconds"))
    show(f"线路 {settings['name']} | {protocol_label(settings)} | {TRANSPORTS[settings['transport']][0]} | TUN {settings['tun']}（档案声明）")
    show(f"正在检查网卡和 SOCKS 127.0.0.1:{settings['port']}。节点待核验，默认预算 10 MB。")
    run_id, started = store.begin_run(profile["revision"])
    processes = ProcessGroup(stop_probes)
    saved = {}
    pending = {}
    persistence = {}
    interrupted = False

    targets_by_id = {target.key: target for target in (*QUICK_LIGHT, QUICK_DOWNLOAD)}

    def record(sample):
        key = sample["target"]
        if key in saved:
            return
        target = targets_by_id.get(key)
        if target is not None:
            sample["target_url"] = target.url
        saved[key] = sample
        if "sqlite_samples" not in persistence:
            try:
                sample["sample_id"] = store.save_sample(run_id, sample)
            except (OSError, sqlite3.Error) as error:
                persistence["sqlite_samples"] = type(error).__name__
                show("部分样本无法写入 SQLite，继续保存离线报告。")
        show_sample(show, sample)

    def submit(key, function, *arguments):
        job = background(function, *arguments)
        pending[job] = key
        return job

    def record_job(job):
        key = pending.pop(job)
        try:
            sample = job.result()
        except (OSError, ValueError) as error:
            sample = {"target": key, "status": "unavailable", "utc": utc_now(), "error": type(error).__name__}
        record(sample)

    def collect(jobs, deadline=stop_probes + 0.35):
        try:
            for job in as_completed(jobs, timeout=max(0, deadline - time.monotonic())):
                record_job(job)
        except JobTimeout:
            pass

    def receive_query(job, kind, deadline, trace):
        try:
            result = job.result(timeout=max(0, deadline - time.monotonic()))
            if kind == "counters" and result.get("ended_ns", 0) > int(deadline * 1_000_000_000):
                return unavailable_query(kind, "timeout", reason="sampling_deadline", attempts=1, trace=trace)
            return result
        except JobTimeout:
            observation = trace.copy()
            elapsed = (time.monotonic_ns() - observation["entered"]) / 1e9 if "entered" in observation else None
            return unavailable_query(kind, "timeout", seconds=elapsed, reason="parent_deadline",
                                     attempts=int(bool(observation)), trace=observation)
        except (OSError, ValueError) as error:
            return unavailable_query(kind, "unavailable", reason=type(error).__name__, attempts=1, trace=trace)

    port = settings["port"]
    start_deadline = time.monotonic() + START_SECONDS
    metadata_deadline = time.monotonic() + METADATA_SECONDS
    timelines = {key: {} for key in ("start", "end", "gateways", "owners")}
    first = background(query_windows, "counters", port, processes, seconds=START_SECONDS, deadline=start_deadline,
                       trace=timelines["start"])
    metadata_jobs = {kind: background(query_windows, kind, port, processes, deadline=metadata_deadline,
                                      trace=timelines[kind]) for kind in ("gateways", "owners")}
    first_counts = unavailable_query("counters", "not_measured")
    last_counts = unavailable_query("counters", "not_measured")
    metadata = {kind: unavailable_query(kind, "not_measured") for kind in metadata_jobs}
    quick_targets = (*QUICK_LIGHT, QUICK_DOWNLOAD)
    https_jobs = []
    load_start = None
    workload = None
    remaining_budget = LINE_BUDGET

    def submit_https(target):
        nonlocal remaining_budget, load_start
        amount = target.limit + READ_BLOCK + 16_384
        if amount > remaining_budget:
            record(skipped(target, "budget_exhausted"))
            return None
        remaining_budget -= amount
        if load_start is None:
            load_start = time.monotonic_ns()
        job = submit(target.key, transfer, port, target, processes)
        https_jobs.append(job)
        return job

    try:
        local_socks = socket_probe("socks_port", "127.0.0.1", port)
        record(local_socks)
        first_counts = receive_query(first, "counters", start_deadline, timelines["start"])
        if first_counts["status"] == "ok":
            show(f"起始网卡计数 · {len(first_counts['rows'])} 个活动接口")
        elif first_counts["status"] != "not_applicable":
            show(f"起始网卡计数 · {status_text(first_counts['status'])}，继续 HTTPS。")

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
            light = [job for target in QUICK_LIGHT if (job := submit_https(target)) is not None]
            collect(light)
            if all(job.done() for job in light) and time.monotonic() < stop_probes:
                show("正在测量 4 MB HTTPS 下载，最多 12 秒…")
                if (bulk := submit_https(QUICK_DOWNLOAD)) is not None:
                    collect((bulk,))
            if load_start is not None and all(job.done() for job in https_jobs):
                workload = load_start, time.monotonic_ns()
                if first_counts["status"] == "ok":
                    end_deadline = min(stop_probes, time.monotonic() + END_SECONDS)
                    last = background(query_windows, "counters", port, processes, seconds=END_SECONDS,
                                      deadline=end_deadline, trace=timelines["end"])
                    last_counts = receive_query(last, "counters", end_deadline, timelines["end"])

        metadata = {kind: receive_query(job, kind, metadata_deadline, timelines[kind]) for kind, job in metadata_jobs.items()}
        gateways = [address for row in metadata["gateways"]["rows"] for address in row.get("gateways", [])]
        ipv4_gateway = next((address for address in gateways if "." in address), None)
        if ipv4_gateway and time.monotonic() < stop_probes:
            gateway_job = submit("gateway_icmp", icmp_probe, "gateway_icmp", ipv4_gateway, processes)
            collect((gateway_job,), min(stop_probes, time.monotonic() + 1.2))
            if pending.pop(gateway_job, None):
                record({"target": "gateway_icmp", "status": "timeout", "utc": utc_now(),
                        "method": "ICMP / IcmpSendEcho", "family": "IPv4", "error": "parent_deadline"})
        else:
            record({"target": "gateway_icmp", "status": "not_measured", "utc": utc_now()})
        collect(tuple(pending))
    except KeyboardInterrupt:
        interrupted = True
        show("正在结束探针并保存已取得的数据…")
    finally:
        processes.stop()
    if interrupted:
        collect_deadline = time.monotonic() + 0.35
        try:
            for job in as_completed(tuple(pending), timeout=max(0, collect_deadline - time.monotonic())):
                record_job(job)
        except JobTimeout:
            pass
    for job, key in list(pending.items()):
        if job.done():
            record_job(job)
        else:
            record({"target": key, "status": "cancelled" if interrupted else "timeout", "utc": utc_now()})
    for target in quick_targets:
        if target.key not in saved:
            record(skipped(target, "not_measured"))

    samples = list(saved.values())
    https_statuses = [saved[target.key]["status"] for target in quick_targets]
    if all(status == "ok" for status in https_statuses):
        https_state = "complete"
    elif all(status in {"not_measured", "budget_exhausted"} for status in https_statuses):
        https_state = "not_measured"
    else:
        https_state = "partial" if "ok" in https_statuses else "failed"
    usage = compare_counters(first_counts, last_counts, workload)
    gateway_rows = metadata["gateways"]["rows"]
    sock_owners = metadata["owners"]["rows"]
    local_states = {
        "counters": usage["status"],
        "gateways": metadata["gateways"]["status"],
        "owners": metadata["owners"]["status"],
    }
    if local_states["gateways"] == "ok" and not gateway_rows:
        local_states["gateways"] = "unknown"
    if local_states["owners"] == "ok" and not sock_owners and saved.get("socks_port", {}).get("status") == "ok":
        local_states["owners"] = "unknown"
    local_ok = all(state in {"ok", "not_applicable"} for state in local_states.values())
    status = "cancelled" if interrupted else ("complete" if https_state == "complete" and local_ok else "partial")

    checks = [("start", first_counts), ("end", last_counts), ("metadata", metadata["gateways"]),
              ("metadata", metadata["owners"])]
    queries = [{**{k: v for k, v in item.items() if k != "rows"}, "phase": phase} for phase, item in checks]
    used = sum(sample.get("actual_bytes") or 0 for sample in samples)
    elapsed = time.monotonic() - wall_start
    details = {
        "tool_version": VERSION, "runtime": runtime_info(), "socks_owners": sock_owners,
        "gateways": gateway_rows, "interface_usage": usage, "modules": {"https": https_state, **local_states},
        "windows_queries": queries, "application_bytes": used, "budget_bytes": LINE_BUDGET,
        "elapsed_seconds": elapsed, "local_time": datetime.fromisoformat(started).astimezone().isoformat(),
        "path_verification": "unknown", "mode": "explicit_socks", "timing_target_exceeded": elapsed > 45,
        "persistence": persistence,
    }
    report = None
    try:
        recent = observations(store, profile["revision"], settings.get("line_id"), run_id)
    except (OSError, sqlite3.Error) as error:
        persistence["sqlite_history"] = type(error).__name__
        recent = []
    logs = store.root / "logs"
    try:
        logs.mkdir(exist_ok=True)
        (logs / f"{run_id}.json").write_text(json.dumps({
            "utc": started, "status": status, "elapsed_seconds": elapsed, "modules": details["modules"],
            "windows_queries": queries, "window": {k: v for k, v in usage.items() if k != "rows"},
            "persistence": persistence,
            "samples": [{"target": sample["target"], "status": sample["status"], "error": sample.get("error")}
                        for sample in samples],
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as error:
        persistence["log"] = type(error).__name__
        show("日志写入失败。")
    if persistence and status == "complete":
        status = "partial"
    try:
        report = write_report(store.root, run_id, started, status, profile, details, samples, recent)
    except OSError as error:
        persistence["report"] = type(error).__name__
        show("离线报告写入失败，已保留可用的样本和日志。")
        if status == "complete":
            status = "partial"
    details["elapsed_seconds"] = time.monotonic() - wall_start
    if details["elapsed_seconds"] > 45:
        details["timing_target_exceeded"] = True
        details["timing_note"] = "报告或本地写入超过预留时间"
    try:
        store.finish_run(run_id, status, details, report)
    except (OSError, sqlite3.Error):
        show("SQLite 运行摘要写入失败。")
        if status == "complete":
            status = "partial"
    if sock_owners:
        show("SOCKS 监听 PID（观察） " + " / ".join(map(str, sock_owners)) + "。节点仍待核验。")
    if gateway_rows:
        show("网关（观察） " + " / ".join(address for row in gateway_rows for address in row["gateways"]))
    featured, folded = partition_interfaces(usage["rows"], {row["id"] for row in gateway_rows},
                                            {row["index"] for row in gateway_rows if row["index"]})
    for row in featured:
        window = number(usage["seconds"], 2)
        show(f"网卡 {row['name']}（{scope_text(row['scope'])}） · RX {number(row['rx_mbps'], 2)} Mbps"
             f" · TX {number(row['tx_mbps'], 2)} Mbps · 窗口 {window} 秒"
             + (f" · {reason_text(row['reason'])}" if row["reason"] else ""))
    if folded:
        show(f"另外 {len(folded)} 个接口的原始数据见报告。")
    show(f"{status_text(status)} · HTTPS {status_text(https_state)} · 网卡 {status_text(usage['status'])}"
         f" · 网关 {status_text(local_states['gateways'])} · SOCKS 归属 {status_text(local_states['owners'])}")
    if usage["reason"]:
        show(reason_text(usage["reason"]))
    total = time.monotonic() - wall_start
    show(f"应用载荷 {used:,} / {LINE_BUDGET:,} B · {total:.1f} 秒")
    if total > 45:
        show("本次超过 45 秒目标，测量、清理和本地写入的状态见运行记录。")
    show(summary_text(status, samples, details))
    if report is not None:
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
    parser.add_argument("--compare-powershell", action="store_true", help="自检时额外计时旧 PowerShell 查询")
    parser.add_argument("command", nargs="?", choices=["start", "quick", "history", "report", "folder", "backup", "curl-info", "self-check"], default="start")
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
        if args.command == "self-check":
            show("正在进行只读本地自检。")
            path, successful = local_check(args.data_dir, compare_powershell=args.compare_powershell)
            show(f"有效网卡读取 {successful}/10。记录 {path}")
            return 0 if successful == 10 else 1
        store = Store(args.data_dir)
        if store.migration_backup:
            show(f"历史升级前的私人备份 {store.migration_backup}")
        command = args.command
        while True:
            if command == "start":
                latest = store.latest_profile()
                if latest:
                    show(f"当前档案 {latest['settings']['name']} · {protocol_label(latest['settings'])}")
                show("1 快测   2 档案   3 历史与报告   4 备份与恢复   8 本地自检   0 退出")
                action = ask("选择", "1")
                if action == "1":
                    if latest is None and not store.profiles():
                        latest = edit_profile(store, None)
                    if latest is not None:
                        return run_quick(store, latest, show)
                    show("没有选中的启用档案，请先从档案菜单选择或启用。")
                elif action == "2":
                    profile_menu(store, show)
                elif action == "3":
                    report_menu(store, show, ask, choose_option, open_path)
                elif action == "4":
                    backup_menu(store, show, ask)
                elif action == "8":
                    show("正在进行只读本地自检。")
                    path, successful = local_check(args.data_dir)
                    show(f"有效网卡读取 {successful}/10。记录 {path}")
                elif action == "0":
                    return 0
                else:
                    show("请选择菜单中的编号。")
                continue
            if command == "quick":
                profile = store.latest_profile()
                if profile is None:
                    show("没有选中的启用档案。请打开 Start.cmd 新建、选择或启用档案。")
                    return 1
                return run_quick(store, profile, show)
            if command == "history":
                history_menu(store, show, ask, choose_option, open_path)
                return 0
            if command == "backup":
                show(f"备份已保存 {create_backup(store.root, store.db)}")
                return 0
            path = store.latest_report() if command == "report" else store.root
            if path:
                open_path(path)
            else:
                show("暂无可打开的报告，历史菜单仍可查看 SQLite 记录。")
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
