"""Historical observations and offline comparison, without baseline judgments."""
from datetime import datetime
from html import escape
from math import isfinite
from os.path import relpath
from urllib.parse import quote

from backup import report_path
from run_context import INGRESS_MODES, effective_environment, recorded_ingress


DOWNLOAD = "https_download"
IDENTITIES = ("device_id", "line_id", "node_id", "network_id", "protocol", "transport", "tun")
MEASUREMENT = ("target", "target_url", "direction", "method", "family", "expected_bytes")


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


def condition(run, *, declared=False):
    environment = effective_environment(run)
    config = {**run["settings"], **{key: environment.get(key) for key in ("network_id", "tun")}}
    sample = run["sample"]
    details = run.get("details", {})
    family = sample.get("family")
    parameter = details.get("parameter_id")
    if (config.get("tun") not in {"on", "off"} or config.get("protocol") not in {"vless", "hysteria2", "anytls"}
            or config.get("transport") in {"unknown", None}):
        return None
    if family not in {"IPv4", "IPv6"} and (not declared or not parameter or family not in {None, "", "unknown"}):
        return None
    method_fields = (sample.get(key) for key in MEASUREMENT if key != "family")
    key = (parameter or run.get("revision"), run.get("mode"), *(config.get(name) for name in IDENTITIES),
           *method_fields)
    if any(value is None or value == "" for value in key):
        return None
    if parameter and details.get("mode") not in INGRESS_MODES.values():
        return None
    return (*key, recorded_ingress(details), family or "unknown", details.get("path_verification") or "unknown")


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
    width = 480
    highest = max(1, max(value for value in values))
    points = [(round(28 + i * (width - 56) / max(1, len(values) - 1), 2),
               round(109 - (value / highest) * 86, 2)) for i, value in enumerate(values)]
    items = ['<line x1="20" y1="109" x2="460" y2="109" stroke="#9ca3af"/>']
    if comparable and len(points) > 1:
        coordinates = " ".join(f"{x},{y}" for x, y in points)
        items.append(f'<polyline fill="none" stroke="#2563eb" stroke-width="2" points="{coordinates}"/>')
    for (x, y), value in zip(points, values):
        items.append(f'<circle cx="{x}" cy="{y}" r="4" fill="#2454a4"><title>{value:.2f} Mbps</title></circle>')
    caption = "同一组已记录条件 · 声明路径" if comparable else "历次应用吞吐原值 · 条件不同或未知"
    return (f'<figure><svg role="img" aria-label="{caption}" viewBox="0 0 {width} 127" width="{width}" '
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
            for_plot.append(value)
            if same:
                matched.append(value)
        relation = ("本次" if run is current else "记录条件相同" if same
                    else "条件未知 · 原值" if current_key is None or relative_key is None else "条件不同 · 原值")
        values = (local_stamp(run["start_utc"]), run["settings"].get("protocol"), run["revision"],
                  run["settings"].get("network_name") or run["settings"].get("network_id"),
                  run["settings"].get("tun"), sample.get("target_url") or sample.get("target"), sample.get("method"), sample.get("family"),
                  sample.get("status"), sample.get("actual_bytes"), metric(sample.get("total_s", sample.get("wall_s")), 3),
                  metric(sample.get("ttfb_s"), 3), metric(value), relation)
        rows.append("<tr>" + "".join(f"<td>{label(item)}</td>" for item in values)
                    + f"<td>{report_link(run) if run is not current else '当前报告'}</td></tr>")
    plot = figure(list(reversed(matched)), True) if len(matched) >= 2 else figure(list(reversed(for_plot)), False)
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
