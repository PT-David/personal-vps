"""Review comparisons, configure reference thresholds, and write local share ZIPs."""
import sqlite3

from diagnostics import REASON, THRESHOLDS, read_analysis, short_summary
from history import display_number
from share_export import export_run
from terminal import Back


def review(store, ui, run, samples):
    data = read_analysis(store, run, samples)
    history = data["historical"]
    ui.screen("历史性能参考（基线）")
    ui.write(short_summary(data), indent=2)
    ui.fields((("参考依据", {"raw": "历史原值", "declared": "声明条件相近", "verified": "条件已核验"}[data["mode"]]),
               ("目标 IP 版本", data["target_family"] or "未知"),
               ("接入网络声明", "已记录" if data["network_known"] else "未知"),
               ("TUN 声明", "已记录" if data["tun_known"] else "未知"),
               ("有效历史样本", history["count"]), ("参考所需样本", data["minimum_samples"]),
               ("下载中位数", display_number(history["median_mbps"], "Mbps", missing="样本不足")),
               ("最低下载", display_number(history["min_mbps"], "Mbps", missing="样本不足")),
               ("最高下载", display_number(history["max_mbps"], "Mbps", missing="样本不足")),
               ("历史保持率", display_number(data["retention_percent"], "%", 1, missing="无可用参考")),
               ("套餐参考比", display_number(data["nominal_percent"], "%", 1, missing="无可用参考"))))
    if ui.menu({"1": "查看纳入依据", "0": "返回"}, compact=True) == "1":
        rows = data["reference_samples"]
        size = max(1, min(8, (ui.height - 8) // (4 if ui.width < 72 else 1)))
        page = 0
        while True:
            ui.screen("参考样本纳入依据")
            visible = rows[page * size:(page + 1) * size]
            ui.table(("序号", "时间", "纳入依据", "应用下载"), [
                (index, (item["start_utc"] or "时间未知").replace("T", " ")[:16],
                 REASON[item["reason"]], display_number(item["mbps"], "Mbps"))
                for index, item in enumerate(visible, page * size + 1)])
            if not rows:
                ui.write("本线路没有可审阅的历史。", indent=2)
            options = {"0": "返回"}
            if (page + 1) * size < len(rows):
                options["n"] = "下一页"
            if page:
                options["p"] = "上一页"
            choice = ui.menu(options, compact=True)
            if choice == "0":
                break
            page += 1 if choice == "n" else -1
    return "已按当前规则重新计算参考。"


def mark(store, ui, run):
    active = store.run_excluded(run["id"])
    label = "清除异常标记" if active else "标记为异常，排除出正常基线"
    ui.screen("基线纳入", label)
    ui.write("逐请求样本和原有报告会保留。", indent=2)
    if ui.menu({"1": "确认", "0": "返回"}, "0") == "1":
        store.set_run_excluded(run["id"], not active)
        return "已更新。本次记录的纳入状态在下次审阅时重新计算。"
    return None


def share(store, ui, run, samples, version):
    ui.screen("生成脱敏分享包", "只写到本机 exports 目录。")
    ui.write("包含测量数字与结构化诊断。私人备份、报告和原始日志留在本机。", indent=2)
    if ui.menu({"1": "生成可分享 ZIP", "0": "返回"}, "0") != "1":
        return None
    file = export_run(store.root, run, samples, read_analysis(store, run, samples), version)
    return f"脱敏包已保存到 exports/{file.name}"


def actions(store, ui, run, samples, version):
    def safe(operation):
        def run_operation():
            try:
                return operation()
            except Back:
                return None
            except (OSError, ValueError, sqlite3.Error) as error:
                return f"操作未完成。{error}"
        return run_operation

    return {
        "b": ("审阅并重算基线", safe(lambda: review(store, ui, run, samples))),
        "x": ("管理此运行的异常标记", safe(lambda: mark(store, ui, run))),
        "e": ("生成脱敏分享 ZIP", safe(lambda: share(store, ui, run, samples, version))),
    }


def edit_thresholds(store, ui):
    severe, degraded = store.reference_thresholds() or THRESHOLDS
    ui.screen("诊断参考阈值", "只适用于至少五个已核验且条件相同的有效历史样本。")
    low = ui.ask("严重退化参考值（%）", f"{severe:g}", float, back=True)
    high = ui.ask("退化参考值（%）", f"{degraded:g}", float, back=True)
    ui.fields((("严重退化参考值", f"{low:g}%"), ("退化参考值", f"{high:g}%")))
    if ui.menu({"1": "保存阈值", "0": "返回"}, "0") == "1":
        store.set_reference_thresholds(low, high)
        return "参考阈值已保存。"
    return None
