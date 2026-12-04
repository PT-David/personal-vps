"""A quick run's facts presented consistently in the terminal and local dashboard."""
from diagnostics import short_summary
from history import display_bytes, display_number, display_ttfb, local_stamp
from profiles import protocol_label
from report import gateway_reason_text, status_text, target_text
from run_context import effective_environment, ingress_label, recorded_ingress, tun_label


HTTPS_KEYS = ("exit_trace", "https_small", "https_small_32k", "https_download")


def fields(*pairs):
    return [{"label": title, "value": str(value)} for title, value in pairs]


def quick_summary(profile, details, samples, status, *, started=None):
    config = profile["settings"]
    by_target = {sample["target"]: sample for sample in samples}
    trace, small, medium, download = [by_target.get(key, {}) for key in HTTPS_KEYS]
    proxy = by_target.get("socks_port", {})
    gateway = by_target.get("gateway_icmp", {})
    environment = effective_environment({"settings": config, "details": details})
    local_time = started or details.get("local_time") or profile.get("start_utc")
    time_text = local_stamp(local_time).replace("T", " ")[:19] if local_time else "未记录"
    elapsed = display_number(details.get("elapsed_seconds"), "秒")
    ingress = recorded_ingress(details)
    pathway = ingress_label(ingress)
    network = environment.get("network_name") or "未知"
    successes = sum(by_target.get(key, {}).get("status") == "ok" for key in HTTPS_KEYS)
    count_text = f"四项中成功{successes}项" if any(by_target.get(key) for key in HTTPS_KEYS) else "未测"
    failure_details = [
        f"{target_text(key)}：{status_text(row.get('status', 'not_measured'))}"
        + (f"（{row['failure_stage_label']}）" if row.get("failure_stage_label") else "")
        for key in HTTPS_KEYS if (row := by_target.get(key, {})).get("status") != "ok"
    ]
    evidence = [by_target.get(key, {}) for key in HTTPS_KEYS]
    handshake_key = "http_connect" if ingress == "http_connect" else "socks_handshake"
    handshake_title = "HTTP CONNECT 应答" if ingress == "http_connect" else "SOCKS5 握手"
    handshake_stages = [stage for row in evidence for stage in row.get("stages", [])
                        if stage.get("key") == handshake_key]
    if any(stage.get("status") == "ok" for stage in handshake_stages):
        handshake = "成功，至少一项获得代理接受"
    elif any(stage.get("status") in {"failed", "timeout"} for stage in handshake_stages):
        handshake = "失败，可查逐请求应答或超时"
    elif ingress == "socks5" and any(row.get("socks_handshake") == "ok" or row.get("http")
                                     or row.get("status") == "tls_verify_failed" for row in evidence):
        handshake = "成功，至少一项获得代理接受"
    elif any(row.get("status") == "socks_handshake_failed" for row in evidence):
        handshake = "失败，代理未接受请求"
    elif proxy.get("status") == "ok" and samples:
        handshake = "未确认，查看逐请求状态"
    else:
        handshake = "未测"
    proxy_status = status_text(proxy.get("status", "not_measured"))
    gateway_text = display_number(gateway.get("rtt_ms"), "ms", 1,
                                  missing=status_text(gateway.get("status", "not_measured")))
    if status == "cancelled":
        verdict = "检测已取消，可查看已保存的样本。"
    elif not samples:
        verdict = "未取得测量样本，请检查启动提示后再试。"
    elif proxy.get("status") not in {None, "ok"}:
        verdict = "本机代理 TCP 未连通，请检查客户端和本地监听端口。"
    elif successes == len(HTTPS_KEYS):
        verdict = "本次代理路径可达，四项 HTTPS 均成功。"
        if status == "partial":
            verdict += " 本地采集或写入有缺项。"
    elif successes:
        verdict = "本次代理路径可达，部分 HTTPS 请求未成功，可查看失败项目。"
    else:
        verdict = "未取得成功的 HTTPS 样本，请从代理握手和逐请求证据检查。"
    selection = details.get("gateway_selection") or {}
    usage = details.get("interface_usage") or {}
    physical = [row for row in usage.get("rows") or [] if row.get("scope") == "physical"]
    interface_fields = fields(("采样窗", display_number(usage.get("seconds"), "秒")),
                              ("应用载荷", display_bytes(details.get("application_bytes"))),
                              ("应用载荷预算", display_bytes(details.get("budget_bytes"))))
    for row in physical:
        name = row.get("name") or "接口"
        interface_fields += fields(
            (f"{name} 接收", display_number(row.get("rx_mbps"), "Mbps")),
            (f"{name} 发送", display_number(row.get("tx_mbps"), "Mbps")),
            ("接收字节", display_bytes(row.get("rx"))),
            ("发送字节", display_bytes(row.get("tx"))),
        )
    diagnostic = details.get("diagnostic")
    history = (diagnostic or {}).get("historical") or {}
    history_fields = fields(
        ("有效样本", history.get("count", "未记录")),
        ("历史中位数", display_number(history.get("median_mbps"), "Mbps", missing="样本不足")),
        ("对照说明", short_summary(diagnostic) if diagnostic else "历史详情可按同一线路和检测条件筛选。"),
    )
    if diagnostic and diagnostic.get("retention_percent") is not None:
        history_fields += fields(("历史保持率", display_number(diagnostic["retention_percent"], "%", 1)))
    if diagnostic and diagnostic.get("nominal_down_mbps") is not None:
        history_fields += fields(("套餐标称下行", display_number(diagnostic["nominal_down_mbps"], "Mbps")),
                                 ("套餐参考比", display_number(diagnostic.get("nominal_percent"), "%", 1)),
                                 ("参考范围", "套餐标称仅供参考，本次线路容量未测。"))
    current_route = config.get("name") or "未知"
    protocol = protocol_label(config) if config.get("protocol") else "未知"
    port = config.get("port")
    route = f"127.0.0.1:{port}" if port else "未设置"
    tun = tun_label(environment.get("tun"))
    rate = display_number(download.get("mbps"), "Mbps")
    download_complete = download.get("status") == "ok"
    if not download_complete and download.get("mbps") is not None:
        rate += "（部分样本）"
    ttfb = display_ttfb(download)
    return {
        "headline": f"检测{status_text(status)}" if status in {"complete", "failed"} else status_text(status),
        "verdict": verdict,
        "scope": f"检测使用 {pathway}。TUN 为本次声明，转发能力、UDP 质量、线路容量及故障位置未核验。",
        "overview": fields(("检测时间", time_text), ("整次耗时", elapsed), ("声明线路", current_route),
                           ("代理协议", protocol), ("本地代理", f"{route}（{pathway}）"),
                           ("接入网络", network), ("TUN 声明", tun), ("HTTPS 检测", count_text),
                           ("应用下载", rate), ("首字节响应", ttfb), ("本地网关 RTT", gateway_text)),
        "sections": [
            {"id": "context", "title": "检测条件", "fields": fields(
                ("检测时间", time_text), ("整次耗时", elapsed), ("声明线路", current_route),
                ("代理协议", protocol), ("本地代理", route), ("实际方式", pathway),
                ("接入网络", network), ("TUN 声明", tun))},
            {"id": "local", "title": "本地连接", "fields": fields(
                ("代理 TCP 端口", proxy_status), ("本地网关 RTT", gateway_text),
                ("网关选择", gateway_reason_text(selection.get("reason"))),
                ("网关指标", "单次 ICMP 响应，只反映本地网关对这次请求的应答。"))},
            {"id": "proxy", "title": "代理与外部可达", "fields": fields(
                (handshake_title, handshake), ("HTTPS 检测", count_text),
                ("出口观察地区", trace.get("country") or "未知"), ("出口观察 IP 版本", trace.get("family") or "未知"),
                ("下载目标 IP 版本", download.get("family") or "未知"),
                *((("失败与缺测", "；".join(failure_details)),) if failure_details and samples else ()))},
            {"id": "small", "title": "短请求响应", "fields": fields(
                ("16 KiB 检测", status_text(small.get("status", "not_measured"))),
                ("16 KiB 首字节", display_ttfb(small)),
                ("16 KiB 请求总耗时", display_number(small.get("total_s"), "秒", 3)),
                ("32 KiB 检测", status_text(medium.get("status", "not_measured"))),
                ("32 KiB 首字节", display_ttfb(medium)),
                ("32 KiB 请求总耗时", display_number(medium.get("total_s"), "秒", 3)))},
            {"id": "download", "title": "限量下载体验", "fields": fields(
                ("目标服务", "Cloudflare"), ("下载结果", status_text(download.get("status", "not_measured"))),
                ("失败阶段", download.get("failure_stage_label") or ("无" if download_complete else "未记录")),
                ("预期实收", display_bytes(download.get("expected_bytes"))),
                ("实收数据", display_bytes(download.get("actual_bytes"))),
                ("请求总耗时", display_number(download.get("total_s"), "秒", 3)), ("首字节", ttfb),
                ("应用吞吐", rate))},
            {"id": "interfaces", "title": "本机网络负载", "fields": interface_fields + fields(
                ("网卡口径", "各接口独立统计。字节包含本机应用及协议开销。"))},
            {"id": "history", "title": "历史性能参考", "fields": history_fields},
        ],
        "facts": {"entry_method": ingress, "https_ok": successes, "https_total": len(HTTPS_KEYS), "download_mbps": download.get("mbps"),
                  "download_status": download.get("status"), "download_expected_bytes": download.get("expected_bytes"),
                  "download_actual_bytes": download.get("actual_bytes"), "download_failure_stage": download.get("failure_stage_label"),
                  "download_ttfb_ms": download["ttfb_s"] * 1000 if download.get("ttfb_s") is not None else None,
                  "gateway_ms": gateway.get("rtt_ms")},
    }
