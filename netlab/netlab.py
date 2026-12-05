"""Windows entry point for the NetLab quick-check workflow."""
from argparse import ArgumentParser
from concurrent.futures import FIRST_COMPLETED, TimeoutError as JobTimeout, as_completed, wait
from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4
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
import webbrowser

if sys.version_info < (3, 10):
    sys.exit("VPS NetLab requires Python 3.10 or newer.")

_bundled = Path(__file__).resolve().parent / "vendor"
if _bundled.is_dir():
    sys.path.insert(0, str(_bundled))

from analysis_ui import actions, edit_thresholds
from backup import create_backup
from data_menu import history_menu, report_menu
from diagnostics import read_analysis
from environment_ui import edit_environment
from gateway import select_gateway
from history import observations, partition_interfaces
from https_probe import READ_BLOCK, transfer
from local_check import local_check, shareable
from local_lock import Busy, FileLease
from probes import (LINE_BUDGET, QUICK_DOWNLOAD, QUICK_LIGHT, ProcessGroup, curl_diagnostics,
                    background, icmp_probe, skipped, socket_probe, utc_now)
from profiles import TRANSPORTS, entry_checks, protocol_label
from preferences import read_preferences
from profile_ui import new_profile
from run_context import current_ingress, parameter_id, tun_label, INGRESS, ingress_label, ingress_mode
from report import number, reason_text, scope_text, status_text, summary_text, target_text, write_report
from session_ui import main_menu, manage_profiles, run_session, select_line, tools_menu
from storage import Store
from terminal import Back, Terminal
from windows_metrics import (END_SECONDS, METADATA_SECONDS, START_SECONDS, compare_counters,
                             query_windows, unavailable_query)


from version import VERSION


def data_directory():
    program = Path(__file__).resolve().parent
    return program.parent if program.name == "app" else program


def runtime_info():
    return {"backend": "Python 标准库 HTTPS / SOCKS5", "python": platform.python_version(),
            "path": sys.executable, "architecture": f"{platform.machine()} / {struct.calcsize('P') * 8}-bit",
            "tls": ssl.OPENSSL_VERSION, "capabilities": "显式 SOCKS5、证书与主机名校验、响应限量、绝对截止",
            "curl": "无需 curl"}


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


@dataclass
class QuickResult:
    run_id: str | None
    status: str
    report: Path | None
    details: dict
    samples: list
    error: str | None = None

    @property
    def exit_code(self):
        return 130 if self.status == "cancelled" else 1 if self.run_id is None else 0


def run_quick(store, profile, show, *, concise=False, environment=None, cancel=None):
    wall_start = time.monotonic()
    try:
        with FileLease(store.root, "quick"):
            probe = FileLease(store.root, "active-probe").acquire(seconds=1.5)
            try:
                return _run_quick(store, profile, show, wall_start, concise=concise, environment=environment, cancel=cancel)
            finally:
                probe.close()
    except Busy as error:
        show(str(error))
        return QuickResult(None, "failed", None, {}, [], str(error))


