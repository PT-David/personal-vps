"""Evidence-limited diagnostics for one download and its preceding history."""
from html import escape
from math import isfinite
from statistics import median

from history import CONDITION_LABELS, condition, condition_fields, display_number, download_sample, metric
from run_context import effective_environment, recorded_ingress


THRESHOLDS = (50.0, 80.0)
MIN_SAMPLES = 5
REASON = {
    "included": "完整成功且条件一致", "user_excluded": "用户标记异常", "run_incomplete": "运行取消、失败或部分完成",
    "sample_incomplete": "限量下载样本未收齐", "conditions_unknown": "比较条件不完整",
    "conditions_differ": "测量或路径条件不同", "current_conditions_unknown": "本次缺少匹配条件",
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


def evidence_row(run, current_fields, *, declared=False):
    sample = run["sample"]
    fields, missing = condition_fields(run, declared=declared)
    current, current_missing = current_fields
    differences = [name for name, value in fields.items() if name not in missing
                   and name not in current_missing and value != current[name]]
    if run.get("excluded"):
        reason = "user_excluded"
    elif run["status"] != "complete":
        reason = "run_incomplete"
    elif not complete(sample):
        reason = "sample_incomplete"
    elif missing:
        reason = "conditions_unknown"
    elif differences:
        reason = "conditions_differ"
    elif current_missing:
        reason = "current_conditions_unknown"
    else:
        reason = "included"
    return {
        "included": reason == "included", "reason": reason, "run": run.get("id"), "start_utc": run.get("start_utc"),
        "missing_fields": [CONDITION_LABELS[name] for name in missing],
        "different_fields": [CONDITION_LABELS[name] for name in differences],
        "entry_method": recorded_ingress(run.get("details", {})),
        "actual_bytes": value(sample.get("actual_bytes")), "mbps": value(sample.get("mbps")),
        "total_s": value(sample.get("total_s", sample.get("wall_s"))), "ttfb_s": value(sample.get("ttfb_s")),
    }


def analysis(current, history, thresholds=THRESHOLDS):
    sample = current["sample"]
    path_verified = current.get("details", {}).get("path_verification") == "verified"
    strict_key = condition(current) if path_verified else None
    key = strict_key or condition(current, declared=True)
    mode = "verified" if strict_key else "declared" if key else "raw"
    declared = mode != "verified"
    current_fields = condition_fields(current, declared=declared)
    rows = [evidence_row(run, current_fields, declared=declared) for run in history]
    eligible = [row for row in rows if row["included"]]
    speeds = [row["mbps"] for row in eligible]
    ttfbs = [row["ttfb_s"] for row in eligible if row["ttfb_s"] is not None]
    average = median(speeds) if speeds else None
    mbps = value(sample.get("mbps"), positive=True)
    nominal = value(current["settings"].get("nominal_down_mbps"), positive=True)
    current_valid = current["status"] == "complete" and not current.get("excluded") and complete(sample)
    retention = mbps * 100 / average if average and current_valid and len(speeds) >= MIN_SAMPLES else None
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
        "retention_percent": retention, "path_verified": path_verified, "target_family": sample.get("family"),
        "network_known": bool(effective_environment(current).get("network_id")),
        "tun_known": effective_environment(current).get("tun") in {"on", "off"},
        "confidence": "medium" if mode == "verified" and len(speeds) >= MIN_SAMPLES and current_valid else "low",
        "historical": {"count": len(speeds), "median_mbps": average, "min_mbps": min(speeds) if speeds else None,
                       "max_mbps": max(speeds) if speeds else None, "ttfb_median_s": median(ttfbs) if ttfbs else None,
                       "first_mbps": speeds[-1] if speeds else None,
                       "high_anchor_mbps": median(sorted(speeds, reverse=True)[:3]) if len(speeds) >= MIN_SAMPLES else None},
        "current_missing_fields": [CONDITION_LABELS[name] for name in current_fields[1]],
        "current_reason": evidence_row(current, current_fields, declared=declared)["reason"],
        "reference_samples": rows,
    }


def read_analysis(store, run, samples):
    current = {**run, "sample": download_sample(samples), "excluded": store.run_excluded(run["id"])}
    return analysis(current, store.reference_runs(current), store.reference_thresholds() or THRESHOLDS)


