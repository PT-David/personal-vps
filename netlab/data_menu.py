"""Portable history, report and backup screens."""
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
import sqlite3

from backup import create_backup, restore_backup
from environment_ui import environment_fields
from history import display_bytes, display_number, display_ttfb, download_sample, local_stamp
from run_context import effective_environment, ENTRY_METHOD, ingress_label, recorded_ingress
from profiles import protocol_label
from report import status_text, target_text
from terminal import Back


FILTERS = {"device": "VPS 设备", "line": "线路", "node": "节点", "protocol": "协议",
           "date": "本地日期", "status": "状态", "revision": "配置版本", "clear": "清除筛选"}
RUN_STATES = ("complete", "partial", "cancelled", "interrupted", "running", "not_measured", "failed")


def open_report(path, open_path):
    if not path or not path.is_file():
        return "报告缺失或未保存。可继续查看历史中的测量证据。"
    try:
        open_path(path)
    except OSError:
        return "无法打开报告。可以从数据目录查看 HTML。"
    return "已打开报告。"


def filter_history(store, filters, ui):
    key = ui.choose("筛选条件", FILTERS, "line")
    if key == "clear":
        filters.clear()
    elif key == "status":
        ui.screen("筛选运行状态")
        values = {state: status_text(state) for state in RUN_STATES}
        filters[key] = ui.choose("运行状态", values, filters.get(key, "complete"))
    elif key == "date":
        ui.screen("筛选本地日期")
        def parse(value):
            return date.fromisoformat(value) if value else None

        start = ui.ask("起始日期（YYYY-MM-DD）", "", parse, back=True)
        end = ui.ask("结束日期（含，YYYY-MM-DD）", "", parse, back=True)
        if start and end and end < start:
            return "结束日期早于起始日期，筛选未改变。"
        for field, day in (("on_or_after", start), ("before", end + timedelta(days=1) if end else None)):
            if day:
                filters[field] = datetime.combine(day, time.min).astimezone(timezone.utc).isoformat(timespec="milliseconds")
            else:
                filters.pop(field, None)
    else:
        choices = store.history_choices(key)
        if not choices:
            return "历史中没有此项已知值。"
        labels = {value: f"{label}（版本 {value[:8]}）" if key == "revision" else label
                  for value, label in choices.items()}
        ui.screen("筛选" + FILTERS[key])
        filters[key] = ui.choose(FILTERS[key], labels, filters.get(key, next(iter(labels))))
    return None


def sample_duration(sample):
    if sample.get("target", "").endswith("icmp"):
        return "不适用"
    return display_number(sample.get("total_s", sample.get("wall_s")), "秒", 3)


def sample_detail(ui, sample):
    url = sample.get("target_url")
    is_https = sample.get("target") in {"exit_trace", "https_small", "https_small_32k", "https_download"}
    ui.screen(target_text(sample["target"]))
    ui.fields((("检测结果", status_text(sample["status"])),
               ("实收数据", display_bytes(sample.get("actual_bytes"), missing="未测" if is_https else "不适用")),
               ("请求耗时", sample_duration(sample)), ("首字节响应", display_ttfb(sample)),
               ("有效应用吞吐", display_number(sample.get("mbps"), "Mbps")),
               ("真实 ICMP 响应", display_number(sample.get("rtt_ms"), "ms", 1))))
    if url:
        domain = urlsplit(url).hostname
        ui.fields((("检测目标", "Cloudflare" if domain == "speed.cloudflare.com" else domain or "未知"),
                   ("目标域名", domain or "未知"), ("请求载荷上限", display_bytes(sample.get("expected_bytes"), missing="未固定" if sample["target"] == "exit_trace" else "未记录")),
                   ("HTTP 状态", sample.get("http") or "未取得"),
                   ("代理入口方式", ingress_label(sample["entry_method"]) if sample.get("entry_method") else
                    ENTRY_METHOD if "SOCKS5" in (sample.get("method") or "") else "未知")))
    family_label = "出口观察 IP 版本" if sample["target"] == "exit_trace" else "目标 IP 版本"
    ui.field(family_label, sample.get("family") or "未知")
    if sample.get("failure_stage_label"):
        ui.field("未完成阶段", sample["failure_stage_label"])
    if sample.get("error"):
        ui.field("原因", sample["error"])
    if ui.menu({"e": "原始证据", "0": "返回"}, compact=True) == "e":
        ui.screen("单项原始证据")
        for label, value in (("样本 ID", sample.get("sample_id")), ("UTC", sample.get("utc")),
                             ("完整目标 URL", url), ("测量方法", sample.get("method")),
                             ("调用耗时", display_number(sample.get("wall_s"), "秒", 3)),
                             ("ICMP 状态码", sample.get("icmp_code")), ("出口地区", sample.get("country")),
                             ("出口边缘", sample.get("edge"))):
            ui.field(label, value if value is not None else "未记录")
        ui.menu({"0": "返回"})