def _run_quick(store, profile, show, wall_start, *, concise=False, environment=None, cancel=None):
    stop_probes = wall_start + 41
    settings = profile["settings"]
    ingress = current_ingress(store, profile, read_preferences(store)["quick"]["ingress"], profile.get("run_ingress"))
    environment = store.environment() if environment is None else environment
    variant = {**profile, "revision": uuid4().hex} if profile.get("template_revision") else None
    if variant:
        profile = variant
    if not concise:
        show(datetime.now().astimezone().isoformat(timespec="seconds"))
        show(f"当前线路  {settings['name']}")
        show(f"代理协议  {protocol_label(settings)}")
        show(f"TUN 声明  {tun_label(environment.get('tun'))}")
    show("第 1 步  检查本地网卡及代理入口")
    show(f"本地代理  127.0.0.1:{settings['port']}（{ingress_label(ingress)}）")
    show("应用载荷预算  10 MB")
    try:
        run_id, started = store.begin_run(profile.get("template_revision", profile["revision"]),
                                          environment=environment, variant=variant, ingress=ingress,
                                          repeat_run_id=profile.get("repeat_run_id"),
                                          accepted_profile_id=profile.get("accepted_profile_id"))
    except (OSError, ValueError, sqlite3.Error) as error:
        show(f"无法开始快测。{error}")
        return QuickResult(None, "failed", None, {}, [], str(error))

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
            sample.setdefault("entry_method", ingress)
            if ingress == "http_connect":
                sample.setdefault("method", "HTTPS / HTTP CONNECT / stdlib")
                if sample["method"] == "HTTPS / SOCKS5h":
                    sample["method"] = "HTTPS / HTTP CONNECT / stdlib"
        saved[key] = sample
        if "sqlite_samples" not in persistence:
            try:
                sample["sample_id"] = store.save_sample(run_id, sample)
            except (OSError, sqlite3.Error) as error:
                persistence["sqlite_samples"] = type(error).__name__
                show("部分样本无法写入 SQLite，继续保存离线报告。")
        if not concise:
            show_sample(show, sample)

    def submit(key, function, *arguments, **keywords):
        job = background(function, *arguments, **keywords)
        pending[job] = key
        return job

    def record_job(job):
        key = pending.pop(job)
        try:
            sample = job.result()
        except (OSError, ValueError) as error:
            sample = {"target": key, "status": "unavailable", "utc": utc_now(), "error": type(error).__name__}
        record(sample)

    def check_cancel():
        if cancel is not None and cancel.is_set():
            raise KeyboardInterrupt

    def collect(jobs, deadline=stop_probes + 0.35):
        outstanding = set(jobs)
        while outstanding:
            check_cancel()
            remaining = max(0, deadline - time.monotonic())
            done, outstanding = wait(outstanding, timeout=min(0.15, remaining), return_when=FIRST_COMPLETED)
            for job in done:
                record_job(job)
            if remaining <= 0:
                break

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
    owners_job = background(query_windows, "owners", port, processes, deadline=metadata_deadline, trace=timelines["owners"])
    gateway_job = None
    gateway_deadline = stop_probes

    def read_gateways():
        deadline = min(stop_probes, time.monotonic() + METADATA_SECONDS)
        worker = background(query_windows, "gateways", port, processes, deadline=deadline, trace=timelines["gateways"])
        return worker, deadline
    first_counts = unavailable_query("counters", "not_measured")
    last_counts = unavailable_query("counters", "not_measured")
    metadata = {kind: unavailable_query(kind, "not_measured") for kind in ("gateways", "owners")}
    gateway_selection = None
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
        job = submit(target.key, transfer, port, target, processes, ingress=ingress)
        https_jobs.append(job)
        return job

    try:
        check_cancel()
        local_socks = socket_probe("socks_port", "127.0.0.1", port)
        record(local_socks)
        first_counts = receive_query(first, "counters", start_deadline, timelines["start"])
        if first_counts["status"] == "ok":
            show(f"起始网卡  {len(first_counts['rows'])} 个活动接口")
        elif first_counts["status"] != "not_applicable":
            show(f"起始网卡  {status_text(first_counts['status'])}，继续 HTTPS。")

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
            show("第 2 步  观察出口并请求 HTTPS 小对象")
            light = [job for target in QUICK_LIGHT if (job := submit_https(target)) is not None]
            collect(light)
            if all(job.done() for job in light) and time.monotonic() < stop_probes:
                show("第 3 步  限量下载 4 MB（最多 12 秒）")
                if (bulk := submit_https(QUICK_DOWNLOAD)) is not None:
                    collect((bulk,))
            if load_start is not None and all(job.done() for job in https_jobs):
                gateway_job, gateway_deadline = read_gateways()
                workload = load_start, time.monotonic_ns()
                if first_counts["status"] == "ok":
                    end_deadline = min(stop_probes, time.monotonic() + END_SECONDS)
                    last = background(query_windows, "counters", port, processes, seconds=END_SECONDS,
                                      deadline=end_deadline, trace=timelines["end"])
                    last_counts = receive_query(last, "counters", end_deadline, timelines["end"])

        if gateway_job is None and time.monotonic() < stop_probes:
            gateway_job, gateway_deadline = read_gateways()
        if gateway_job is not None:
            metadata["gateways"] = receive_query(gateway_job, "gateways", gateway_deadline, timelines["gateways"])
        metadata["owners"] = receive_query(owners_job, "owners", metadata_deadline, timelines["owners"])
        check_cancel()
        gateway_selection = select_gateway(metadata["gateways"], last_counts if load_start is not None else first_counts)
        if gateway_selection["status"] == "selected" and time.monotonic() < stop_probes:
            echo_job = submit("gateway_icmp", icmp_probe, "gateway_icmp", gateway_selection["address"], processes)
            collect((echo_job,), min(stop_probes, time.monotonic() + 1.2))
            if pending.pop(echo_job, None):
                record({"target": "gateway_icmp", "status": "timeout", "utc": utc_now(),
                        "method": "ICMP / IcmpSendEcho", "family": "IPv4", "error": "parent_deadline"})
        else:
            record({"target": "gateway_icmp",
                    "status": "not_applicable" if gateway_selection["status"] == "not_applicable" else "not_measured",
                    "utc": utc_now(),
                    "error": "parent_deadline" if gateway_selection["status"] == "selected" else gateway_selection["reason"]})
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
    if gateway_selection is None:
        gateway_selection = select_gateway(metadata["gateways"], first_counts)
    if local_states["gateways"] == "ok" and gateway_selection["status"] != "selected":
        local_states["gateways"] = "unknown"
    if local_states["owners"] == "ok" and not sock_owners and saved.get("socks_port", {}).get("status") == "ok":
        local_states["owners"] = "unknown"
    local_ok = all(state in {"ok", "not_applicable"} for state in local_states.values())
    status = "cancelled" if interrupted else ("complete" if https_state == "complete" and local_ok else "partial")

    checks = [("start", first_counts), ("end", last_counts), ("metadata", metadata["gateways"]),
              ("metadata", metadata["owners"])]
    queries = [{**shareable(item), "phase": phase} for phase, item in checks]
    used = sum(sample.get("actual_bytes") or 0 for sample in samples)
    elapsed = time.monotonic() - wall_start
    details = {
        "tool_version": VERSION, "runtime": runtime_info(), "socks_owners": sock_owners,
        "gateways": gateway_rows, "gateway_selection": gateway_selection, "interface_usage": usage,
        "modules": {"https": https_state, **local_states},
        "windows_queries": queries, "application_bytes": used, "budget_bytes": LINE_BUDGET,
        "elapsed_seconds": elapsed, "local_time": datetime.fromisoformat(started).astimezone().isoformat(),
        "path_verification": "unknown", "mode": ingress_mode(ingress), "entry_method": ingress, "environment": environment,
        "parameter_id": parameter_id(settings), "timing_target_exceeded": elapsed > 45,
        "persistence": persistence,
    }
    try:
        details["diagnostic"] = read_analysis(store, {
            "id": run_id, "revision": profile["revision"], "settings": settings, "details": details,
            "start_utc": started, "mode": "quick", "status": status,
        }, samples)
    except (OSError, ValueError, sqlite3.Error) as error:
        details["diagnostic_error"] = type(error).__name__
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
            "windows_queries": queries, "gateway_selection": gateway_selection, "window": {k: v for k, v in usage.items() if k != "rows"},
            "persistence": persistence,
            "samples": [{key: sample[key] for key in ("target", "status", "error", "failure_stage", "stages")
                         if key in sample} for sample in samples],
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
    if not concise:
        if sock_owners:
            show("代理监听 PID（观察） " + " / ".join(map(str, sock_owners)) + "。节点仍待核验。")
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
             f" · 网关 {status_text(local_states['gateways'])} · 代理监听归属 {status_text(local_states['owners'])}")
        if usage["reason"]:
            show(reason_text(usage["reason"]))
        total = time.monotonic() - wall_start
        show(f"应用载荷 {used:,} / {LINE_BUDGET:,} B · {total:.1f} 秒")
        if total > 45:
            show("本次超过 45 秒目标，测量、清理和本地写入的状态见运行记录。")
        show(summary_text(status, samples, details))
        if report is not None:
            show(f"离线报告 {report}")
    return QuickResult(run_id, status, report, details, samples)


