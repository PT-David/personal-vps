"""Review comparisons, configure reference thresholds, and write local share ZIPs."""
import sqlite3

from diagnostics import REASON, THRESHOLDS, read_analysis, short_summary
from history import metric
from share_export import export_run
from terminal import Back


def review(store, ui, run, samples):
    data = read_analysis(store, run, samples)
    history = data["historical"]
    ui.screen("诊断与基线", short_summary(data))
    ui.field("套餐参考比", f"{metric(data['nominal_percent'], 1)} %")
    ui.field("历史保持率", f"{metric(data['retention_percent'], 1)} %")
    ui.field("同条件样本", f"{history['count']} 项 · 中位 {metric(history['median_mbps'])} Mbps")
    ui.field("范围／TTFB 中位", f"{metric(history['min_mbps'])}–{metric(history['max_mbps'])} Mbps · "
             f"{metric(history['ttfb_median_s'], 3)} 秒")
    ui.field("置信度", "中" if data["confidence"] == "medium" else "低")
    ui.write("观测范围为当前应用路径，故障段未定位。", indent=2)
    ui.section("纳入与排除")
    if not data["reference_samples"]:
        ui.write("同一配置尚无可审阅的历史。", indent=2)
    for item in data["reference_samples"]:
        label = (item["start_utc"] or "时间未知").replace("T", " ")[:16]
        ui.field(label, f"{REASON[item['reason']]} · {metric(item['mbps'])} Mbps")
    ui.ask("回车返回")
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
    ui.field("参考阈值", f"{low:g}%／{high:g}%")
    if ui.menu({"1": "保存阈值", "0": "返回"}, "0") == "1":
        store.set_reference_thresholds(low, high)
        return "参考阈值已保存。"
    return None
