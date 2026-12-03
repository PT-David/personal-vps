"""Interactive navigation shared by Start and Quick."""
from pathlib import Path
import os
import sqlite3

from data_menu import backup_menu, open_report, report_menu
from diagnostics import short_summary
from history import download_sample, local_stamp, metric, partition_interfaces
from profile_ui import choose_profile, edit_profile, new_profile
from profiles import protocol_label
from report import status_text, summary_text
from storage import import_alpha1
from terminal import Back


def context(profile):
    if profile is None:
        return "当前没有选中的启用档案。"
    config = profile["settings"]
    return (f"{config['name']}  ·  {protocol_label(config)}\n"
            f"本地 SOCKS {config['port']}  ·  TUN {config.get('tun') or '未知'}  ·  节点未核验")


def main_menu(store, ui, notice):
    selected = store.latest_profile()
    ui.screen("主菜单", context(selected), notice)
    if selected:
        recent = store.history({"profile": selected["id"]}, limit=1)
        if recent:
            record = recent[0]
            sample = download_sample(store.samples(record["id"]))
            date_text = local_stamp(record["start_utc"]).replace("T", " ")[:16]
            suffix = " · 旧配置" if record["revision"] != selected["revision"] else ""
            ui.field("最近测试", f"{date_text} · {status_text(record['status'])}{suffix}")
            if sample.get("mbps") is not None:
                ui.field("应用下载", f"{metric(sample['mbps'])} Mbps")
            ui.write()
    action = ui.menu({"1": "快测当前线路", "2": "切换线路", "3": "管理档案", "4": "历史与报告",
                      "5": "工具与设置", "0": "退出"}, "1")
    return action, selected


def select_line(store, ui):
    profile = choose_profile(store, ui, active_only=True)
    ui.screen("确认实际代理", context(profile))
    ui.write("请先在代理客户端手动选好对应线路。", indent=2)
    if ui.menu({"1": "已切换，使用此档案", "0": "返回"}, "0") != "1":
        raise Back
    store.select_profile(profile)
    return profile


def manage_profiles(store, ui):
    notice = None
    while True:
        ui.screen("管理档案", context(store.latest_profile()), notice)
        action = ui.menu({"1": "快捷建档", "2": "编辑现有档案", "3": "启用或停用档案", "0": "返回"}, "0")
        try:
            if action == "0":
                return
            if action == "1":
                new_profile(store, ui)
                notice = "档案已保存并选中。快测前请确认代理客户端中的实际线路。"
            elif action == "2":
                edit_profile(store, ui, choose_profile(store, ui))
                notice = "档案已保存。旧运行继续关联原配置。"
            else:
                profile = choose_profile(store, ui)
                title = "停用" if profile["active"] else "启用"
                ui.screen(f"{title}档案", profile["settings"]["name"])
                if ui.menu({"1": title, "0": "返回"}, "0") == "1":
                    store.set_active(profile["id"], not profile["active"])
                    notice = f"档案已{title}，历史记录可继续查看。"
        except Back:
            notice = "已返回，档案未更改。"
        except (OSError, ValueError, sqlite3.Error) as error:
            notice = str(error)


def tools_menu(store, ui, local_check, extra=None):
    message = None
    while True:
        ui.screen("工具与设置", notice=message)
        menu = {"1": "私人备份与恢复", "2": "只读本地自检", "3": "导入 alpha.1 档案"}
        if extra:
            menu["4"] = "诊断参考阈值"
        menu["0"] = "返回"
        choice = ui.menu(menu)
        message = None
        try:
            if choice == "0":
                return
            if choice == "1":
                message = backup_menu(store, ui)
            elif choice == "2":
                ui.screen("只读本地自检", "结果留在本机 logs 目录。")
                _, count = local_check(store.root)
                message = f"本地自检已完成 · 有效网卡读取 {count}/10"
            elif choice == "3":
                default = os.environ.get("LOCALAPPDATA")
                default = str(Path(default) / "VPS-NetLab") if default else ""
                ui.screen("导入旧档案", "将旧档案和报告复制到当前空数据目录。")
                source = ui.ask("alpha.1 数据目录", default, back=True)
                if source:
                    import_alpha1(Path(source.strip('"')), store)
                    message = "旧档案和报告已导入，原文件保留。"
            elif extra:
                message = extra()
        except Back:
            continue
        except (OSError, ValueError, sqlite3.Error) as error:
            message = str(error)