def open_path(path):
    if os.name == "nt":
        os.startfile(str(path))
    elif not webbrowser.open(path.as_uri()):
        raise OSError("未找到可打开报告的浏览器。")


def application(store, ui, command, notice=None, ingress=None):
    def history_actions(item, samples):
        return actions(store, ui, item, samples, VERSION)

    def result_actions(result):
        if result.run_id is None:
            return {}
        item = store.details(result.run_id)
        return history_actions(item, result.samples) if item else {}

    def run_interactive(profile, environment=None):
        return run_session(store, ui, profile, run_quick, open_path, result_actions, history_actions, environment,
                           ingress=ingress)

    def run_once(profile):
        return run_quick(store, {**profile, "run_ingress": ingress}, ui.write).exit_code

    if command == "quick":
        profile = store.latest_profile()
        if profile is not None and not read_preferences(store)["quick"]["reuse_recent"]:
            if not ui.interactive:
                ui.write("已关闭最近线路复用，请用 Start.cmd 选择线路后快测。")
                return 1
            try:
                profile = select_line(store, ui)
            except Back:
                profile = None
        if profile is None:
            notice = "没有选中的启用档案。请从 Start.cmd 新建、选择或启用档案。"
            if not ui.interactive:
                ui.write(notice)
                return 1
        elif not ui.interactive:
            return run_once(profile)
        elif run_interactive(profile) == "q":
            return 0
    while True:
        action, selected = main_menu(store, ui, notice)
        notice = None
        try:
            if action == "0":
                return 0
            if action == "1":
                if selected is None and not store.profiles():
                    selected = new_profile(store, ui)
                if selected is None:
                    notice = "请先选择或启用一个档案。"
                elif not ui.interactive:
                    return run_once(selected)
                elif run_interactive(selected) == "q":
                    return 0
            elif action == "2":
                profile = select_line(store, ui)
                notice = f"已选择 {profile['settings']['name']}。"
            elif action == "e":
                edit_environment(store, ui)
                notice = "当前接入环境已保存。"
            elif action == "3":
                temporary = manage_profiles(store, ui)
                if temporary is not None:
                    if run_interactive(temporary) == "q":
                        return 0
                    notice = "返回常用档案。再次快测前，请把代理客户端切回对应的线路和参数。"
            elif action == "4":
                report_menu(store, ui, open_path, history_actions)
            elif action == "5":
                tools_menu(store, ui, local_check, lambda: edit_thresholds(store, ui))
        except Back:
            continue
        except (OSError, ValueError, sqlite3.Error) as error:
            notice = str(error)


