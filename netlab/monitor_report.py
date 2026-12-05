"""Self-contained monitor reports using the dashboard chart and recorded samples."""
from base64 import b64encode
from datetime import datetime
from hashlib import sha256
from html import escape
import json
from pathlib import Path

from history import display_bytes, display_number
from report import status_text
from run_context import ingress_label, tun_label


CHART_SCRIPT = Path(__file__).with_name("web") / "monitor_charts.js"
REPORT_STYLE = (
    "body{max-width:76rem;margin:1.5rem auto;padding:0 1rem 2rem;"
    "font:1rem/1.55 system-ui,sans-serif;color:#17303b;background:#f5f8f8}"
    "section{background:white;border:1px solid #d3e1e2;border-radius:.6rem;padding:1rem;margin:1rem 0}"
    "h1,h2,h3{line-height:1.25}h2{font-size:1.25rem}h3{font-size:1.1rem}"
    "dl{display:grid;grid-template-columns:minmax(8rem,13rem) minmax(0,1fr);gap:.4rem 1rem}dd{margin:0}"
    "table{border-collapse:collapse;width:100%;font-size:.93rem}td,th{padding:.45rem;"
    "border-bottom:1px solid #d3e1e2;text-align:left;min-width:5em}th{background:#eaf1f1}"
    ".scroll{overflow:auto}.hint{color:#405e66}svg{width:100%;height:auto}"
    "button{font:inherit}button:focus-visible{outline:2px solid #006a5c;outline-offset:2px}"
    "@media(max-width:36rem){dl{display:block}dd{margin:0 0 .5rem}}"
)


def chart_source():
    return CHART_SCRIPT.read_text(encoding="utf-8") if CHART_SCRIPT.is_file() else ""


def chart_digest(source):
    return b64encode(sha256(source.encode("utf-8")).digest()).decode("ascii")


def monitor_report_policy(digest, *, sandbox=False):
    prefix = "sandbox allow-scripts; frame-ancestors 'none'; " if sandbox else ""
    return (f"{prefix}default-src 'none'; script-src 'sha256-{digest}'; style-src 'unsafe-inline'; "
            "base-uri 'none'; form-action 'none'; connect-src 'none'")


def local_time(value):
    if not value:
        return "未记录"
    return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


def definition_list(fields):
    return "<dl>" + "".join(f"<dt>{escape(label)}</dt><dd>{escape(str(value))}</dd>" for label, value in fields) + "</dl>"


def quality_fields(summary):
    attempts = summary.get("active_attempts", 0)
    return (
        ("HTTPS 成功数", f"{attempts} 次中 {summary.get('active_ok', 0)} 次成功"),
        ("HTTPS 探针失败率", display_number(summary.get("active_failure_pct"), "%", 1)),
        ("首字节响应中位", display_number(summary.get("ttfb_median_ms"), "ms", 0)),
        ("首字节响应 P95", display_number(summary.get("ttfb_p95_ms"), "ms", 0, missing="样本不足")),
        ("总耗时中位", display_number(summary.get("total_median_ms"), "ms", 0)),
        ("有效网卡窗口", summary.get("valid_windows", "未记录")),
        ("网卡接收", display_bytes(summary.get("rx_bytes"))),
        ("网卡发送", display_bytes(summary.get("tx_bytes"))),
        ("网卡接收峰值", display_number(summary.get("rx_peak_mbps"), "Mbps")),
        ("网卡发送峰值", display_number(summary.get("tx_peak_mbps"), "Mbps")),
        ("HTTPS 应用载荷", display_bytes(summary.get("used"))),
    )