def samples_menu(ui, samples):
    page = 0
    while True:
        size = max(1, min(9, (ui.height - 10) // (5 if ui.width < 62 or ui.console is None else 2)))
        visible = samples[page * size:(page + 1) * size]
        ui.screen("逐请求证据")
        ui.field("页码", page + 1)
        if not visible:
            ui.write("未保存逐请求样本。", indent=2)
        ui.table(("编号", "检测项目", "结果", "实收数据", "请求耗时"), [
            (i, target_text(sample["target"]), status_text(sample["status"]),
             display_bytes(sample.get("actual_bytes"), missing="未测" if sample.get("target_url") else "不适用"),
             sample_duration(sample)) for i, sample in enumerate(visible, 1)], card_below=62, numeric=("实收数据", "请求耗时"))
        choices = {}
        if page:
            choices["p"] = "上一页"
        if (page + 1) * size < len(samples):
            choices["n"] = "下一页"
        choice = ui.menu({**choices, "0": "返回"}, label="输入样本编号或命令",
                         direct={str(i) for i in range(1, len(visible) + 1)})
        if choice == "0":
            return
        if choice in {"p", "n"}:
            page += 1 if choice == "n" else -1
        else:
            sample_detail(ui, visible[int(choice) - 1])


def show_history_run(store, run_id, ui, open_path, extra=None):
    item = store.details(run_id)
    if not item:
        return
    settings = item["settings"]
    samples = store.samples(run_id)
    environment = effective_environment(item)
    note = None
    while True:
        ui.screen("运行详情", notice=note)
        note = None
        ui.fields((("时间", local_stamp(item["start_utc"]).replace("T", " ")[:19]),
                   ("运行状态", status_text(item["status"])), ("线路", settings.get("name") or "未知"),
                   ("协议", protocol_label(settings)), ("VPS 设备", settings.get("device_name") or "未知"),
                   ("节点", settings.get("node_name") or "未设置"),
                   ("参数版本", settings.get("variant_note") or ("临时变体" if item["details"].get("temporary_variant") else "档案快照")),
                   *environment_fields(environment),
                   ("检测路径", ingress_label(recorded_ingress(item["details"])))))
        download = download_sample(samples)
        ui.fields((("应用下载", display_number(download.get("mbps"), "Mbps")),
                   ("首字节响应", display_ttfb(download)),
                   ("实收数据", display_bytes(download.get("actual_bytes"))),
                   ("请求耗时", sample_duration(download))))
        options = {"o": "打开此报告", "d": "查看逐请求证据", "i": "运行证据", "m": "更多操作", "0": "返回"}
        action = ui.menu(options, compact=True)
        if action == "0":
            return
        if action == "o":
            note = open_report(store.report_file(item["report"]), open_path)
        elif action == "d":
            samples_menu(ui, samples)
        elif action == "i":
            ui.screen("运行证据")
            ui.field("运行 ID", item["id"])
            ui.field("配置快照 ID", item["revision"])
            ui.field("环境记录来源", environment.get("source") or "未知")
            ui.field("节点证据", "已核验" if item["details"].get("path_verification") == "verified" else "未核验")
            ui.field("网卡采样窗", display_number(item["details"].get("interface_usage", {}).get("seconds"), "秒"))
            ui.menu({"0": "返回"})
        else:
            handlers = extra(item, samples) if extra else {}
            ui.screen("更多操作")
            choice = ui.menu({**{key: title for key, (title, _) in handlers.items()}, "0": "返回"})
            if choice != "0":
                note = handlers[choice][1]()


def filter_values(store, filters):
    for key, selected in filters.items():
        if key == "status":
            yield FILTERS[key], status_text(selected)
        elif key in {"on_or_after", "before"}:
            day = datetime.fromisoformat(selected).astimezone().date()
            yield "起始日期" if key == "on_or_after" else "结束日期", str(day if key == "on_or_after" else day - timedelta(days=1))
        else:
            yield FILTERS[key], store.history_choices(key).get(selected, "未知")


def history_menu(store, ui, open_path, extra=None):
    filters = {}
    page = 0
    note = None
    while True:
        size = max(1, min(8, (ui.height - 11) // (7 if ui.width < 74 or ui.console is None else 2)))
        items = store.history(filters, limit=size + 1, offset=page * size)
        visible = items[:size]
        ui.screen("最近运行", notice=note)
        ui.fields((("页码", page + 1), ("当前筛选", "已启用，按 f 查看" if filters else "全部")))
        note = None
        rows = []
        for index, item in enumerate(visible, 1):
            settings = item["settings"]
            sample = download_sample(store.samples(item["id"]))
            rows.append((index, local_stamp(item["start_utc"]).replace("T", " ")[:16],
                         settings.get("name") or "未知", protocol_label(settings),
                         display_number(sample.get("mbps"), "Mbps"), display_ttfb(sample), status_text(item["status"])))
        ui.table(("编号", "时间", "线路", "协议", "下载", "响应", "状态"), rows, card_below=74, numeric=("下载", "响应"))
        if not rows:
            ui.write("没有符合条件的记录。", indent=2)
        labels = {"f": "筛选"}
        if len(items) > size:
            labels["n"] = "下一页"
        if page:
            labels["p"] = "上一页"
        labels["0"] = "返回"
        choice = ui.menu(labels, label="输入运行编号或命令",
                         direct={str(index) for index in range(1, len(visible) + 1)})
        if choice == "0":
            return
        if choice == "f":
            try:
                ui.screen("历史筛选", "筛选条件可叠加。")
                if filters:
                    ui.fields(filter_values(store, filters))
                else:
                    ui.field("当前筛选", "全部")
                note = filter_history(store, filters, ui)
                page = 0
            except Back:
                continue
        elif choice == "n":
            page += 1
        elif choice == "p":
            page -= 1
        else:
            show_history_run(store, visible[int(choice) - 1]["id"], ui, open_path, extra)


def report_menu(store, ui, open_path, extra=None):
    note = None
    while True:
        ui.screen("历史与报告", notice=note)
        choice = ui.menu({"1": "最近运行与筛选", "2": "打开最新报告", "3": "打开数据目录", "0": "返回"}, "1")
        note = None
        if choice == "0":
            return
        if choice == "1":
            history_menu(store, ui, open_path, extra)
        elif choice == "2":
            note = open_report(store.latest_report(), open_path)
        else:
            try:
                open_path(store.root)
                note = "已打开数据目录。"
            except OSError:
                note = "无法打开数据目录。"


def backup_menu(store, ui):
    ui.screen("私人备份与恢复", "备份包含完整本地档案与报告，供恢复使用。")
    choice = ui.menu({"1": "创建私人备份", "2": "恢复到独立目录", "0": "返回"}, "1")
    try:
        if choice == "1":
            archive = create_backup(store.root, store.db)
            return f"私人备份已保存到 backups/{archive.name}"
        if choice == "2":
            candidates = sorted((store.root / "backups").glob("*.zip"),
                                key=lambda path: path.stat().st_mtime, reverse=True)
            source = ui.ask("备份 ZIP 路径", str(candidates[0]) if candidates else "", back=True)
            if not source:
                return None
            target = ui.ask("独立恢复目录（尚不存在）", str(store.root.with_name(store.root.name + "-恢复")), back=True)
            ui.section("确认恢复")
            ui.field("备份", Path(source.strip('"')).name)
            ui.field("目标", target)
            if ui.menu({"1": "恢复到上述新目录", "0": "取消"}, "0") == "1":
                path = restore_backup(Path(source.strip('"')), Path(target.strip('"')))
                return f"已恢复到独立目录 {path.name}。"
    except (OSError, ValueError, sqlite3.Error) as error:
        return f"备份或恢复未完成。{error}"
    return None
