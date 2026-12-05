"""Historical observations and offline comparison, without baseline judgments."""
from datetime import datetime
from html import escape
from math import ceil, floor, isfinite, log10
from os.path import relpath
from urllib.parse import quote

from backup import report_path
from run_context import INGRESS_MODES, effective_environment, recorded_ingress


DOWNLOAD = "https_download"
IDENTITIES = ("device_id", "line_id", "node_id", "network_id", "protocol", "transport", "tun")
MEASUREMENT = ("target", "target_url", "direction", "method", "family", "expected_bytes")
CONDITION_LABELS = {
    "parameter": "参数版本", "run_mode": "运行模式", "device_id": "VPS 身份", "line_id": "线路身份",
    "node_id": "节点身份", "network_id": "接入网络", "protocol": "协议", "transport": "传输",
    "tun": "TUN 声明", "target": "测量项目", "target_url": "测量目标", "direction": "测量方向",
    "method": "测量方法", "expected_bytes": "目标载荷", "ingress": "检测入口",
    "family": "目标地址族", "path": "路径核验",
}


def local_stamp(value):
    return datetime.fromisoformat(value).astimezone().isoformat(timespec="seconds")


def observations(store, revision, line, run_id):
    filters = {"exclude": run_id, **({"line": line} if line else {"revision": revision})}
    recent = store.history(filters, limit=10)
    for run in recent:
        run["sample"] = download_sample(store.samples(run["id"]))
    return recent


def download_sample(samples):
    candidates = [sample for sample in samples if sample["target"] == DOWNLOAD]
    return candidates[-1] if candidates else {}


def condition_fields(run, *, declared=False):
    environment = effective_environment(run)
    config = {**run["settings"], **{key: environment.get(key) for key in ("network_id", "tun")}}
    sample = run["sample"]
    details = run.get("details", {})
    family = sample.get("family")
    parameter = details.get("parameter_id")
    fields = {"parameter": parameter or run.get("revision"), "run_mode": run.get("mode"),
              **{name: config.get(name) for name in IDENTITIES},
              **{name: sample.get(name) for name in MEASUREMENT if name != "family"},
              "ingress": recorded_ingress(details), "family": family or "unknown",
              "path": details.get("path_verification") or "unknown"}
    missing = [name for name, value in fields.items() if value is None or value == ""]
    for name, valid in (("tun", config.get("tun") in {"on", "off"}),
                        ("protocol", config.get("protocol") in {"vless", "hysteria2", "anytls"}),
                        ("transport", config.get("transport") not in {"unknown", None}),
                        ("family", family in {"IPv4", "IPv6"} or
                         declared and parameter and family in {None, "", "unknown"}),
                        ("ingress", not parameter or details.get("mode") in INGRESS_MODES.values())):
        if not valid and name not in missing:
            missing.append(name)
    return fields, missing


def condition(run, *, declared=False):
    fields, missing = condition_fields(run, declared=declared)
    return tuple(fields.values()) if not missing else None


def display_number(value, unit, digits=2, *, missing="未测"):
    text = metric(value, digits)
    return f"{float(text):,.{digits}f} {unit}" if text != "—" else missing


def display_bytes(value, *, missing="未测"):
    return f"{value:,} B" if type(value) is int and value >= 0 else missing


def display_ttfb(sample):
    value = sample.get("ttfb_s")
    return display_number(value * 1000 if isinstance(value, (int, float)) else None, "ms", 0)


def metric(value, digits=2):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value):
        return f"{value:.{digits}f}"
    return "—"


def label(value):
    return escape(str(value) if value is not None and value != "" else "未知")