def short_summary(data):
    count = data["historical"]["count"]
    if data["mode"] == "raw":
        fields = "、".join(data.get("current_missing_fields", []))
        return f"历史参考未建立。缺少{fields}。" if fields else "历史参考未建立。"
    if data["mode"] == "declared":
        retention = data["retention_percent"]
        if count < MIN_SAMPLES:
            return f"相近声明样本 {count} 个，累计 {MIN_SAMPLES} 个有效样本后可比较。"
        if retention is not None:
            return f"当前下载约为相近历史中位的 {retention:.0f}%。变化较大时可在同条件复测。"
        return f"相近声明样本 {count} 个。本次没有可比较的完整下载。"
    return GRADES.get(data["grade"], "本次样本无法用于参考等级。")


def render_analysis(data):
    history = data["historical"]
    ttfb = data["ttfb_s"]
    historical_ttfb = history["ttfb_median_s"]
    basis = [
        ("参考依据", {"raw": "原值", "declared": "声明条件相近", "verified": "条件已核验"}[data["mode"]]),
        ("目标 IP 版本", data.get("target_family") or "未知"),
        ("接入网络声明", "已记录" if data.get("network_known") else "未知"),
        ("TUN 声明", "已记录" if data.get("tun_known") else "未知"),
        ("本次有效下载", display_number(data["app_mbps"], "Mbps")),
        ("本次首字节响应", display_number(ttfb * 1000 if ttfb is not None else None, "ms", 0)),
        ("标称下行", display_number(data["nominal_down_mbps"], "Mbps", missing="未设置")),
        ("套餐参考比", display_number(data["nominal_percent"], "%", 1, missing="无可用参考")),
        ("有效历史样本", str(history["count"])),
        ("下载中位数", display_number(history["median_mbps"], "Mbps", missing="样本不足")),
        ("最低下载", display_number(history["min_mbps"], "Mbps", missing="样本不足")),
        ("最高下载", display_number(history["max_mbps"], "Mbps", missing="样本不足")),
        ("历史首字节响应中位数", display_number(historical_ttfb * 1000 if historical_ttfb is not None else None, "ms", 0)),
        ("历史保持率", display_number(data["retention_percent"], "%", 1, missing="无可用参考")),
        ("置信度", "中" if data["confidence"] == "medium" else "低"),
    ]
    labels = "".join(f"<dt>{escape(label)}</dt><dd>{escape(text)}</dd>" for label, text in basis)
    review = []
    for row in data["reference_samples"]:
        reason = REASON[row["reason"]]
        if row["reason"] == "conditions_unknown":
            reason = "历史记录缺少" + "、".join(row["missing_fields"])
        elif row["reason"] == "conditions_differ":
            reason = "条件不同（" + "、".join(row["different_fields"]) + "）"
        fields = (row["start_utc"] or "未知", reason, metric(row["mbps"]), metric(row["ttfb_s"], 3))
        review.append("<tr>" + "".join(f"<td>{escape(item)}</td>" for item in fields) + "</tr>")
    rows = "".join(review) or '<tr><td colspan="4">尚无历史。</td></tr>'
    return (f"<h2>历史性能参考（基线）</h2><p>{escape(short_summary(data))}</p><dl>{labels}</dl>"
            "<p>观测范围是当前应用路径，故障段未定位。接口计数覆盖独立采样窗，低流量或 ICMP 未回复不足以判定业务故障。</p>"
            f"<p>审阅窗口为同线路或原配置的最近 30 次历史运行。条件核对设备、线路、节点、配置版本、接入网络、TUN、方向、目标、测量方法和目标 IP 版本。未知 IP 版本单独归组；出口观察不替代目标 IP 版本。声明条件只供参考。"
            f"至少 {MIN_SAMPLES} 个可比成功样本且节点已核验时才参考阈值 "
            f"{data['thresholds'][0]:g}% 和 {data['thresholds'][1]:g}%。"
            "取消、部分、失败和用户标异常跳过。历史页可重新计算和审阅。</p>"
            "<details><summary>纳入与排除依据</summary><table><thead><tr><th>UTC</th><th>规则</th>"
            f"<th>应用 Mbps</th><th>TTFB 秒</th></tr></thead><tbody>{rows}</tbody></table></details>")
