"""Interactive navigation shared by Start and Quick."""
from pathlib import Path
import os
import sqlite3
from datetime import datetime

from data_menu import backup_menu, open_report, report_menu, samples_menu
from environment_ui import edit_environment, environment_fields
from history import display_bytes, display_number, download_sample, local_stamp
from preferences import read_preferences
from profile_delete import clean_reports, compact_database, delete_screen
from profile_ui import FIELDS, choose_profile, edit_profile, new_profile, prepare_variant
from profiles import protocol_label
from quick_summary import quick_summary
from report import status_text
from storage import import_alpha1
from run_context import current_ingress, ingress_label, resolve_ingress, tun_label
from terminal import Back


def context(ui, profile, environment=None):
    if profile is None:
        ui.write("当前没有选中的启用档案。", indent=2)
    else:
        config = profile["settings"]
        ui.fields((("当前线路", config["name"]), ("代理协议", protocol_label(config)),
                   ("本地代理", f"127.0.0.1:{config['port']}（"
                                f"{ingress_label(resolve_ingress(config, profile.get('run_ingress')))}）"),
                   ("节点身份", "未核验")))
    if environment is not None:
        ui.fields(environment_fields(environment))


def main_menu(store, ui, notice):
    selected = store.latest_profile()
    ui.screen("主菜单", notice=notice)
    if selected is not None:
        default = read_preferences(store)["quick"]["ingress"]
        selected = {**selected, "run_ingress": current_ingress(store, selected, default)}
    context(ui, selected, store.environment())
    if selected:
        recent = store.history({"profile": selected["id"]}, limit=1)
        if recent:
            record = recent[0]
            sample = download_sample(store.samples(record["id"]))
            date_text = local_stamp(record["start_utc"]).replace("T", " ")[:16]
            ui.fields((("最近测试", f"{date_text}  {status_text(record['status'])}"),
                       ("历史下载", display_number(sample.get("mbps"), "Mbps"))))
    ui.write()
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


RESULT_OPTIONS = {
    "1": "打开本次报告", "2": "再测一次", "3": "切换线路再测", "4": "历史与报告",
    "d": "测量详情", "m": "更多操作", "0": "返回主菜单", "q": "退出",
}


def result_screen(ui, profile, result, notice):
    summary = quick_summary(profile, result.details, result.samples, result.status)
    overview = {row["label"]: row["value"] for row in summary["overview"]}
    sections = {section["id"]: {row["label"]: row["value"] for row in section["fields"]}
                for section in summary["sections"]}
    role = "ok" if result.status == "complete" else "error" if result.status == "failed" else "warn"
    ui.screen("本次快测", notice=notice)
    ui.write(summary["headline"], role, indent=2)
    verdict = result.error or summary["verdict"]
    ui.write(verdict, indent=2)
    if result.details:
        reference = sections["history"]
        history_count = reference["有效样本"]
        history_value = reference["历史中位数"]
        history = "没有可比较的样本" if history_count in {"未记录", "0"} else f"{history_count} 次 / {history_value}"
        # Keep useful actions in the viewport. The complete summary remains under Details.
        essential = [("应用下载", overview["应用下载"]), ("首字节响应", overview["首字节响应"]),
                     ("本地网关 RTT", overview["本地网关 RTT"]),
                     ("代理 TCP", sections["local"]["代理 TCP 端口"]), ("HTTPS 检测", overview["HTTPS 检测"])]
        if summary["facts"].get("download_failure_stage"):
            essential.append(("下载失败阶段", summary["facts"]["download_failure_stage"]))
        optional = [
            ("历史性能参考", history), ("声明线路", overview["声明线路"]), ("代理协议", overview["代理协议"]),
            ("检测时间", overview["检测时间"]), ("整次耗时", overview["整次耗时"]),
            ("接入网络", overview["接入网络"]), ("TUN 声明", overview["TUN 声明"]),
            ("本地代理", overview["本地代理"]),
        ]
        scope = "单次快测反映该时刻。高峰表现需持续观察。"
        # Header, verdict, navigation, prompt, and the scope text consume the remaining rows.
        heading_rows = 4 + ui.text_lines(verdict)
        if notice:
            heading_rows += ui.text_lines(notice)
        budget = ui.height - heading_rows - len(RESULT_OPTIONS) - 4 - ui.text_lines(scope)
        included = []
        for field in essential + optional:
            cost = ui.field_lines(*field)
            if (field in essential and ui.height >= 20) or budget >= cost:
                included.append(field)
                budget -= cost
        ui.fields(included)
        if ui.height >= 20:
            ui.write(scope, indent=2)
    else:
        ui.fields((("声明线路", overview["声明线路"]), ("HTTPS 检测", overview["HTTPS 检测"])))
    return summary


