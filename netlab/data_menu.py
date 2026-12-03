"""Portable history, report and backup screens."""
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
import sqlite3

from backup import create_backup, restore_backup
from history import local_stamp, metric
from profiles import protocol_label
from report import status_text, target_text
from terminal import Back


FILTERS = {"device": "VPS／设备", "line": "线路", "node": "节点", "protocol": "协议",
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
        values = {state: status_text(state) for state in RUN_STATES}
        filters[key] = ui.choose("运行状态", values, filters.get(key, "complete"))
    elif key == "date":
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
        labels = {value: f"{label} · {value[:8]}" if key == "revision" else label
                  for value, label in choices.items()}
        filters[key] = ui.choose(FILTERS[key], labels, filters.get(key, next(iter(labels))))
    return None


def show_history_run(store, run_id, ui, open_path, extra=None):
    item = store.details(run_id)
    if not item:
        return
    settings = item["settings"]
    samples = store.samples(run_id)
    note = None
    while True:
        ui.screen("运行详情", f"{local_stamp(item['start_utc'])} · {status_text(item['status'])}", note)
        note = None
        ui.field("线路", f"{settings.get('name') or '未知'} · {protocol_label(settings)}")
        ui.field("VPS／接入", f"{settings.get('device_name') or '未知'} / {settings.get('network_name') or '未知'}")
        ui.field("节点／TUN", f"{settings.get('node_name') or '未知'} / {settings.get('tun') or '未知'}")
        ui.field("路径证据", "已核验" if item["details"].get("path_verification") == "verified" else "节点未核验")
        download = next((sample for sample in reversed(samples) if sample["target"] == "https_download"), {})
        amount = download.get("actual_bytes")
        ui.field("下载", f"{amount if amount is not None else '—'} B · "
                 f"{metric(download.get('total_s', download.get('wall_s')), 3)} 秒 · "
                 f"{metric(download.get('mbps'))} Mbps · TTFB {metric(download.get('ttfb_s'), 3)} 秒")
        usage = item["details"].get("interface_usage") or {}
        ui.field("网卡采样窗", f"{metric(usage.get('seconds'))} 秒")
        options = {"o": "打开此报告", "d": "查看逐请求证据"}
        handlers = extra(item, samples) if extra else {}
        options.update({key: title for key, (title, _) in handlers.items()})
        options["0"] = "返回"
        action = ui.menu(options, "0")
        if action == "0":
            return
        if action == "o":
            note = open_report(store.report_file(item["report"]), open_path)
        elif action == "d":
            ui.screen("逐请求证据", f"运行 {item['id']} · 配置 {item['revision']}")
            if not samples:
                ui.write("未保存逐请求样本。")
            for sample in samples:
                label = target_text(sample["target"])
                actual = sample.get("actual_bytes")
                ui.field(f"#{sample.get('sample_id', '—')} {label}", status_text(sample["status"]))
                ui.field("实收／耗时", f"{actual if actual is not None else '—'} B · "
                         f"{metric(sample.get('total_s', sample.get('wall_s')), 3)} 秒")
                ui.field("地址族／方式", f"{sample.get('family') or '未知'} · {sample.get('method') or '未知'}")
            ui.ask("回车返回")
        else:
            note = handlers[action][1]()


def history_menu(store, ui, open_path, extra=None):
    filters = {}
    page = 0
    page_size = 8
    note = None
    while True:
        items = store.history(filters, limit=page_size + 1, offset=page * page_size)
        visible = items[:page_size]
        names = "、".join(dict.fromkeys(FILTERS.get(key, "日期") for key in filters)) or "全部"
        ui.screen("最近运行", f"第 {page + 1} 页 · 筛选 {names}", note)
        note = None
        if not visible:
            ui.write("没有符合条件的记录。", indent=2)
        labels = {}
        for index, item in enumerate(visible, 1):
            date_text = local_stamp(item["start_utc"]).replace("T", " ")[:16]
            labels[str(index)] = (f"{date_text} · {item['settings'].get('name', '未知')} · "
                                  f"{protocol_label(item['settings'])} · {status_text(item['status'])}")
        labels["f"] = "筛选"
        if len(items) > page_size:
            labels["n"] = "下一页"
        if page:
            labels["p"] = "上一页"
        labels["0"] = "返回"
        choice = ui.menu(labels)
        if choice == "0":
            return
        if choice == "f":
            try:
                ui.screen("历史筛选", "筛选可叠加。选清除可查看全部记录。")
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