def figure(values, comparable):
    if not values:
        return ""
    width, left, right = 480, 45, 465
    ordered = sorted((datetime.fromisoformat(when).astimezone(), value) for when, value in values)
    span = max(1, (ordered[-1][0] - ordered[0][0]).total_seconds())
    peak = max(value for _, value in ordered) or 1
    scale = 10 ** floor(log10(peak / 4))
    step = scale * next(value for value in (1, 2, 2.5, 5, 10) if value * scale >= peak / 4)
    count = ceil(peak / step)
    highest = step * count
    points = [(round(left + (when - ordered[0][0]).total_seconds() / span * (right - left), 2),
               round(103 - value / highest * 83, 2)) for when, value in ordered]
    items = []
    for index in range(count + 1):
        value = index * step
        tick = 103 - value / highest * 83
        items.append(f'<line x1="{left}" y1="{tick}" x2="{right}" y2="{tick}" stroke="#d3dee2"/>'
                     f'<text x="{left - 7}" y="{tick + 4}" text-anchor="end" font-size="12">{value:g}</text>')
    if comparable and len(points) > 1:
        coordinates = " ".join(f"{x},{y}" for x, y in points)
        items.append(f'<polyline fill="none" stroke="#2563eb" stroke-width="2" points="{coordinates}"/>')
    for (x, y), (when, value) in zip(points, ordered):
        items.append(f'<circle cx="{x}" cy="{y}" r="4" fill="#2454a4">'
                     f'<title>{when:%Y-%m-%d %H:%M:%S} {value:.3f} Mbps</title></circle>')
    items.append(f'<text x="{left}" y="125" font-size="12">{ordered[0][0]:%m-%d %H:%M:%S}</text>')
    if ordered[-1][0] != ordered[0][0]:
        items.append(f'<text x="{right}" y="125" font-size="12" text-anchor="end">{ordered[-1][0]:%m-%d %H:%M:%S}</text>')
    caption = "同一组已记录条件 · 声明路径" if comparable else "历次应用吞吐原值 · 条件不同或未知"
    return (f'<figure><svg role="img" aria-label="{caption}" viewBox="0 0 {width} 134" width="{width}" '
            f'style="max-width:100%">{"".join(items)}</svg><figcaption>{caption}（旧 → 新）</figcaption></figure>')


def render_observations(root, report_file, current, recent):
    def report_link(run):
        if not run.get("report"):
            return "无报告"
        try:
            path = report_path(root, run["report"])
            if path.is_file():
                href = quote(relpath(path, report_file.parent).replace("\\", "/"), safe="/")
                return f'<a href="{escape(href, quote=True)}">打开报告</a>'
        except (OSError, ValueError):
            return "报告路径不可用"
        return "报告文件缺失"

    current_key = condition(current)
    for_plot = []
    matched = []
    rows = []
    for run in [current, *recent]:
        sample = run["sample"]
        relative_key = condition(run)
        same = current_key is not None and relative_key == current_key
        value = sample.get("mbps")
        if sample.get("status") == "ok" and metric(value) != "—" and value >= 0:
            for_plot.append((run["start_utc"], value))
            if same:
                matched.append((run["start_utc"], value))
        relation = ("本次" if run is current else "记录条件相同" if same
                    else "条件未知 · 原值" if current_key is None or relative_key is None else "条件不同 · 原值")
        values = (local_stamp(run["start_utc"]), run["settings"].get("protocol"), run["revision"],
                  run["settings"].get("network_name") or run["settings"].get("network_id"),
                  run["settings"].get("tun"), sample.get("target_url") or sample.get("target"), sample.get("method"), sample.get("family"),
                  sample.get("status"), sample.get("actual_bytes"), metric(sample.get("total_s", sample.get("wall_s")), 3),
                  metric(sample.get("ttfb_s"), 3), metric(value), relation)
        rows.append("<tr>" + "".join(f"<td>{label(item)}</td>" for item in values)
                    + f"<td>{report_link(run) if run is not current else '当前报告'}</td></tr>")
    plot = figure(matched, True) if len(matched) >= 2 else figure(for_plot, False)
    headers = ("本地时间", "协议声明", "配置快照", "接入网络", "TUN", "目标", "方法", "目标地址族",
               "样本状态", "实收 B", "耗时秒", "TTFB 秒", "应用 Mbps", "对照范围", "报告")
    return ("<p>按配置、设备、线路、节点、接入网络、协议、传输、TUN、目标、方向、方法、载荷和地址族比对。"
            "声明路径的对照不会核验实际节点。</p>" + plot
            + '<div class="scroll"><table><thead><tr>'
            + "".join(f"<th>{item}</th>" for item in headers)
            + "</tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>")


def partition_interfaces(rows, gateway_ids, gateway_indices):
    """Promote effective physical/route interfaces while keeping every raw row."""
    primary = [row for row in rows if row.get("scope") == "physical"
               and row.get("rx") is not None and row.get("tx") is not None]
    observed = {(row.get("rx"), row.get("tx")) for row in primary}
    for row in rows:
        values = (row.get("rx"), row.get("tx"))
        if (row not in primary and row.get("scope") != "loopback" and values not in observed
                and all(value is not None for value in values) and any(values)
                and (row.get("id") in gateway_ids or row.get("index") in gateway_indices)):
            primary.append(row)
            observed.add(values)
    if not primary:
        available = [row for row in rows if row.get("scope") != "loopback"
                     and row.get("rx") is not None and row.get("tx") is not None]
        if available:
            primary.append(max(available, key=lambda row: row["rx"] + row["tx"]))
    return primary, [row for row in rows if row not in primary]
