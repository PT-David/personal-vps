"""Offline reports from the same request records used by the terminal."""
from datetime import datetime
from hashlib import sha256
from html import escape

from backup import report_path
from diagnostics import render_analysis
from history import download_sample, partition_interfaces, render_observations
from profiles import TRANSPORTS, protocol_label


STATUSES = {
    "ok": "成功", "partial": "部分完成", "timeout": "超时", "timeout_partial": "超时，收到部分数据",
    "failed": "失败", "invalid_response": "无效响应", "socks_unavailable": "SOCKS 不可用",
    "curl_unsupported": "curl 版本不足", "unavailable": "工具不可用", "cancelled": "已取消",
    "not_measured": "未测", "not_applicable": "不适用", "unknown": "未知", "no_reply": "未应答",
    "budget_limit": "达到载荷上限", "budget_exhausted": "预算不足，跳过",
    "curl_missing": "curl 未找到", "curl_startup_timeout": "curl 版本检查超时",
    "curl_bad_version": "curl 版本无法解析", "curl_start_failed": "curl 启动或版本命令失败",
    "socks_handshake_failed": "SOCKS 握手失败", "tls_verify_failed": "TLS 证书校验失败", "complete": "完成", "running": "进行中", "interrupted": "未完成（可能中断）",
}

TARGETS = {
    "socks_port": "本地 SOCKS 端口", "gateway_icmp": "本地网关 ICMP", "entry_icmp": "入口 ICMP",
    "entry_tcp": "入口 TCP", "entry_quic": "入口 QUIC", "entry_udp": "入口 UDP",
    "entry_transport": "入口传输", "exit_trace": "出口观察", "https_small": "HTTPS 小对象 16 KiB",
    "https_small_32k": "HTTPS 小对象 32 KiB", "https_download": "HTTPS 限量下载 4 MB",
}


REASONS = {
    "start_unavailable": "起始计数未在短期限内取得，未计算网卡流量。",
    "end_unavailable": "结束计数不可用，未计算网卡流量。",
    "workload_not_measured": "未取得可界定的 HTTPS 负载窗口。",
    "window_uncovered": "网卡采样未完整覆盖 HTTPS 窗口，结果不可比较。",
    "source_changed": "两次采样来源不同，结果不可比较。",
    "no_comparable_interfaces": "没有可比较的活动接口。",
    "interface_new": "接口在窗口内出现",
    "interface_gone": "接口在窗口内消失",
    "counter_unknown": "计数未知",
    "counter_reset": "计数重置",
}


def reason_text(reason):
    return REASONS.get(reason, reason)


def scope_text(scope):
    return {"physical": "物理", "virtual": "虚拟／非硬件", "loopback": "回环"}.get(scope, "未知")


def status_text(status):
    return STATUSES.get(status, status)


def target_text(key):
    return TARGETS.get(key, key)


def number(value, precision=3):
    return f"{value:.{precision}f}" if value is not None else "—"


def summary_text(status, samples, details):
    if status == "cancelled":
        return "运行已取消，已保存可用样本。"
    if any(s["status"] == "socks_unavailable" for s in samples):
        return "本地 SOCKS 端口无法连接。请确认代理客户端已启动，并核对档案中的 SOCKS 端口。"
    if any(s["status"] == "socks_handshake_failed" for s in samples):
        return "本地端口可连接，但 SOCKS5 握手失败。请核对端口是否提供无需认证的 SOCKS5。"
    if any(s["status"] == "tls_verify_failed" for s in samples):
        return "HTTPS 证书校验失败。请核对系统时间和受信任证书。"
    if any(s["status"] in {"timeout", "timeout_partial", "partial", "invalid_response", "failed", "budget_limit"}
           for s in samples if s.get("direction") == "download"):
        return "部分 HTTPS 探针未完整成功。请在同一路径上复测。故障段未定位。"
    if details["modules"]["https"] == "complete":
        if status == "partial":
            return "HTTPS 快测已完成。本地采集或写入取得部分结果，可查看对应状态和诊断。"
        return "HTTPS 快测已完成。限量下载反映本次应用体验，线路容量与故障段未测。"
    if details["modules"]["https"] == "not_measured":
        return "本次未测 HTTPS。请先核对本地代理与各项跳过原因。"
    return "仅取得部分测量。请查看各项状态后复测。"