def result_details(ui, result, summary):
    while True:
        ui.screen("本次快测 / 测量详情", summary["scope"])
        options = {str(i): section["title"] for i, section in enumerate(summary["sections"], 1)}
        choice = ui.menu({**options, "e": "逐请求证据", "0": "返回结果"})
        if choice == "0":
            return
        if choice == "e":
            samples_menu(ui, result.samples)
            continue
        section = summary["sections"][int(choice) - 1]
        pages = []
        current = []
        remaining = max(3, ui.height - 10)
        available = remaining
        for field in section["fields"]:
            pair = (field["label"], field["value"])
            cost = ui.field_lines(*pair)
            if current and cost > remaining:
                pages.append(current)
                current, remaining = [], available
            current.append(pair)
            remaining -= cost
        pages.append(current)
        page = 0
        while True:
            ui.screen("测量详情 / " + section["title"],
                      f"{page + 1}/{len(pages)} 页" if len(pages) > 1 else None)
            ui.fields(pages[page])
            navigation = {}
            if page:
                navigation["p"] = "上一页"
            if page + 1 < len(pages):
                navigation["n"] = "下一页"
            choice = ui.menu({**navigation, "0": "返回详情目录"})
            if choice == "0":
                break
            page += 1 if choice == "n" else -1


def repeat_menu(store, ui, previous, previous_environment):
    current = store.latest_profile()
    current_environment = store.environment()
    ui.screen("再测一次", "请在代理客户端确认实际线路、入口及 TUN。")
    if current:
        default = read_preferences(store)["quick"]["ingress"]
        method = current_ingress(store, current, default)
        fields = [("线路", previous["settings"]["name"], current["settings"]["name"]),
                  ("检测方式", ingress_label(previous["run_ingress"]), ingress_label(method)),
                  ("接入网络", previous_environment.get("network_name"), current_environment.get("network_name")),
                  ("TUN", tun_label(previous_environment.get("tun")), tun_label(current_environment.get("tun")))]
        fields.extend((FIELDS[key][0], previous["settings"].get(key), current["settings"].get(key))
                      for key in ("protocol", "port", "transport", "hy2_up_mbps", "hy2_down_mbps", "hy2_congestion",
                                  "transport_tag", "entry", "entry_port", "entry_allowed"))
        differences = [(label, f"上次 {old if old is not None else '未知'} → 当前 {new if new is not None else '未知'}")
                       for label, old, new in fields if old != new]
        if previous["id"] != current["id"] and previous["settings"]["name"] == current["settings"]["name"]:
            differences.insert(0, ("线路", "当前为另一条同名线路。"))
        if differences:
            ui.fields(differences)
        elif previous["revision"] != current["revision"]:
            ui.write("当前档案版本已变化。可按上次快照复测。", indent=2)
    choices = {"1": "确认已恢复上次条件，按上次复测"}
    if current:
        choices.update({"2": "确认当前条件，开始新快测", "e": "临时覆写当前接入环境"})
    return ui.menu({**choices, "0": "返回结果"}), current


def run_session(store, ui, profile, run, open_path, extra=None, history_extra=None, environment=None, *, ingress=None):
    while True:
        default = read_preferences(store)["quick"]["ingress"]
        requested = profile.get("run_ingress") if profile.get("repeat_run_id") else ingress
        actual_ingress = current_ingress(store, profile, default, requested)
        profile = {**profile, "run_ingress": actual_ingress}
        selected_environment = store.environment() if environment is None else environment
        ui.screen("正在快测", datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S"))
        context(ui, profile, selected_environment)
        ui.section("检测进度")
        def progress(text):
            ui.write(text, "heading" if text.startswith("第") or text.startswith("正在") else None, indent=2)

        result = run(store, profile, progress, concise=True, environment=selected_environment)
        environment = None
        notice = None
        while True:
            summary = result_screen(ui, profile, result, notice)
            notice = None
            action = ui.menu(RESULT_OPTIONS, "0")
            if action in {"0", "q"}:
                return action
            if action == "1":
                notice = open_report(result.report, open_path)
            elif action == "2":
                choice, current = repeat_menu(store, ui, profile, selected_environment)
                if choice == "1":
                    try:
                        if result.run_id and store.details(result.run_id):
                            profile, environment = store.prepare_repeat(result.run_id)
                        else:
                            ingress, environment = actual_ingress, selected_environment
                    except (ValueError, LookupError) as error:
                        notice = str(error)
                        continue
                    break
                if choice == "2":
                    profile, ingress = current, None
                    break
                if choice == "e":
                    try:
                        environment = edit_environment(store, ui, once=True)
                        profile, ingress = current, None
                        break
                    except Back:
                        continue
            elif action == "3":
                try:
                    profile = select_line(store, ui)
                    ingress = None
                    break
                except Back:
                    notice = "已返回，本次不会追加测量。"
                except ValueError as error:
                    notice = str(error)
            elif action == "4":
                report_menu(store, ui, open_path, history_extra)
            elif action == "d":
                result_details(ui, result, summary)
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