def result_screen(ui, profile, result, notice):
    role = "ok" if result.status == "complete" else "warn" if result.status != "failed" else "error"
    ui.screen("本次快测", context(profile), notice)
    ui.write(f"[{status_text(result.status)}]", role, indent=2)
    if not result.details:
        ui.field("原因", result.error or "快测无法启动。")
        return
    details = result.details
    modules = details["modules"]
    ui.field("检查", " · ".join(f"{title} {status_text(modules[key])}" for key, title in (
        ("https", "HTTPS"), ("counters", "网卡"), ("gateways", "网关"), ("owners", "监听归属")
    )))
    download = download_sample(result.samples)
    ui.section("应用测量")
    ui.field("有效下载", f"{metric(download.get('mbps'))} Mbps · {status_text(download.get('status', 'not_measured'))}")
    ui.field("TTFB／总耗时", f"{metric(download.get('ttfb_s'), 3)}／{metric(download.get('total_s'), 3)} 秒")
    ui.field("应用载荷", f"{details['application_bytes']:,} / {details['budget_bytes']:,} B")
    data = details.get("diagnostic")
    if data:
        ui.field("套餐参考比", f"{metric(data['nominal_percent'], 1)} %")
    ui.section("本地观察")
    usage = details["interface_usage"]
    gateways = details.get("gateways") or []
    physical, _ = partition_interfaces(usage["rows"], {row["id"] for row in gateways},
                                       {row["index"] for row in gateways if row["index"]})
    ui.field("网卡窗口", f"{metric(usage.get('seconds'))} 秒 · {status_text(usage['status'])}")
    for row in physical[:3]:
        ui.field(row["name"], f"RX {metric(row['rx_mbps'])} Mbps · TX {metric(row['tx_mbps'])} Mbps")
    echo = next((sample for sample in result.samples if sample["target"] == "gateway_icmp"), {})
    rtt = echo.get("rtt_ms")
    gateway_text = f"{metric(rtt, 1)} ms RTT" if rtt is not None else status_text(echo.get("status", "not_measured"))
    if echo.get("wall_s") is not None:
        gateway_text += f" · 调用 {metric(echo['wall_s'], 3)} 秒"
    ui.field("网关 ICMP", gateway_text)
    ui.section("下一步")
    ui.write(summary_text(result.status, result.samples, details), indent=2)
    if data:
        ui.write(short_summary(data), indent=2)


def run_session(store, ui, profile, run, open_path, extra=None, history_extra=None):
    while True:
        ui.screen("正在快测", context(profile))
        progress = lambda text: ui.write(text, indent=2)
        result = run(store, profile, progress, concise=True)
        notice = None
        while True:
            result_screen(ui, profile, result, notice)
            notice = None
            options = {"1": "打开本次报告", "2": "再测一次", "3": "切换线路再测", "4": "历史与报告",
                       "5": "返回主菜单"}
            actions = extra(result) if extra else {}
            options.update({key: label for key, (label, _) in actions.items()})
            options["0"] = "退出"
            action = ui.menu(options, "5")
            if action in {"0", "5"}:
                return action
            if action == "1":
                notice = open_report(result.report, open_path)
            elif action == "2":
                ui.screen("再测一次", "确认后会启动一次新的快测，并产生新运行记录。")
                if ui.menu({"1": "开始新快测", "0": "返回结果"}, "0") == "1":
                    break
            elif action == "3":
                try:
                    profile = select_line(store, ui)
                    break
                except Back:
                    notice = "已返回，本次不会追加测量。"
                except ValueError as error:
                    notice = str(error)
            elif action == "4":
                report_menu(store, ui, open_path, history_extra)
            else:
                notice = actions[action][1]()