def write_report(root, run_id, started, status, profile, details, samples, recent):
    time = datetime.fromisoformat(started).astimezone()
    line_id = profile["settings"].get("line_id") or profile["id"]
    line = sha256(line_id.encode("utf-8")).hexdigest()[:8]
    filename = f"{time:%H%M%S}-line{line}-{run_id}.html"
    path = report_path(root, f"reports/quick/{time.date().isoformat()}/{filename}")
    path.parent.mkdir(parents=True, exist_ok=True)

    def cell(value):
        return "<td>" + escape(str(value) if value is not None else "—") + "</td>"

    settings = profile["settings"]
    download = next((s for s in samples if s["target"] == "https_download" and s["status"] == "ok"), {})
    trace = next((s for s in samples if s["target"] == "exit_trace" and s["status"] == "ok"), {})
    rows = []
    for sample in samples:
        edge = " / ".join(sample[key] for key in ("country", "edge", "family") if sample.get(key))
        values = (sample.get("sample_id"), target_text(sample["target"]), status_text(sample["status"]), sample.get("expected_bytes"),
                  sample.get("actual_bytes"), sample.get("http"), sample.get("error"), number(sample.get("rtt_ms"), 1),
                  number(sample.get("ttfb_s")), number(sample.get("total_s", sample.get("wall_s"))),
                  number(sample.get("mbps")), edge or None, sample.get("method"), sample.get("utc"))
        rows.append("<tr>" + "".join(cell(value) for value in values) + "</tr>")
    usage = details["interface_usage"]
    by_guid = {item["id"]: item["gateways"] for item in details["gateways"]}
    by_index = {item["index"]: item["gateways"] for item in details["gateways"] if item["index"]}
    primary, folded = partition_interfaces(usage["rows"], by_guid, by_index)

    def interface_rows(adapters):
        rows = []
        for row in adapters:
            gateways = by_guid.get(row["id"], by_index.get(row.get("index"), []))
            values = (row["name"], scope_text(row["scope"]), ", ".join(gateways) or None,
                      row["rx"], row["tx"], number(row["rx_mbps"]), number(row["tx_mbps"]),
                      number(usage["seconds"]), reason_text(row["reason"]))
            rows.append("<tr>" + "".join(cell(value) for value in values) + "</tr>")
        return "".join(rows)

    window_note = reason_text(usage["reason"]) or (
        "已覆盖 HTTPS 负载窗口。"
        if usage["seconds"] is not None else "此环境没有可用的 Windows 网卡窗口。"
    )
    start_ns, end_ns, workload = usage["start_ns"], usage["end_ns"], usage["workload_ns"]
    if start_ns is not None or end_ns is not None or workload:
        load = f"{workload[0]} → {workload[1]}" if workload else "未测"
        window_note += f" 单调时钟 ns：起始计数 {start_ns if start_ns is not None else '—'}，HTTPS {load}，结束计数 {end_ns if end_ns is not None else '—'}。"
    current = {"revision": profile["revision"], "mode": "quick", "start_utc": started, "settings": settings,
               "details": details, "sample": download_sample(samples)}
    history = render_observations(root, path, current, recent)
    diagnosis = render_analysis(details["diagnostic"]) if details.get("diagnostic") else (
        "<h2>诊断与参考基线</h2><p>暂无法计算参考，逐请求证据已保留。</p>"
    )
    runtime = details["runtime"]
    conditions = [
        ("运行 ID", run_id), ("工具版本", details["tool_version"]), ("HTTPS 实现", runtime["backend"]),
        ("运行时", f'Python {runtime["python"]} · {runtime["architecture"]} · {runtime["tls"]}'),
        ("运行时路径（本地）", runtime["path"]), ("能力", runtime["capabilities"]), ("curl", runtime["curl"]),
        ("本地时间", time.isoformat(timespec="seconds")), ("UTC", started), ("配置快照", profile["revision"]),
        ("设备", settings.get("device_name") or settings.get("device_id") or "未知"),
        ("接入网络", settings.get("network_name") or settings.get("network_id") or "未知"),
        ("连接环境", settings.get("connection_environment") or "未知"),
        ("线路与协议（用户声明）", f'{settings["name"]} / {protocol_label(settings)}'),
        ("底层传输（用户声明）", TRANSPORTS[settings["transport"]][0]),
        ("标称下行／上行 Mbps（档案）", number(settings.get("nominal_down_mbps"), 2) + " / " + number(settings.get("nominal_up_mbps"), 2)),
        ("共享容量 Mbps／配额 GB（档案）", number(settings.get("shared_capacity_mbps"), 2) + " / " + number(settings.get("shared_quota_gb"), 2)),
        ("入口 IP／端口（档案声明）", " / ".join(str(value) for value in (settings.get("entry"), settings.get("entry_port")) if value) or "未填写"),
        ("入口探针授权", "已授权" if settings["entry_allowed"] else "未授权"),
        ("协议专属握手", "未测"),
        ("TUN（用户声明）", settings["tun"]), ("本地 SOCKS", f'127.0.0.1:{settings["port"]}'),
        ("SOCKS 监听 PID（观察）", ", ".join(map(str, details["socks_owners"])) or "未知"),
        ("节点核验状态", "未知"), ("外部直连", "未测"),
        ("出口国家／地址族（观察）", " / ".join(filter(None, (trace.get("country"), trace.get("family")))) or "未知"),
        ("下载目标实际地址族", download.get("family") or "未知"),
        ("用量", f'{details["application_bytes"]:,} / {details["budget_bytes"]:,} B'),
        ("已测耗时", f'{details["elapsed_seconds"]:.2f} 秒'),
        ("限量下载 TTFB", number(download.get("ttfb_s")) + " 秒" if download else "未取得完整样本"),
        ("限量下载应用吞吐", number(download.get("mbps"), 2) + " Mbps" if download else "未取得完整样本"),
    ]
    labels = {"https": "HTTPS", "counters": "网卡流量", "gateways": "网关", "owners": "SOCKS 监听归属"}
    conditions += [(labels[key], status_text(value)) for key, value in details["modules"].items()]
    if details["persistence"]:
        conditions.append(("本地写入", "、".join(details["persistence"])))
    metadata = "".join(f"<dt>{escape(key)}</dt><dd>{escape(str(value))}</dd>" for key, value in conditions)
    header = """<!doctype html><html lang="zh-Hans"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>VPS NetLab 快测</title><style>
body{font:16px system-ui,sans-serif;max-width:95rem;margin:auto;padding:1rem;color:#1f2937}
dt{font-weight:600}dd{margin:0 0 .55rem}table{border-collapse:collapse;width:100%}
td,th{border:1px solid #cbd5e1;padding:.35rem;text-align:left}th{background:#edf2f7}
.scroll{overflow-x:auto}a{color:#2454a4}
</style><body><main><h1>VPS NetLab 快测</h1>"""
    sample_columns = "".join(f"<th>{label}</th>" for label in (
        "样本 ID", "探针", "结果", "预期 B", "实收 B", "HTTP", "原因", "ICMP RTT ms", "TTFB 秒", "调用／请求耗时 秒", "应用 Mbps",
        "出口／边缘／地址族", "方法", "UTC",
    ))
    interface_columns = "".join(f"<th>{label}</th>" for label in ("网卡", "范围", "网关", "RX B", "TX B", "RX Mbps", "TX Mbps", "窗口 秒", "备注"))
    def interface_table(adapters):
        return ('<div class="scroll"><table><thead><tr>' + interface_columns
                + "</tr></thead><tbody>" + interface_rows(adapters) + "</tbody></table></div>")

    physical_table = interface_table(primary) if primary else "<p>本次没有可展示的有效物理或通路接口。</p>"
    other_table = (f"<details><summary>其他接口原始记录（{len(folded)}）</summary>"
                   + interface_table(folded) + "</details>") if folded else ""
    diagnostics = []
    for query in details["windows_queries"]:
        values = (query["query"], query["phase"], query["method"], status_text(query["status"]),
                  number(query["seconds"]), query["system_code"], query["attempts"],
                  query.get("stage"), " / ".join(number(query.get("timings", {}).get(key)) for key in
                                               ("dll_s", "api_s", "decode_s")), query["reason"])
        diagnostics.append("<tr>" + "".join(cell(value) for value in values) + "</tr>")
    html = f"""{header}
<h2>{escape(status_text(status))}</h2><p>{escape(summary_text(status, samples, details))}</p>
<dl>{metadata}</dl><h2>逐请求样本</h2>
<p>部分收包的应用速率单列在对应行。ICMP 未应答只表示本次未收到回包。</p>
<div class="scroll"><table><thead><tr>{sample_columns}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<h2>Windows 网卡采样</h2><p>{escape(window_note)}</p>
<p>接口值包含后台与协议封装流量，重复接口的计数不相加。低流量本身不说明链路故障。</p>
{physical_table}{other_table}
<h2>Windows 查询证据</h2>
<div class="scroll"><table><thead><tr><th>子项</th><th>阶段</th><th>来源</th><th>状态</th><th>秒</th><th>系统错误码</th><th>尝试</th><th>阶段进度</th><th>DLL／API／解析 秒</th><th>原因</th></tr></thead>
<tbody>{''.join(diagnostics)}</tbody></table></div>
{diagnosis}<h2>历史与对照</h2>{history}</main></body></html>
"""
    pending = path.with_suffix(".tmp")
    pending.write_text(html, encoding="utf-8")
    pending.replace(path)
    return path
