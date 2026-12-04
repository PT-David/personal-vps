"""Offline reports from the same request records used by the terminal."""
from datetime import datetime
from hashlib import sha256
from html import escape
from urllib.parse import urlsplit

from backup import report_path
from diagnostics import render_analysis
from history import display_bytes, display_number, display_ttfb, download_sample, render_observations
from run_context import effective_environment, ingress_label, recorded_ingress, tun_label
from profiles import TRANSPORTS, protocol_label


STATUSES = {
    "ok": "成功", "partial": "部分完成", "timeout": "超时", "timeout_partial": "超时，收到部分数据",
    "failed": "失败", "invalid_response": "无效响应", "socks_unavailable": "本地代理端口无法连接",
    "curl_unsupported": "curl 版本不足", "unavailable": "工具不可用", "cancelled": "已取消",
    "not_measured": "未测", "not_applicable": "不适用", "unknown": "未知", "no_reply": "未应答",
    "budget_limit": "达到载荷上限", "budget_exhausted": "预算不足，跳过",
    "curl_missing": "curl 未找到", "curl_startup_timeout": "curl 版本检查超时",
    "curl_bad_version": "curl 版本无法解析", "curl_start_failed": "curl 启动或版本命令失败",
    "socks_handshake_failed": "SOCKS 握手失败", "http_connect_failed": "HTTP CONNECT 失败", "tls_verify_failed": "TLS 证书校验失败", "complete": "完成", "running": "进行中", "interrupted": "未完成（可能中断）",
}

