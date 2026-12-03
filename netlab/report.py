"""Offline reports from the same request records used by the terminal."""
from datetime import datetime
from hashlib import sha256
from html import escape
from os.path import relpath

from profiles import TRANSPORTS, protocol_label


STATUSES = {
    "ok": "成功", "partial": "部分完成", "timeout": "超时", "timeout_partial": "超时，收到部分数据",
    "failed": "失败", "invalid_response": "无效响应", "socks_unavailable": "SOCKS 不可用",
    "curl_unsupported": "curl 版本不足", "unavailable": "工具不可用", "cancelled": "已取消",
    "not_measured": "未测", "not_applicable": "不适用", "unknown": "未知", "no_reply": "未应答",
    "budget_limit": "达到载荷上限", "budget_exhausted": "预算不足，跳过",
    "curl_missing": "curl 未找到", "curl_startup_timeout": "curl 版本检查超时",
    "curl_bad_version": "curl 版本无法解析", "curl_start_failed": "curl 启动或版本命令失败",
    "socks_handshake_failed": "SOCKS 握手失败", "tls_verify_failed": "TLS 证书校验失败", "complete": "完成", "running": "进行中",
}

TARGETS = {
    "socks_port": "本地 SOCKS 端口", "gateway_icmp": "本地网关 ICMP", "entry_icmp": "入口 ICMP",
    "entry_tcp": "入口 TCP", "entry_quic": "入口 QUIC", "entry_udp": "入口 UDP",
    "entry_transport": "入口传输", "exit_trace": "出口观察", "https_small": "HTTPS 小对象 16 KiB",
    "https_small_32k": "HTTPS 小对象 32 KiB", "https_download": "HTTPS 限量下载 4 MB",
}


def status_text(status):
    return STATUSES.get(status, status)


def target_text(key):
    return TARGETS.get(key, key)


def number(value, precision=3):
    return f"{value:.{precision}f}" if value is not None else "—"


def summary_text(status, samples):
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
    if status == "complete":
        return "HTTPS 快测已完成。限量下载反映本次应用体验，线路容量与故障段未测。"
    return "仅取得部分测量。请查看各项状态后复测。"


