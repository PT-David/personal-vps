"""Portable history, report and backup menus."""
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
import sqlite3

from backup import create_backup, restore_backup
from history import local_stamp, metric
from profiles import protocol_label
from report import status_text, target_text


FILTERS = {"device": "设备", "line": "线路", "node": "节点", "protocol": "协议",
           "date": "本地日期", "status": "状态", "revision": "配置版本", "clear": "清除筛选"}
RUN_STATES = ("complete", "partial", "cancelled", "interrupted", "running", "not_measured", "failed")


def filter_history(store, filters, show, ask, choose):
    key = choose("筛选条件", FILTERS, "line")
    if key == "clear":
        filters.clear()
    elif key == "status":
        filters[key] = choose("运行状态", {state: status_text(state) for state in RUN_STATES},
                              filters.get(key, "complete"))
    elif key == "date":
        def parse(value):
            return date.fromisoformat(value) if value else None

        start = ask("起始日期（YYYY-MM-DD）", "", parse)
        end = ask("结束日期（含，YYYY-MM-DD）", "", parse)
        if start and end and end < start:
            show("结束日期早于起始日期，本次筛选未改变。")
            return
        for field, day in (("on_or_after", start), ("before", end + timedelta(days=1) if end else None)):
            if day:
                filters[field] = datetime.combine(day, time.min).astimezone(timezone.utc).isoformat(timespec="milliseconds")
            else:
                filters.pop(field, None)
    else:
        choices = store.history_choices(key)
        if not choices:
            show("历史没有此项已知值。")
            return
        labels = {value: f"{label} · {value[:12]}" for value, label in choices.items()}
        filters[key] = choose(FILTERS[key], labels, filters.get(key, next(iter(labels))))


def show_history_run(store, run_id, show, ask, open_path):
    item = store.details(run_id)
    if not item:
        show("运行记录找不到。")
        return
    settings = item["settings"]
    show(f"{local_stamp(item['start_utc'])} · {status_text(item['status'])} · {item['id']}")
    show(f"设备 {settings.get('device_name') or item['device'] or '未知'} · "
         f"线路 {settings.get('name', '未知')} · 节点 {settings.get('node_name') or item['node'] or '未知'} · "
         f"{protocol_label(settings)} · {settings['transport']} · TUN {settings.get('tun', '未知')}")
    show(f"配置 {item['revision']} · 接入 {settings.get('network_name') or item['network'] or '未知'} · "
         f"节点核验 {item['details'].get('path_verification') or '未知'}")
    samples = store.samples(run_id)
    if not samples:
        show("没有保存逐请求样本。")
    for sample in samples:
        actual = sample.get("actual_bytes")
        show(f"  #{sample.get('sample_id', '—')} {target_text(sample['target'])} · {status_text(sample['status'])} · "
             f"{actual if actual is not None else '—'} B · "
             f"{metric(sample.get('total_s', sample.get('wall_s')), 3)} 秒 · "
             f"TTFB {metric(sample.get('ttfb_s'), 3)} 秒 · {metric(sample.get('mbps'))} Mbps · "
             f"{sample.get('family') or '地址族未知'} · {sample.get('method') or '方法未知'}")
    usage = item["details"].get("interface_usage")
    if isinstance(usage, dict):
        show(f"网卡采样 {status_text(usage.get('status') or 'unknown')} · {metric(usage.get('seconds'))} 秒")
        for row in usage.get("rows", []):
            show(f"  {row.get('name', '网卡')} · RX {metric(row.get('rx_mbps'))}／TX {metric(row.get('tx_mbps'))} Mbps")
    else:
        show("网卡采样窗口未知。")
    path = store.report_file(item["report"])
    if path:
        if ask("输入 o 打开报告，回车返回").lower() == "o":
            open_path(path)
    else:
        show("离线报告未保存或文件缺失，SQLite 记录仍可查看。")


def history_menu(store, show, ask, choose, open_path):
    filters = {}
    page = 0
    page_size = 8
    while True:
        items = store.history(filters, limit=page_size + 1, offset=page * page_size)
        visible = items[:page_size]
        names = "、".join(FILTERS.get(key, "日期") for key in filters) or "全部"
        show(f"历史记录 · 第 {page + 1} 页 · {names}")
        if not visible:
            show("没有符合条件的记录。")
        for index, item in enumerate(visible, 1):
            show(f"{index}  {local_stamp(item['start_utc'])} · {item['settings'].get('name', '未知')} · "
                 f"{status_text(item['status'])} · {item['revision'][:8]}")
        choice = ask("编号看详情，f 筛选，n 下一页，p 上一页，q 返回", "q").lower()
        if choice == "q":
            return
        if choice == "f":
            filter_history(store, filters, show, ask, choose)
            page = 0
        elif choice == "n" and len(items) > page_size:
            page += 1
        elif choice == "p" and page:
            page -= 1
        elif choice in {str(i) for i in range(1, len(visible) + 1)}:
            show_history_run(store, visible[int(choice) - 1]["id"], show, ask, open_path)
        else:
            show("没有对应的记录或页面。")


def report_menu(store, show, ask, choose, open_path):
    choice = ask("1 历史记录   2 打开最新报告   3 打开数据目录   0 返回", "1")
    if choice == "1":
        history_menu(store, show, ask, choose, open_path)
    elif choice == "2":
        path = store.latest_report()
        if path:
            open_path(path)
        else:
            show("暂无可打开的报告，历史菜单仍可查看 SQLite 记录。")
    elif choice == "3":
        open_path(store.root)


def backup_menu(store, show, ask):
    choice = ask("1 创建私人备份   2 从备份恢复到新目录   0 返回", "1")
    try:
        if choice == "1":
            show(f"备份已保存 {create_backup(store.root, store.db)}")
        elif choice == "2":
            candidates = sorted((store.root / "backups").glob("*.zip"), key=lambda path: path.stat().st_mtime, reverse=True)
            source = ask("备份 ZIP 路径", str(candidates[0]) if candidates else "")
            if not source:
                return
            target = ask("独立恢复目录（须是新目录）", str(store.root.with_name(store.root.name + "-恢复")))
            path = restore_backup(Path(source.strip('"')), Path(target.strip('"')))
            show(f"已恢复到 {path}。可从程序选定此数据目录，或把对应版本的启动程序放进去。")
    except (OSError, ValueError, sqlite3.Error) as error:
        show(f"备份或恢复未完成。{error}")
