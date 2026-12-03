"""Interactive navigation shared by Start and Quick."""
from pathlib import Path
import os
import sqlite3
from datetime import datetime

from data_menu import backup_menu, open_report, report_menu
from diagnostics import short_summary
from environment_ui import edit_environment, environment_fields
from history import display_bytes, display_number, display_ttfb, download_sample, local_stamp, partition_interfaces
from profile_delete import clean_reports, compact_database, delete_screen
from profile_ui import choose_profile, edit_profile, new_profile, prepare_variant
from profiles import protocol_label
from report import status_text, summary_text
from storage import import_alpha1
from terminal import Back


def context(ui, profile, environment=None):
    if profile is None:
        ui.write("当前没有选中的启用档案。", indent=2)
    else:
        config = profile["settings"]
        ui.fields((("当前线路", config["name"]), ("代理协议", protocol_label(config)),
                   ("本地代理端口", config["port"]), ("检测路径", "显式 SOCKS5")))
    if environment is not None:
        ui.fields(environment_fields(environment))


def main_menu(store, ui, notice):
    selected = store.latest_profile()
    ui.screen("主菜单", notice=notice)
    context(ui, selected, store.environment())
    if selected:
        recent = store.history({"profile": selected["id"]}, limit=1)
        if recent:
            record = recent[0]
            sample = download_sample(store.samples(record["id"]))
            date_text = local_stamp(record["start_utc"]).replace("T", " ")[:16]
            ui.fields((("最近测试", date_text), ("运行状态", status_text(record["status"])),
                       ("历史下载", display_number(sample.get("mbps"), "Mbps"))))
    ui.section("常用操作")
    action = ui.menu({"1": "快测当前线路", "2": "切换线路", "e": "设置接入环境", "4": "历史与报告",
                      "3": "管理档案", "5": "工具与设置", "0": "退出"}, "1", compact=True)
    return action, selected


def select_line(store, ui):
    profile = choose_profile(store, ui, active_only=True)
    ui.screen("确认实际代理")
    context(ui, profile)
    ui.write("请先在代理客户端手动选好对应线路。", indent=2)
    if ui.menu({"1": "已切换，使用此档案", "0": "返回"}, "0") != "1":
        raise Back
    store.select_profile(profile)
    return profile


def manage_profiles(store, ui):
    notice = None
    while True:
        ui.screen("管理档案", notice=notice)
        current = store.latest_profile()
        ui.field("当前档案", current["settings"]["name"] if current else "未选择")
        action = ui.menu({"1": "快捷建档", "2": "编辑档案", "3": "归档或恢复档案", "4": "复制已有档案",
                          "5": "临时参数测试", "6": "切换收藏", "7": "删除档案", "0": "返回"}, compact=True)
        try:
            if action == "0":
                return None
            if action == "1":
                new_profile(store, ui)
                notice = "档案已保存并选中。快测前请确认代理客户端中的实际线路。"
                continue
            profile = choose_profile(store, ui, active_only=action == "5")
            if action == "2":
                edit_profile(store, ui, profile)
                notice = "档案已保存。旧运行仍关联原配置。"
            elif action == "3":
                title = "归档" if profile["active"] else "恢复档案"
                ui.screen(title)
                ui.field("档案名称", profile["settings"]["name"])
                if ui.menu({"1": title, "0": "返回"}) == "1":
                    store.set_active(profile["id"], not profile["active"])
                    notice = "档案已归档，历史继续可读。" if profile["active"] else "档案已启用，可从主屏选择。"
            elif action == "4":
                prepare_variant(store, ui, profile)
                notice = "副本已保存。可从主屏选择副本。"
            elif action == "5":
                return prepare_variant(store, ui, profile, temporary=True)
            elif action == "6":
                notice = "已收藏。" if store.toggle_favorite(profile) else "已取消收藏。"
            else:
                notice = delete_screen(store, ui, profile)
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
        menu.update({"5": "空间管理", "0": "返回"})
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
                message = f"本地自检完成，10 次网卡读取中 {count} 次有效。"
            elif choice == "3":
                default = os.environ.get("LOCALAPPDATA")
                default = str(Path(default) / "VPS-NetLab") if default else ""
                ui.screen("导入旧档案", "将旧档案和报告复制到当前空数据目录。")
                source = ui.ask("alpha.1 数据目录", default, back=True)
                if source:
                    import_alpha1(Path(source.strip('"')), store)
                    message = "旧档案和报告已导入，原文件保留。"
            elif choice == "4" and extra:
                message = extra()
            elif choice == "5":
                ui.screen("空间管理", "整理 SQLite 会回收空闲页。私人备份和脱敏包仍可从原目录读取。")
                action = ui.menu({"1": "整理 SQLite", "2": "重试清理已删除历史的报告", "0": "返回"})
                if action == "1":
                    message = f"数据库已整理，收回 {display_bytes(compact_database(store))}。"
                elif action == "2":
                    message = f"仍待清理的报告 {clean_reports(store)} 个。"
        except Back:
            continue
        except (OSError, ValueError, sqlite3.Error) as error:
            message = str(error)