def write_report(root, run_id, started, status, profile, details, samples, previous):
    time = datetime.fromisoformat(started).astimezone()
    line_id = profile["settings"].get("line_id") or profile["id"]
    line = sha256(line_id.encode("utf-8")).hexdigest()[:8]
    filename = f"{time:%H%M%S}-line{line}-{run_id}.html"
    path = root / "reports" / "quick" / time.date().isoformat() / filename
    path.parent.mkdir(parents=True, exist_ok=True)

    def cell(value):
        return "<td>" + escape(str(value) if value is not None else "—") + "</td>"

    settings = profile["settings"]
    download = next((s for s in samples if s["target"] == "https_download" and s["status"] == "ok"), {})
    trace = next((s for s in samples if s["target"] == "exit_trace" and s["status"] == "ok"), {})
    rows = []
    for sample in samples:
        edge = " / ".join(sample[key] for key in ("country", "edge", "family") if sample.get(key))
        values = (target_text(sample["target"]), status_text(sample["status"]), sample.get("expected_bytes"),
                  sample.get("actual_bytes"), sample.get("http"), sample.get("error"),
                  number(sample.get("ttfb_s")), number(sample.get("total_s", sample.get("wall_s"))),
                  number(sample.get("mbps")), edge or None, sample.get("method"), sample.get("utc"))
        rows.append("<tr>" + "".join(cell(value) for value in values) + "</tr>")
    interfaces = []
    measured = {row["id"]: row for row in details["interface_usage"]}
    for adapter in details["interfaces"]:
        row = measured.get(adapter["id"], {})
        scope = adapter.get("type") or "未知"
        values = (adapter["name"], scope, ", ".join(adapter.get("gateways") or []) or None,
                  row.get("rx"), row.get("tx"), number(row.get("seconds")),
                  "计数重置" if row.get("reset") else adapter.get("counter_source"))
        interfaces.append("<tr>" + "".join(cell(value) for value in values) + "</tr>")
    prior = "此配置尚无可查看的报告。"
    if previous:
        href = relpath(root / previous["report"], path.parent).replace("\\", "/")
        prior = f'<a href="{escape(href, quote=True)}">上次运行</a> · {escape(previous["start_utc"])} · {escape(status_text(previous["status"]))}'
    runtime = details["runtime"]
    conditions = [
        ("运行 ID", run_id), ("工具版本", details["tool_version"]), ("HTTPS 实现", runtime["backend"]),
        ("运行时", f'Python {runtime["python"]} · {runtime["architecture"]} · {runtime["tls"]}'),
        ("运行时路径（本地）", runtime["path"]), ("能力", runtime["capabilities"]), ("curl", runtime["curl"]),
        ("本地时间", time.isoformat(timespec="seconds")), ("UTC", started), ("配置快照", profile["revision"]),
        ("线路与协议（用户声明）", f'{settings["name"]} / {protocol_label(settings)}'),
        ("底层传输（用户声明）", TRANSPORTS[settings["transport"]][0]),
        ("入口 IP／端口（档案声明）", " / ".join(str(value) for value in (settings.get("entry"), settings.get("entry_port")) if value) or "未填写"),
        ("入口探针授权", "已授权" if settings["entry_allowed"] else "未授权"),
        ("协议专属握手", "未测"),
        ("TUN（用户声明）", settings["tun"]), ("本地 SOCKS", f'127.0.0.1:{settings["port"]}'),
        ("监听进程（观察）", ", ".join(details["socks_owners"]) or "未知"),
        ("节点核验状态", "未知"), ("外部直连", "未测"),
        ("出口国家／地址族（观察）", " / ".join(filter(None, (trace.get("country"), trace.get("family")))) or "未知"),
        ("用量", f'{details["application_bytes"]:,} / {details["budget_bytes"]:,} B'),
        ("限量下载应用吞吐", number(download.get("mbps"), 2) + " Mbps" if download else "未取得完整样本"),
    ]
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
        "探针", "结果", "预期 B", "实收 B", "HTTP", "原因", "TTFB 秒", "耗时 秒", "应用 Mbps",
        "出口／边缘／地址族", "方法", "UTC",
    ))
    interface_columns = "".join(f"<th>{label}</th>" for label in ("网卡", "接口类型", "网关", "RX B", "TX B", "窗口 秒", "备注"))
    diagnostics = []
    for query in details["windows_queries"]:
        values = (query["query"], query["phase"], status_text(query["status"]),
                  number(query["seconds"]), query["exit"], query["reason"])
        diagnostics.append("<tr>" + "".join(cell(value) for value in values) + "</tr>")
    html = f"""{header}
<h2>{escape(status_text(status))}</h2><p>{escape(summary_text(status, samples))}</p>
<dl>{metadata}</dl><h2>逐请求样本</h2>
<p>部分收包的应用速率单列在对应行。ICMP 未应答只表示本次未收到回包。</p>
<div class="scroll"><table><thead><tr>{sample_columns}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<h2>Windows 网卡采样</h2><p>接口值包含同一窗口的后台与协议流量，各接口分别展示。</p>
<div class="scroll"><table><thead><tr>{interface_columns}</tr></thead><tbody>{''.join(interfaces)}</tbody></table></div>
<h2>Windows 查询证据</h2>
<div class="scroll"><table><thead><tr><th>子项</th><th>阶段</th><th>状态</th><th>秒</th><th>退出码</th><th>原因</th></tr></thead>
<tbody>{''.join(diagnostics)}</tbody></table></div>
<h2>同一配置的历史</h2><p>{prior}</p></main></body></html>
"""
    pending = path.with_suffix(".tmp")
    pending.write_text(html, encoding="utf-8")
    pending.replace(path)
    return path