def chart_values(data):
    keys = {"utc", "kind", "status", "rx_mbps", "tx_mbps", "ttfb_ms", "total_ms", "rtt_ms",
            "failure_stage_label", "gateway_status", "reason", "cadence", "bucket", "gap"}
    values = {"points": [{key: value for key, value in sample.items() if key in keys} for sample in data.get("points", ())],
              "events": [{key: event.get(key) for key in ("utc", "kind", "event_id", "detail")}
                         for event in data.get("events", ())],
              "window": data.get("window"), "selected": {key: data["selected"].get(key)
                         for key in ("passive_interval", "interval", "started_utc", "ended_utc")}}
    return json.dumps(values, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")


def render_report(data, *, source=None):
    selected, summary = data["selected"], data["summary"]
    window = data.get("window") or {}
    scoped = data.get("window_summary", summary)
    settings = selected.get("settings", {})
    environment = selected.get("environment", {})
    full = data.get("report_kind") == "full"
    title = "完整会话报告" if full else "监测选段报告"
    report_title = f"{title} {settings.get('name') or '未知线路'} {local_time(window.get('start_utc'))}"
    end_status = {"running": "进行中", "stopped": "已停止", "complete": "完成", "context_changed": "环境变化后结束",
                  "interrupted": "已中断"}.get(selected["status"], "未记录")
    fields = (
        ("线路", settings.get("name") or "未记录"),
        ("协议", settings.get("protocol_raw") or settings.get("protocol") or "未记录"),
        ("接入网络声明", environment.get("network_name") or "未知"),
        ("TUN 声明", tun_label(environment.get("tun"))),
        ("实际探针入口", ingress_label(selected.get("ingress", "socks5"))),
        ("会话开始", local_time(selected["started_utc"])),
        ("会话结束", local_time(selected.get("ended_utc")) if selected.get("ended_utc") else "仍在监测"),
        ("会话状态", end_status),
        ("会话应用预算", display_bytes(selected.get("budget"))),
        ("异常采样预留", display_bytes(selected.get("reserve"))),
        ("窗口开始", local_time(window.get("start_utc"))),
        ("窗口结束", local_time(window.get("end_utc"))),
    )
    comparison = str(scoped.get("comparison") or "尚无可比的本机流量样本。")
    rows = "".join("<tr>" + "".join(f"<td>{escape(str(value))}</td>" for value in (
        local_time(slot["utc"]), {"active": "轻量 HTTPS", "passive": "网卡"}.get(slot["kind"], "未知"),
        status_text(slot["status"]), display_number(slot.get("rx_mbps"), "Mbps"),
        display_number(slot.get("tx_mbps"), "Mbps"), display_number(slot.get("ttfb_ms"), "ms"),
        display_number(slot.get("total_ms"), "ms"), display_number(slot.get("rtt_ms"), "ms"),
        slot.get("failure_stage_label") or "未记录", display_bytes(slot.get("actual_bytes")),
        f"{slot['bucket']['count']} 项汇总" if slot.get("bucket") else "原值",
    )) + "</tr>" for slot in data.get("points", ()))
    events = "".join(f"<li>{escape(local_time(item['utc']))} {escape(str(item.get('detail') or item['kind']))}</li>"
                     for item in data.get("events", ()))
    sample_note = "本表列出时间窗内用于呈现的样本。统计读取所选时间内全部保留样本。"
    if window.get("aggregated"):
        sample_note += f"长时间窗以约 {window['bucket_seconds']} 秒分组，图表保留极值与中断。"
    if window.get("cleaned"):
        sample_note += "旧原始样本已清理。完整会话统计来自保存的摘要，不能还原已清理的逐点数据。"
    source = chart_source() if source is None else source
    policy = escape(monitor_report_policy(chart_digest(source)), quote=True)
    chart = (f"<div data-monitor-chart></div><script type='application/json' id='monitor-chart-data'>"
             f"{chart_values(data)}</script><script>{source}</script>") if source else ""
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        f"<meta http-equiv='Content-Security-Policy' content=\"{policy}\">"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'><title>NetLab {escape(report_title)}</title>"
        f"<style>{REPORT_STYLE}</style></head><body>"
        f"<h1>NetLab 监测报告</h1><p>{title}。日期与时间采用生成报告时电脑的本地时区，时间旁标有 UTC 偏移。</p>"
        f"<section><h2>检测条件与时间</h2>{definition_list(fields)}</section>"
        f"<section><h2>完整会话摘要</h2>{definition_list(quality_fields(summary))}</section>"
        f"<section><h2>当前时间窗统计</h2>{definition_list(quality_fields(scoped))}<p>{escape(comparison)}</p>"
        "<p class='hint'>HTTPS 请求失败率只描述所选代理入口和目标；物理网卡统计包括本机全部流量。"
        "实际业务丢包、路径容量和故障原因未知。</p></section>"
        f"<section><h2>时间轴</h2>{chart}<p>{escape(sample_note)}</p></section>"
        f"<section><h2>事件</h2>{f'<ul>{events}</ul>' if events else '<p>该窗口没有记录到事件。</p>'}</section>"
        "<section><h2>样本表</h2><div class='scroll'><table><thead><tr>"
        "<th>本地时间</th><th>类型</th><th>结果</th><th>接收</th><th>发送</th><th>首字节</th>"
        "<th>HTTPS 总耗时</th><th>网关 RTT</th><th>失败阶段</th><th>应用载荷</th><th>口径</th>"
        f"</tr></thead><tbody>{rows}</tbody></table></div></section></body></html>"
    )