TARGETS = {
    "socks_port": "本地代理 TCP 端口", "gateway_icmp": "本地网关 ICMP", "entry_icmp": "入口 ICMP",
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


GATEWAY_REASONS = {
    "verified_physical_default_route": "活动物理网卡的网关与 IPv4 默认路由一致",
    "platform_not_applicable": "当前平台不支持 Windows 网关采样",
    "gateway_query_unavailable": "本机网关列表未取得",
    "interface_query_unavailable": "活动物理网卡未取得",
    "route_query_unavailable": "IPv4 默认路由证据未取得",
    "no_valid_ipv4_gateway": "未发现有效 IPv4 网关",
    "no_physical_gateway": "未发现物理网卡的有效网关",
    "interface_unverified": "无法核对候选属于活动物理网卡",
    "default_route_unverified": "无法与 IPv4 默认路由核对",
    "multiple_physical_default_routes": "多个物理默认路由，网关保持未知",
    "non_physical_interface": "候选不在活动物理网卡上",
}


ICMP_EVIDENCE = {"echo_reply": "收到 ICMP 应答", "no_reply": "期限内未收到应答",
                 "api_error": "Windows ICMP API 失败", "icmp_error_reply": "收到 ICMP 错误报文"}


def icmp_result_text(sample):
    return ICMP_EVIDENCE.get(sample.get("icmp_evidence"), status_text(sample.get("status", "not_measured")))


def gateway_reason_text(reason):
    return GATEWAY_REASONS.get(reason, "选择依据未记录")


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
        return "本地代理端口无法连接。请确认代理客户端已启动并核对端口。"
    if any(s["status"] == "http_connect_failed" for s in samples):
        return "有请求未通过 HTTP CONNECT。可查看代理应答码，例如 407 表示需要认证。"
    if any(s.get("failure_stage") == "socks_connect" for s in samples):
        return "有请求未通过 SOCKS5 CONNECT。可查看代理应答码和其余请求的独立结果。"
    if any(s["status"] == "socks_handshake_failed" for s in samples):
        return "本地端口可连接，有请求未通过 SOCKS5 握手。可核对端口类型和应答码。"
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
    ingress = ingress_label(recorded_ingress(details))
    download = download_sample(samples)
    gateway = next((s for s in samples if s["target"] == "gateway_icmp"), {})
    selection = details.get("gateway_selection") or {}
    chosen_interface = selection.get("interface") or {}
    trace = next((s for s in samples if s["target"] == "exit_trace" and s["status"] == "ok"), {})
    rows = []
    sample_summary = []
    request_evidence = []
    for sample in samples:
        sample_summary.append("<tr>" + "".join(cell(value) for value in (
            target_text(sample["target"]), status_text(sample["status"]),
            sample.get("failure_stage_label") or ("无" if sample["status"] == "ok" else "未记录"),
            display_bytes(sample.get("actual_bytes"), missing="未测" if sample.get("target_url") else "不适用"),
            display_number(sample.get("total_s"), "秒", 3), display_ttfb(sample),
            display_number(sample.get("mbps"), "Mbps"))) + "</tr>")
        if stages := sample.get("stages"):
            phase_rows = []
            for stage in stages:
                phase_rows.append("<tr>" + "".join(cell(value) for value in (
                    stage["label"], status_text(stage["status"]), display_number(stage.get("elapsed_ms"), "ms", 3),
                    stage.get("code"), stage.get("error"))) + "</tr>")
            request_evidence.append(f"<details><summary>{escape(target_text(sample['target']))}各阶段</summary>"
                "<div class='scroll'><table><thead><tr><th>阶段</th><th>结果</th><th>用时</th><th>应答或错误码</th>"
                f"<th>原因</th></tr></thead><tbody>{''.join(phase_rows)}</tbody></table></div></details>")
        url = sample.get("target_url")
        domain = urlsplit(url).hostname if url else None
        family = sample.get("family") or "未知"
        trace_sample = sample["target"] == "exit_trace"
        size = display_bytes(sample.get("expected_bytes"), missing="未记录" if url else "不适用")
        values = (sample.get("sample_id"), target_text(sample["target"]), status_text(sample["status"]),
                  "Cloudflare" if domain == "speed.cloudflare.com" else domain, domain, size,
                  display_bytes(sample.get("actual_bytes"), missing="未测" if url else "不适用"),
                  sample.get("http"), display_number(sample.get("total_s"), "秒", 3),
                  display_ttfb(sample), display_number(sample.get("rtt_ms"), "ms", 1),
                  display_number(sample.get("mbps"), "Mbps"),
                  family if url and not trace_sample else "不适用", family if trace_sample else "不适用",
                  sample.get("error"), sample.get("method"), url, sample.get("country"), sample.get("edge"),
                  display_number(sample.get("wall_s"), "秒", 3), sample.get("utc"))
        rows.append("<tr>" + "".join(cell(value) for value in values) + "</tr>")
    usage = details["interface_usage"]
    by_guid = {item["id"]: item["gateways"] for item in details["gateways"]}
    by_index = {item["index"]: item["gateways"] for item in details["gateways"] if item["index"]}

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
    environment = effective_environment(current)
    summary_fields = [
        ("声明线路", settings["name"]), ("代理协议", protocol_label(settings)),
        ("本地代理地址", f'127.0.0.1:{settings["port"]}'), ("检测方式", ingress),
        ("接入网络", environment.get("network_name") or "未知"), ("TUN 声明", tun_label(environment.get("tun"))),
        ("HTTPS 成功数", f"四项中成功{sum(sample['status'] == 'ok' for sample in samples if sample.get('target_url'))}项"),
        ("限量下载", status_text(download.get("status", "not_measured"))),
        ("下载失败阶段", download.get("failure_stage_label", "无" if download.get("status") == "ok" else "未记录")),
        ("下载实收", display_bytes(download.get("actual_bytes"))),
        ("下载实测速率" if download.get("status") == "ok" else "部分样本速率",
         display_number(download.get("mbps"), "Mbps")),
        ("下载首字节响应", display_ttfb(download)),
        ("本地网关响应", display_number(gateway.get("rtt_ms"), "ms", 1,
                                        missing=status_text(gateway.get("status", "not_measured")))),
        ("整次耗时", display_number(details.get("elapsed_seconds"), "秒")),
    ]
    top = "".join(f"<dt>{escape(label)}</dt><dd>{escape(value)}</dd>" for label, value in summary_fields)
    gateway_fields = [
        ("选取依据", gateway_reason_text(selection.get("reason"))),
        ("选中网卡", chosen_interface.get("name") or "未确定"),
        ("目标 IPv4", selection.get("address") or "未确定"),
        ("ICMP 结果", icmp_result_text(gateway)),
        ("ICMP 系统码", gateway.get("icmp_code", "未取得")),
    ]
    gateway_metadata = "".join(f"<dt>{escape(label)}</dt><dd>{escape(str(value))}</dd>" for label, value in gateway_fields)
    candidates = "".join("<tr>" + "".join(cell(value) for value in (
        (row.get("interface") or {}).get("name"), row.get("address"), gateway_reason_text(row.get("reason"))))
        + "</tr>" for row in selection.get("candidates", []))
    candidate_table = ("<details><summary>本机网关候选</summary><div class='scroll'><table><thead><tr>"
                       "<th>网卡</th><th>候选地址</th><th>选择依据</th></tr></thead><tbody>" + candidates
                       + "</tbody></table></div></details>") if candidates else ""
    conditions = [
        ("运行 ID", run_id), ("工具版本", details["tool_version"]), ("HTTPS 实现", runtime["backend"]),
        ("Python", runtime["python"]), ("运行时架构", runtime["architecture"]), ("TLS", runtime["tls"]),
        ("运行时路径（本地）", runtime["path"]), ("能力", runtime["capabilities"]), ("curl", runtime["curl"]),
        ("本地时间", time.isoformat(timespec="seconds")), ("UTC", started), ("配置快照", profile["revision"]),
        ("参数版本备注", settings.get("variant_note") or "未设置"), ("VPS 设备", settings.get("device_name") or "未知"),
        ("接入网络", environment.get("network_name") or "未知"), ("环境来源", environment.get("source") or "未知"),
        ("环境确认时间", environment.get("updated_utc") or "未记录"),
        ("线路", settings["name"]), ("代理协议声明", protocol_label(settings)),
        ("底层传输声明", TRANSPORTS[settings["transport"]][0]),
        ("标称下行", display_number(settings.get("nominal_down_mbps"), "Mbps", missing="未设置")),
        ("标称上行", display_number(settings.get("nominal_up_mbps"), "Mbps", missing="未设置")),
        ("共享容量", display_number(settings.get("shared_capacity_mbps"), "Mbps", missing="未设置")),
        ("共享配额", display_number(settings.get("shared_quota_gb"), "GB", missing="未设置")),
        ("入口 IP", settings.get("entry") or "未设置"), ("入口端口", settings.get("entry_port") or "未设置"),
        ("入口探针授权", "已授权" if settings["entry_allowed"] else "未授权"),
        ("协议专属握手", "未测"),
        ("TUN 声明", tun_label(environment.get("tun"))), ("本地代理端口", f'127.0.0.1:{settings["port"]}'),
        ("本地入口类型声明", {"mixed": "Mixed", "socks5": "SOCKS5", "http": "HTTP"}
         .get(settings.get("proxy_mode"), "未知")),
        ("实际检测路径", ingress), ("TUN 转发路径", "未测"),
        ("代理监听 PID（观察）", ", ".join(map(str, details["socks_owners"])) or "未知"),
        ("节点核验状态", "未知"), ("外部直连", "未测"),
        ("出口国家观察", trace.get("country") or "未知"),
        ("出口观察 IP 版本", trace.get("family") or "未知"), ("下载目标 IP 版本", download.get("family") or "未知"),
        ("实收应用载荷", display_bytes(details["application_bytes"])),
        ("整次应用载荷预算", display_bytes(details["budget_bytes"])),
        ("已测耗时", display_number(details["elapsed_seconds"], "秒")),
        ("限量下载首字节响应", display_ttfb(download)),
        ("限量下载应用吞吐", display_number(download.get("mbps"), "Mbps")),
    ]
    if settings["protocol"] == "hysteria2":
        conditions += [(label, "自动" if settings.get(key) == "auto" else
                        display_number(settings.get(key), "Mbps", missing="未设置" if key in settings and settings[key] is None else "未知"))
                       for key, label in (("hy2_up_mbps", "HY2 客户端上传声明"), ("hy2_down_mbps", "HY2 客户端下载声明"))]
        conditions.append(("HY2 拥塞控制声明", settings.get("hy2_congestion") or "未设置"))
    labels = {"https": "HTTPS", "counters": "网卡流量", "gateways": "网关", "owners": "SOCKS 监听归属"}
    conditions += [(labels[key], status_text(value)) for key, value in details["modules"].items()]
    if details["persistence"]:
        conditions.append(("本地写入", "、".join(details["persistence"])))
    metadata = "".join(f"<dt>{escape(key)}</dt><dd>{escape(str(value))}</dd>" for key, value in conditions)
    header = """<!doctype html><html lang="zh-Hans"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>VPS NetLab 快测</title><style>
body{font:16px/1.5 system-ui,"Microsoft YaHei UI",sans-serif;max-width:74rem;margin:auto;padding:16px;color:#17303b;background:#f2f6f6}
h1{font-size:28px;margin:16px 0}h2{font-size:20px;margin:0 0 8px}
section{background:white;border:1px solid #d2dfe0;border-radius:8px;padding:16px;margin-bottom:24px;min-width:0}
dl{display:grid;grid-template-columns:minmax(9em,14em) minmax(0,1fr);gap:8px 16px;margin:8px 0}
dt{font-weight:650}dd{margin:0;overflow-wrap:anywhere}table{border-collapse:collapse;width:100%;font-size:15px}
td,th{border-bottom:1px solid #d3e1e2;padding:8px;text-align:left;min-width:5em}th{background:#eaf1f1}
.scroll{overflow-x:auto}a{color:#085750}details{margin:8px 0}summary{font-weight:650;cursor:pointer}
@media(max-width:480px){dl{grid-template-columns:1fr}dt{margin-top:8px}dd{padding-left:8px}}
</style><body><main><h1>VPS NetLab 快测</h1>"""
    sample_columns = "".join(f"<th>{label}</th>" for label in (
        "样本 ID", "检测项目", "结果", "目标服务", "目标域名", "预期实收", "实收数据", "HTTP 状态", "请求耗时",
        "首字节响应", "ICMP 响应", "应用吞吐", "目标 IP 版本", "出口观察 IP 版本",
        "原因", "方法", "完整目标 URL", "出口地区", "边缘", "调用耗时", "UTC",
    ))
    interface_columns = "".join(f"<th>{label}</th>" for label in ("网卡", "范围", "网关", "RX B", "TX B", "RX Mbps", "TX Mbps", "窗口 秒", "备注"))
    def interface_table(adapters):
        return ('<div class="scroll"><table><thead><tr>' + interface_columns
                + "</tr></thead><tbody>" + interface_rows(adapters) + "</tbody></table></div>")

    physical = [row for row in usage["rows"] if row.get("scope") == "physical"]
    other = [row for row in usage["rows"] if row.get("scope") != "physical"]
    physical_table = interface_table(physical) if physical else "<p>本次没有取得物理网卡窗口。</p>"
    other_table = (f"<details><summary>虚拟和其他接口（{len(other)}）</summary>"
                   + interface_table(other) + "</details>") if other else ""
    diagnostics = []
    for query in details["windows_queries"]:
        values = (query["query"], query["phase"], query["method"], status_text(query["status"]),
                  number(query["seconds"]), query["system_code"], query["attempts"],
                  query.get("stage"), *(number(query.get("timings", {}).get(key)) for key in
                                        ("dll_s", "api_s", "decode_s")), query["reason"])
        diagnostics.append("<tr>" + "".join(cell(value) for value in values) + "</tr>")
    html = f"""{header}
<section><h2>本次快测：{escape(status_text(status))}</h2><p>{escape(summary_text(status, samples, details))}</p>
<dl>{top}</dl>
<p>TUN 是本次的用户声明。开启 TUN 可能影响系统路由或代理核心。本次检测使用 {escape(ingress)}。TUN 转发能力、UDP 质量和实际故障位置未核验。</p></section>
<section><h2>逐请求证据</h2>
<p>HTTPS 请求使用 Cloudflare 小对象和 4 MB 限量目标。下载上限 12 秒，应用速率按实收和请求总耗时计算。出口观察 IP 版本与实际下载目标 IP 版本分别保留。</p>
<div class="scroll"><table><thead><tr><th>检测项目</th><th>结果</th><th>失败阶段</th><th>实收数据</th>
<th>请求耗时</th><th>首字节响应</th><th>应用速率</th></tr></thead><tbody>{''.join(sample_summary)}</tbody></table></div>
{''.join(request_evidence)}
<details><summary>请求原始字段</summary><div class="scroll"><table><thead><tr>{sample_columns}</tr></thead>
<tbody>{''.join(rows)}</tbody></table></div></details></section>
<section><h2>本地网关与网卡</h2>
<dl>{gateway_metadata}</dl>{candidate_table}<p>网关未应答表示本次 ICMP 没收到回包。{escape(window_note)}</p>
<p>网卡统计包含后台和封装流量。各接口的数值独立保留，重复接口不相加。</p>
{physical_table}{other_table}</section>
<section><h2>检测条件与原始查询</h2>
<details><summary>运行参数与本机证据</summary><dl>{metadata}</dl></details>
<details><summary>Windows 原生查询</summary>
<div class="scroll"><table><thead><tr><th>子项</th><th>阶段</th><th>来源</th><th>状态</th><th>秒</th><th>系统错误码</th><th>尝试</th><th>进度</th>
<th>DLL 秒</th><th>API 秒</th><th>解析 秒</th><th>原因</th></tr></thead><tbody>{''.join(diagnostics)}</tbody></table></div></details></section>
<section>{diagnosis}</section><section><h2>历史与对照</h2>{history}</section></main></body></html>
"""
    pending = path.with_suffix(".tmp")
    pending.write_text(html, encoding="utf-8")
    pending.replace(path)
    return path