def main():
    parser = ArgumentParser(description="VPS NetLab 日常快测")
    parser.add_argument("--data-dir", type=Path, default=data_directory())
    parser.add_argument("--cli", action="store_true", help="直接进入命令行管理菜单")
    parser.add_argument("--web", action="store_true", help="打开本机浏览器管理")
    parser.add_argument("--port", type=int, default=0, help="本机管理端口，默认自动选")
    parser.add_argument("--no-browser", action="store_true", help="保留本机服务，稍后用 Start 打开")
    parser.add_argument("--ingress", choices=INGRESS, help="本次快测的本地代理入口")
    parser.add_argument("--plain", action="store_true", help="关闭颜色")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--once", action="store_true", help="快测结束后退出")
    modes.add_argument("--interactive", action="store_true", help="在重定向输入时也保留结果菜单")
    parser.add_argument("--compare-powershell", action="store_true", help="自检时对照 Windows 系统计数")
    parser.add_argument("command", nargs="?", choices=["start", "quick", "history", "report", "folder", "backup", "curl-info", "self-check", "serve-local"], default="start")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535 or args.cli and args.web:
        parser.error("管理端口应为 0–65535。请在 CLI 和网页模式中选一个。")
    interactive = True if args.interactive else False if args.once else None
    ui = Terminal(plain=args.plain, interactive=interactive)
    ui.write(f"VPS NetLab {VERSION}", "heading")
    if args.command == "curl-info":
        path = shutil.which("curl.exe" if os.name == "nt" else "curl")
        info = curl_diagnostics(path, ProcessGroup())
        ui.write("兼容性诊断（快测无需 curl） " + status_text(info["status"]))
        ui.write(" · ".join(str(value) for value in (info["path"], info["version"], info.get("exit")) if value is not None))
        return 0 if info["status"] == "ok" else 1
    try:
        if args.command == "self-check":
            ui.write("正在进行只读本地自检。")
            path, successful = local_check(args.data_dir, compare_powershell=args.compare_powershell)
            ui.write(f"有效网卡读取 {successful}/10。记录 {path}")
            return 0 if successful == 10 else 1
        store = Store(args.data_dir)
        notice = "数据库已升级。旧版私人备份保存在 backups/。" if store.migration_backup else None
        if args.command == "serve-local":
            from web_server import serve
            return serve(store, VERSION, run_quick, port=args.port)
        if args.command == "start" and not args.cli and (args.web or (
                sys.stdin.isatty() and sys.stdout.isatty() and not args.interactive and not args.once)):
            from web_server import launch
            launch(store.root, port=args.port, open_browser=not args.no_browser)
            return 0
        if args.command in ("start", "quick"):
            return application(store, ui, args.command, notice, args.ingress)
        if args.command == "history":
            history_menu(store, ui, open_path, lambda item, samples: actions(store, ui, item, samples, VERSION))
        elif args.command == "backup":
            ui.write(f"备份已保存 {create_backup(store.root, store.db)}")
        else:
            path = store.latest_report() if args.command == "report" else store.root
            if path:
                open_path(path)
            else:
                ui.write("暂无可打开的报告，历史菜单仍可查看 SQLite 记录。")
        return 0
    except (EOFError, KeyboardInterrupt):
        ui.write("已取消。")
        return 130
    except (OSError, ValueError, sqlite3.Error) as error:
        if (isinstance(error, OSError) and error.errno in {errno.EACCES, errno.EPERM, errno.EROFS}
                or getattr(error, "sqlite_errorcode", None) == getattr(sqlite3, "SQLITE_READONLY", 8)):
            ui.write("数据目录不可写。请解压到可写目录，或用 --data-dir 指定可写目录。", "error")
            return 1
        ui.write(f"NetLab 无法完成操作。{error}", "error")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