def result_screen(ui, profile, result, notice):
    role = "ok" if result.status == "complete" else "warn" if result.status != "failed" else "error"
    ui.screen("本次快测", notice=notice)
    ui.write(status_text(result.status), role, indent=2)
    ui.field("当前线路", profile["settings"]["name"])
    if not result.details:
        ui.field("原因", result.error or "详细测量数据不可用。")
        return
    details = result.details
    download = download_sample(result.samples)
    echo = next((sample for sample in result.samples if sample["target"] == "gateway_icmp"), {})
    ui.fields((("应用下载", display_number(download.get("mbps"), "Mbps")),
               ("首字节响应", display_ttfb(download)),
               ("本地网关响应", display_number(echo.get("rtt_ms"), "ms", 1,
                                               missing=status_text(echo.get("status", "not_measured"))))))
    ui.write(summary_text(result.status, result.samples, details), indent=2)
    if data := details.get("diagnostic"):
        ui.section("历史性能参考")
        ui.write(short_summary(data), indent=2)


def result_details(ui, result):
    details = result.details
    ui.screen("本次测量详情")
    ui.fields((("检测路径", "显式 SOCKS5，节点未核验"), *environment_fields(details.get("environment") or {})))
    usage = details.get("interface_usage") or {}
    ui.fields((("网卡采样窗", display_number(usage.get("seconds"), "秒")),
               ("实收应用载荷", display_bytes(details.get("application_bytes"))),
               ("应用载荷预算", display_bytes(details.get("budget_bytes")))))
    modules = details.get("modules") or {}
    if modules:
        ui.section("各模块状态")
        ui.fields((title, status_text(modules[key])) for key, title in (
            ("https", "HTTPS"), ("counters", "网卡计数"), ("gateways", "网关信息"), ("owners", "监听归属")))
    gateways = details.get("gateways") or []
    physical, _ = partition_interfaces(usage.get("rows", []), {row["id"] for row in gateways},
                                       {row["index"] for row in gateways if row["index"]})
    if physical:
        ui.section("本机有效接口")
        ui.table(("编号", "网卡", "接收", "发送"), [
            (i, row["name"], display_number(row["rx_mbps"], "Mbps"), display_number(row["tx_mbps"], "Mbps"))
            for i, row in enumerate(physical[:2], 1)])
    ui.write("首字节响应以毫秒计。网卡统计涵盖本机全部流量，采样窗单独计算。", indent=2)
    ui.write("本地网关 ICMP 用于观察响应。未响应时仍可检查 HTTPS 结果。", indent=2)
    ui.menu({"0": "返回"})


def run_session(store, ui, profile, run, open_path, extra=None, history_extra=None, environment=None):
    while True:
        selected_environment = store.environment() if environment is None else environment
        ui.screen("正在快测", datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S"))
        context(ui, profile, selected_environment)
        ui.section("检测进度")
        progress = lambda text: ui.write(text, indent=2)
        result = run(store, profile, progress, concise=True, environment=selected_environment)
        environment = None
        notice = None
        while True:
            result_screen(ui, profile, result, notice)
            notice = None
            options = {"1": "打开本次报告", "2": "再测一次", "3": "切换线路再测", "4": "历史与报告",
                       "d": "测量详情", "m": "更多操作", "0": "返回主菜单", "q": "退出"}
            action = ui.menu(options, "0", compact=True)
            if action in {"0", "q"}:
                return action
            if action == "1":
                notice = open_report(result.report, open_path)
            elif action == "2":
                ui.screen("再测一次", "将使用当前接入环境生成一条新运行记录。")
                choice = ui.menu({"1": "开始新快测", "e": "覆写本次环境", "0": "返回结果"})
                if choice == "1":
                    break
                if choice == "e":
                    try:
                        environment = edit_environment(store, ui, once=True)
                        break
                    except Back:
                        continue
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
            elif action == "d":
                result_details(ui, result)
            elif action == "m":
                actions = extra(result) if extra else {}
                if profile.get("template_revision") and result.run_id:
                    def save():
                        ui.screen("保存为常用变体")
                        settings = {**profile["settings"],
                                    "name": ui.ask("档案名称", profile["settings"]["name"] + " 变体", back=True)}
                        if ui.menu({"1": "保存", "0": "取消"}) == "1":
                            store.save_profile(settings, None, select=False)
                            return "已保存常用变体，原常用档案仍为当前选择。"
                        return None
                    actions["s"] = ("保存为常用变体", save)
                ui.screen("更多操作")
                selected = ui.menu({**{key: label for key, (label, _) in actions.items()}, "0": "返回"})
                if selected != "0":
                    try:
                        notice = actions[selected][1]()
                    except Back:
                        continue
                    except (OSError, ValueError, sqlite3.Error) as error:
                        notice = str(error)
