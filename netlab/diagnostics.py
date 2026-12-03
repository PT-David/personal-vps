"""Evidence-limited diagnostics for one download and its preceding history."""
from html import escape
from math import isfinite
from statistics import median

from history import condition, download_sample, metric


THRESHOLDS = (50.0, 80.0)
MIN_SAMPLES = 5
REASON = {
    "included": "完整成功且条件一致", "user_excluded": "用户标记异常", "run_incomplete": "运行取消、失败或部分完成",
    "sample_incomplete": "限量下载样本未收齐", "conditions_unknown": "比较条件不完整",
    "conditions_differ": "测量或路径条件不同",
}
GRADES = {
    "establishing": "基线建立中", "severe": "低于严重退化参考值",
    "degraded": "低于退化参考值", "within": "达到设定的历史保持率参考值",
}


def value(raw, *, positive=False):
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    try:
        if not isfinite(raw):
            return None
    except OverflowError:
        return None
    return raw if raw > 0 or raw == 0 and not positive else None


def complete(sample):
    expected = value(sample.get("expected_bytes"), positive=True)
    return (sample.get("status") == "ok" and expected is not None
            and sample.get("actual_bytes") == expected and value(sample.get("mbps"), positive=True) is not None)


def evidence_row(run, current_key):
    sample = run["sample"]
    if run.get("excluded"):
        reason = "user_excluded"
    elif run["status"] != "complete":
        reason = "run_incomplete"
    elif not complete(sample):
        reason = "sample_incomplete"
    elif current_key is None or condition(run) is None:
        reason = "conditions_unknown"
    elif condition(run) != current_key:
        reason = "conditions_differ"
    else:
        reason = "included"
    return {
        "included": reason == "included", "reason": reason, "run": run.get("id"), "start_utc": run.get("start_utc"),
        "actual_bytes": value(sample.get("actual_bytes")), "mbps": value(sample.get("mbps")),
        "total_s": value(sample.get("total_s", sample.get("wall_s"))), "ttfb_s": value(sample.get("ttfb_s")),
    }


def analysis(current, history, thresholds=THRESHOLDS):
    sample = current["sample"]
    key = condition(current)
    path_verified = current.get("details", {}).get("path_verification") == "verified"
    mode = ("verified" if path_verified else "declared") if key is not None else "raw"
    rows = [evidence_row(run, key) for run in history]
    eligible = [row for row in rows if row["included"]]
    speeds = [row["mbps"] for row in eligible]
    ttfbs = [row["ttfb_s"] for row in eligible if row["ttfb_s"] is not None]
    average = median(speeds) if speeds else None
    mbps = value(sample.get("mbps"), positive=True)
    nominal = value(current["settings"].get("nominal_down_mbps"), positive=True)
    current_valid = current["status"] == "complete" and not current.get("excluded") and complete(sample)
    retention = mbps * 100 / average if average and current_valid else None
    grade = None
    if mode == "verified":
        if len(speeds) < MIN_SAMPLES:
            grade = "establishing"
        elif retention is not None:
            grade = "severe" if retention < thresholds[0] else "degraded" if retention < thresholds[1] else "within"
    return {
        "mode": mode, "grade": grade, "minimum_samples": MIN_SAMPLES, "thresholds": list(thresholds),
        "app_mbps": mbps, "ttfb_s": value(sample.get("ttfb_s")), "nominal_down_mbps": nominal,
        "nominal_percent": mbps * 100 / nominal if mbps and nominal and complete(sample) else None,
        "retention_percent": retention, "path_verified": path_verified,
        "confidence": "medium" if mode == "verified" and len(speeds) >= MIN_SAMPLES and current_valid else "low",
        "historical": {"count": len(speeds), "median_mbps": average, "min_mbps": min(speeds) if speeds else None,
                       "max_mbps": max(speeds) if speeds else None, "ttfb_median_s": median(ttfbs) if ttfbs else None,
                       "first_mbps": speeds[-1] if speeds else None,
                       "high_anchor_mbps": median(sorted(speeds, reverse=True)[:3]) if len(speeds) >= MIN_SAMPLES else None},
        "reference_samples": rows,
    }


def read_analysis(store, run, samples):
    current = {**run, "sample": download_sample(samples), "excluded": store.run_excluded(run["id"])}
    return analysis(current, store.reference_runs(current), store.reference_thresholds() or THRESHOLDS)


def short_summary(data):
    if data["mode"] == "raw":
        return "比较条件未完整记录，基线建立中。历史仅供查看原值。"
    if data["mode"] == "declared":
        return f"声明路径参考 · {data['historical']['count']} 个同条件样本 · 节点未核验"
    return GRADES.get(data["grade"], "本次样本无法用于参考等级。")


def render_analysis(data):
    history = data["historical"]
    basis = [
        ("本次有效下载", f"{metric(data['app_mbps'])} Mbps · TTFB {metric(data['ttfb_s'], 3)} 秒"),
        ("套餐参考比", f"{metric(data['nominal_percent'], 1)} % · 标称下行 {metric(data['nominal_down_mbps'])} Mbps"),
        ("同条件历史", f"{history['count']} 项 · 中位 {metric(history['median_mbps'])} Mbps · "
         f"范围 {metric(history['min_mbps'])}–{metric(history['max_mbps'])} Mbps"),
        ("历史窗口参考", f"首个 {metric(history['first_mbps'])} Mbps · "
         f"高位三项中位 {metric(history['high_anchor_mbps'])} Mbps · TTFB 中位 {metric(history['ttfb_median_s'], 3)} 秒"),
        ("历史保持率", f"{metric(data['retention_percent'], 1)} %"),
        ("置信度", "中" if data["confidence"] == "medium" else "低"),
    ]
    labels = "".join(f"<dt>{escape(label)}</dt><dd>{escape(text)}</dd>" for label, text in basis)
    review = []
    for row in data["reference_samples"]:
        reason = REASON[row["reason"]]
        fields = (row["start_utc"] or "未知", reason, metric(row["mbps"]), metric(row["ttfb_s"], 3))
        review.append("<tr>" + "".join(f"<td>{escape(item)}</td>" for item in fields) + "</tr>")
    rows = "".join(review) or '<tr><td colspan="4">尚无历史。</td></tr>'
    return (f"<h2>诊断与参考基线</h2><p>{escape(short_summary(data))}</p><dl>{labels}</dl>"
            "<p>观测范围是当前应用路径，故障段未定位。接口计数覆盖独立采样窗，低流量或 ICMP 未回复不足以判定业务故障。</p>"
            f"<p>审阅窗口为同一配置的最近 30 次历史运行。条件核对设备、线路、节点、配置版本、接入网络、TUN、方向、目标、测量方法和实际地址族。"
            f"至少 {MIN_SAMPLES} 个可比成功样本且节点已核验时才参考阈值 "
            f"{data['thresholds'][0]:g}%／{data['thresholds'][1]:g}%。"
            "取消、部分、失败和用户标异常跳过。历史页可重新计算和审阅。</p>"
            "<details><summary>纳入与排除依据</summary><table><thead><tr><th>UTC</th><th>规则</th>"
            f"<th>应用 Mbps</th><th>TTFB 秒</th></tr></thead><tbody>{rows}</tbody></table></details>")
