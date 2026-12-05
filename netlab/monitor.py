"""Bounded passive counters and active HTTPS on one portable time axis."""
from contextlib import closing
from datetime import date, datetime, time as midnight, timedelta, timezone
import json
import re
import sqlite3
from math import ceil
from statistics import median
from threading import Event, Lock, Thread
import time
from uuid import uuid4

from gateway import select_gateway
from https_probe import transfer
from local_lock import Busy, FileLease
from monitor_analysis import Bucket, METRICS, SlowResponses, Totals, instant, number, stamp
from monitor_archive import ensure_monitor_report, monitor_report_state
from report import gateway_reason_text, icmp_result_text
from probes import ProcessGroup, QUICK_LIGHT, background, icmp_probe, socket_probe, utc_now
from run_context import ingress_mode, parameter_id
from windows_metrics import START_SECONDS, compare_counters, query_windows, unavailable_query


TARGET = next(item for item in QUICK_LIGHT if item.key == "https_small")
BOOST_INTERVAL = 5
BOOST_WINDOW = 60
BOOST_COOLDOWN = 120
MAX_RESERVE = ceil(BOOST_WINDOW / BOOST_INTERVAL) * TARGET.limit
EVENT_WINDOW = 120
INCIDENT_KINDS = ("manual_mark", "failure", "slow_response")
DEFAULTS = {"target": TARGET.url, "duration": 300, "interval": 30, "passive_interval": 3,
            "bytes_per_probe": TARGET.limit, "max_failures": 3, "max_duration": 86_400,
            "boost": False, "reserve": 0, "max_reserve": MAX_RESERVE,
            "boost_interval": BOOST_INTERVAL, "boost_window": BOOST_WINDOW, "boost_cooldown": BOOST_COOLDOWN}
MAX_POINTS = 960
RAW_DAYS = 14
CLEANABLE = (" FROM monitor_samples WHERE utc<? AND kind IN ('active','passive') AND session_id IN "
             "(SELECT id FROM monitor_sessions WHERE status!='running' AND ended_utc<?)")


def config(raw):
    bounds = {"duration": (60, DEFAULTS["max_duration"]), "interval": (30, 300),
              "passive_interval": (2, 5), "max_failures": (2, 10)}
    output = {}
    for key, (lower, upper) in bounds.items():
        value = raw.get(key, DEFAULTS[key])
        if type(value) is not int or not lower <= value <= upper:
            raise ValueError(f"监测参数 {key} 超出范围。")
        output[key] = value
    base_estimate = ceil(output["duration"] / output["interval"]) * TARGET.limit
    boost = raw.get("boost", DEFAULTS["boost"])
    reserve = raw.get("reserve", DEFAULTS["reserve"])
    ingress = raw.get("ingress", "socks5")
    if type(boost) is not bool:
        raise ValueError("异常加密采样设置无效。")
    if type(reserve) is not int or not 0 <= reserve <= MAX_RESERVE:
        raise ValueError("异常采样预留超过单个窗口的上限。")
    if ingress not in ("socks5", "http_connect"):
        raise ValueError("监测入口方式无效。")
    budget = raw.get("budget", base_estimate + reserve)
    if type(budget) is not int or not reserve <= budget <= base_estimate + reserve:
        raise ValueError("应用载荷预算超出本次采样的上限。")
    return {**output, "budget": budget, "base_budget": budget - reserve, "base_estimate": base_estimate,
            "reserve": reserve, "boost": boost, "ingress": ingress, "target": TARGET.url}


def gap(now, before, wall, previous_wall, seconds):
    return now - before > max(10, seconds * 3) or abs((wall - previous_wall) - (now - before)) > 5


class Failures:
    def __init__(self, count, cooldown=120):
        self.count = count
        self.cooldown = cooldown
        self.streak = 0
        self.open = False
        self.last_alert = float("-inf")

    def feed(self, status, now):
        if status == "ok":
            self.streak = 0
            if self.open:
                self.open = False
                return "recovery", "轻量 HTTPS 恢复成功。"
        elif status not in {"not_measured", "cancelled", "paused"}:
            self.streak += 1
            if not self.open and self.streak >= self.count and now - self.last_alert >= self.cooldown:
                self.open = True
                self.last_alert = now
                return "failure", "轻量 HTTPS 连续失败，可查看各请求原因。"
        else:
            self.streak = 0
        return None


class BoostWindow:
    def __init__(self):
        self.event_id = None
        self.cooldown_until = float("-inf")
        self.until = 0
        self.next_probe = 0

    def request(self, now, event_id, remaining):
        if self.event_id:
            return "active", "已有加密采样窗口，当前标记不会重复启动。"
        if now < self.cooldown_until:
            return "cooldown", "上一加密采样窗口结束未满 120 秒，保留事件标记。"
        if remaining < TARGET.limit:
            return "budget", "异常采样预留不足以覆盖一次轻量探针，保留事件标记。"
        self.event_id = event_id
        self.next_probe = now
        self.until = now + BOOST_WINDOW
        return None

    def close(self, now):
        event_id, self.event_id = self.event_id, None
        self.cooldown_until = now + BOOST_COOLDOWN
        return event_id


def lane_point(before, current, primary):
    usage = compare_counters(before, current, None, require_workload=False)
    valid = [item for item in usage["rows"] if item["rx"] is not None and item["tx"] is not None]
    choices = [item for item in valid if item["scope"] == "physical"]
    if primary is None and choices:
        primary = max(choices, key=lambda item: item["rx"] + item["tx"])["id"]
    interface = next((item for item in choices if item["id"] == primary), {})
    status = "ok" if interface else "not_measured"
    return {"status": status, "window_s": usage.get("seconds") if interface else None,
            "rx_mbps": interface.get("rx_mbps"), "tx_mbps": interface.get("tx_mbps"),
            "rx_bytes": interface.get("rx"), "tx_bytes": interface.get("tx"),
            "interface_name": interface.get("name"),
            "reason": usage.get("reason") or (None if interface else "物理接口不可比较"),
            "interfaces": [{key: item[key] for key in ("id", "name", "scope", "rx", "tx", "rx_mbps", "tx_mbps", "reason")}
                           for item in usage["rows"]]}, primary


class Monitor:
    def __init__(self, store):
        self.store = store
        self.gate = Lock()
        self.finished = Event()
        self.thread = None
        self.active = None
        self.identifier = None
        self.clock_origin = None
        self.ingress = None
        self.pending_marks = []

    def recover(self):
        timestamp = utc_now()
        with closing(self.store.connect()) as connection, connection:
            rows = connection.execute("SELECT id FROM monitor_sessions WHERE status='running'").fetchall()
            connection.execute("UPDATE monitor_sessions SET status='interrupted',ended_utc=? WHERE status='running'",
                               (timestamp,))
            connection.executemany(
                "INSERT INTO monitor_samples(session_id,utc,kind,status,data) VALUES (?,?,'event','interrupted',?)",
                [(row[0], timestamp, json.dumps({"detail": "上次管理进程已退出，退出后的时间缺测。"})) for row in rows])
        for row in rows:
            ensure_monitor_report(self, row[0])

    def start(self, profile, environment, raw):
        options = config(raw)
        current = {"profile_id": profile["id"], "parameter_id": parameter_id(profile["settings"]),
                   "revision": profile["revision"], "settings": {key: profile["settings"].get(key)
                              for key in ("name", "protocol", "port", "device_name")},
                   "environment": dict(environment), "mode": ingress_mode(options["ingress"]), **options}
        if "condition_reference" in profile:
            current["condition_reference"] = profile["condition_reference"]
        identifier = uuid4().hex
        with self.gate:
            if self.thread and self.thread.is_alive():
                raise Busy("已有监测会话，请先停止。")
            timestamp = utc_now()
            with closing(self.store.connect()) as connection, connection:
                connection.execute(
                    "INSERT INTO monitor_sessions(id,started_utc,status,context) VALUES (?,?,'running',?)",
                    (identifier, timestamp, json.dumps(current, ensure_ascii=False)),
                )
            self.finished = Event()
            self.identifier = identifier
            self.clock_origin = (identifier, time.monotonic())
            self.ingress = options["ingress"]
            self.pending_marks = []
            self.thread = Thread(target=self.run, args=(identifier, current), name="netlab-monitor", daemon=True)
            self.thread.start()
        return self.session(identifier)

    def mark(self, *, boost=False):
        if type(boost) is not bool:
            raise ValueError("请确认是否请求短时加密采样。")
        with self.gate:
            if not self.thread or not self.thread.is_alive() or self.finished.is_set():
                raise Busy("请先启动监测，再标记当前异常。")
            timestamp = utc_now()
            event_id = uuid4().hex
            detail = {"event_id": event_id, "boost_requested": boost, "detail": "手动标记此刻网络异常。",
                      "ingress": self.ingress}
            records = [(self.identifier, timestamp, "manual_mark", json.dumps(detail, ensure_ascii=False))]
            queued = boost and len(self.pending_marks) < 16
            if boost and not queued:
                skipped = {"event_id": event_id, "reason": "queue", "detail": "已有待处理请求，仅保存本次标记。"}
                records.append((self.identifier, timestamp, "boost_skipped", json.dumps(skipped, ensure_ascii=False)))
            with closing(self.store.connect()) as connection, connection:
                connection.executemany("INSERT INTO monitor_samples(session_id,utc,kind,status,data) "
                                       "VALUES (?,?,'event',?,?)", records)
            if queued:
                self.pending_marks.append(event_id)
            return {"event_id": event_id, "utc": timestamp, "boost_requested": boost}

    def stop(self):
        with self.gate:
            if not self.thread or not self.thread.is_alive():
                return False
            self.finished.set()
            if self.active:
                self.active.stop()
            return True

    def join(self, seconds):
        if self.thread:
            self.thread.join(seconds)

    def session(self, identifier):
        with closing(self.store.connect()) as connection:
            row = connection.execute("SELECT * FROM monitor_sessions WHERE id=?", (identifier,)).fetchone()
            return session_row(row) if row else None

    def status(self, identifier=None, minutes=60, *, event_id=None, anchor=None, full=False, start_utc=None, end_utc=None):
        validate_range(minutes, event_id, anchor, full, start_utc, end_utc)
        now = datetime.now(timezone.utc)
        with closing(self.store.connect()) as connection:
            rows = connection.execute("SELECT * FROM monitor_sessions ORDER BY started_utc DESC LIMIT 30").fetchall()
            sessions = [session_with_report(connection, row, self.store.root) for row in rows]
            current = next((row for row in sessions if row["status"] == "running"), None)
            if anchor == "live" and not event_id and start_utc is None:
                selected = current
            elif identifier:
                selected = selected_session(connection, identifier, self.store.root)
            elif anchor == "end":
                selected = next((row for row in sessions if row["status"] != "running"), None)
            else:
                selected = current or (sessions[0] if sessions else None)
            window = window_bounds(connection, selected, now, minutes, event_id, anchor, full, start_utc, end_utc)
            if selected:
                session_id = selected["id"]
                summary, points = read_timeline(connection, selected, window)
                events, event_index = read_events(connection, session_id, window)
                recent = recent_statistics(connection, selected, now, window["session_start_utc"])
                summary["gap_events"] = window["gap_events"]
                reference = comparison_reference(connection, selected)
            else:
                elapsed = ((instant(window["end_utc"]) - instant(window["start_utc"])).total_seconds()
                           if window["start_utc"] else 0)
                summary = Totals().view(elapsed)
                points, events, event_index, recent = [], [], [], {}
                reference = {"mode": "unavailable", "reason": "暂无监测会话。"}
            activity = probe_activity(connection, current)
            return {"current": current, "current_snapshot": snapshot(connection, current, now, activity, self.clock_origin),
                    "sessions": sessions, "selected": selected, "points": points,
                    "events": events, "event_index": event_index, "window": window,
                    "activity": activity, "recent": recent, "reference": reference,
                    "window_summary": summary, "summary": selected["summary"] if selected else {}, "defaults": DEFAULTS}

    def samples(self, identifier, minutes=60, *, event_id=None, anchor=None, full=False, start_utc=None,
                end_utc=None, kind=None, offset=0, limit=100):
        validate_page(offset, limit)
        validate_range(minutes, event_id, anchor, full, start_utc, end_utc)
        if kind not in (None, "active", "passive", "event"):
            raise ValueError("监测样本类型无效。")
        with closing(self.store.connect()) as connection:
            selected = selected_session(connection, identifier, self.store.root)
            window = window_bounds(connection, selected, datetime.now(timezone.utc), minutes, event_id,
                                   anchor, full, start_utc, end_utc)
            filters = " AND kind=?" if kind else " AND kind IN ('active','passive')"
            parameters = window_args(selected, window) + ((kind,) if kind else ())
            total = connection.execute("SELECT count(*)" + SAMPLE_RANGE + filters, parameters).fetchone()[0]
            window["raw_count"] = total
            rows = connection.execute("SELECT utc,kind,status,data" + SAMPLE_RANGE + filters +
                                      " ORDER BY utc,id LIMIT ? OFFSET ?", (*parameters, limit, offset))
            points = [sample_row(row) for row in rows]
        return {"points": points, "window": window, "total": total, "offset": offset, "limit": limit,
                "more": offset + len(points) < total}

    def history(self, *, profile=None, from_date=None, to_date=None, offset=0, limit=30):
        validate_page(offset, limit)
        filters, parameters = ["status!='running'"], []
        if profile:
            if not isinstance(profile, str) or len(profile) > 64:
                raise ValueError("监测档案编号无效。")
            filters.append("json_extract(context,'$.profile_id')=?")
            parameters.append(profile)
        if from_date:
            filters.append("started_utc>=?")
            parameters.append(local_day(from_date))
        if to_date:
            filters.append("started_utc<?")
            parameters.append(local_day(to_date, next_day=True))
        if from_date and to_date and parameters[-2] >= parameters[-1]:
            raise ValueError("监测筛选起始日期晚于结束日期。")
        with closing(self.store.connect()) as connection:
            rows = connection.execute("SELECT * FROM monitor_sessions WHERE " + " AND ".join(filters) +
                                      " ORDER BY started_utc DESC,id DESC LIMIT ? OFFSET ?", (*parameters, limit + 1, offset))
            sessions = [session_with_report(connection, row, self.store.root) for row in rows]
        return {"sessions": sessions[:limit], "offset": offset, "limit": limit, "more": len(sessions) > limit}

    def cleanup_preview(self, days=RAW_DAYS):
        stamp = retention_cutoff(days)
        with closing(self.store.connect()) as connection:
            count = connection.execute("SELECT count(*)" + CLEANABLE, (stamp, stamp)).fetchone()[0]
        return {"count": count, "days": days, "before": stamp}

    def cleanup(self, days=RAW_DAYS, *, before=None, expected_count=None):
        stamp = retention_cutoff(days)
        if before is not None:
            reviewed = datetime.fromisoformat(before).astimezone(timezone.utc).isoformat(timespec="milliseconds")
            if reviewed != before or reviewed > stamp:
                raise ValueError("清理日期已失效，请重新预览。")
            stamp = reviewed
        with closing(self.store.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            affected = connection.execute("SELECT session_id,count(*) AS amount" + CLEANABLE +
                                          " GROUP BY session_id", (stamp, stamp)).fetchall()
            if expected_count is not None:
                count = sum(row["amount"] for row in affected)
                if count != expected_count:
                    raise ValueError("待清理的样本已变化，请重新预览。")
            removed = connection.execute("DELETE" + CLEANABLE, (stamp, stamp)).rowcount
            connection.executemany(
                "UPDATE monitor_sessions SET summary=json_set(summary,'$.raw_cleanup_before',?,'$.raw_removed_count',"
                "coalesce(json_extract(summary,'$.raw_removed_count'),0)+?) WHERE id=?",
                [(stamp, row["amount"], row["session_id"]) for row in affected])
            return removed

    def changed(self, frozen):
        selected = self.store.latest_profile()
        environment = self.store.environment()
        reference = frozen.get("condition_reference") or {"selected_profile_id": frozen["profile_id"],
                                                          "environment": frozen["environment"]}
        if ((selected["id"] if selected else None) != reference["selected_profile_id"]
                or any(environment.get(key) != reference["environment"].get(key) for key in ("tun", "network_id"))):
            return True
        current = (selected if selected and selected["id"] == frozen["profile_id"]
                   else self.store.profile(frozen["profile_id"], active_only=True))
        return not current or parameter_id(current["settings"]) != frozen["parameter_id"]

    def active_probe(self, port, group, gateway, ingress="socks5"):
        gateway = gateway or {}
        try:
            with FileLease(self.store.root, "active-probe"):
                with FileLease(self.store.root, "quick"):
                    pass
                socket_result = socket_probe("socks_port", "127.0.0.1", port, seconds=0.7)
                if socket_result["status"] == "ok":
                    sample = transfer(port, TARGET, group, ingress=ingress)
                else:
                    sample = {"status": socket_result["status"], "failure_stage": "local_tcp",
                              "failure_stage_label": "本地 TCP 连接", "error": socket_result.get("error")}
        except Busy:
            return {"status": "paused", "reason": "快测或本地自检正在使用探针。", "actual_bytes": 0,
                    "entry_method": ingress}
        echo = {}
        if gateway.get("status") == "selected" and not group.cancelled.is_set():
            # ICMP has its own short cutoff; a spent HTTPS budget or cancellation cannot extend the active lease.
            echo = icmp_probe("gateway_icmp", gateway["address"], group)
        return {"status": sample["status"], "actual_bytes": sample.get("actual_bytes"),
                "ttfb_ms": millis(sample.get("ttfb_s")), "total_ms": millis(sample.get("total_s")),
                "rtt_ms": echo.get("rtt_ms"), "reason": sample.get("error"),
                "http": sample.get("http"), "method": sample.get("method"), "request_target": TARGET.url,
                "entry_method": ingress, "stages": sample.get("stages") or [],
                "failure_stage": sample.get("failure_stage"), "failure_stage_label": sample.get("failure_stage_label"),
                "gateway_selection": {**gateway, "reason_label": gateway_reason_text(gateway.get("reason"))},
                "gateway_status": echo.get("status", "not_measured"), "gateway_result_label": icmp_result_text(echo),
                "gateway_code": echo.get("icmp_code"), "gateway_evidence": echo.get("icmp_evidence")}

    def write(self, identifier, batch, summary, *, status=None):
        with closing(self.store.connect()) as connection, connection:
            connection.executemany(
                "INSERT INTO monitor_samples(session_id,utc,kind,status,data) VALUES (?,?,?,?,?)",
                [(identifier, stamp, kind, state, json.dumps(data, ensure_ascii=False))
                 for stamp, kind, state, data in batch],
            )
            if status is None:
                connection.execute("UPDATE monitor_sessions SET summary=? WHERE id=?", (json.dumps(summary), identifier))
            else:
                connection.execute("UPDATE monitor_sessions SET summary=?,status=?,ended_utc=? WHERE id=?",
                                   (json.dumps(summary), status, utc_now(), identifier))
        batch.clear()

    def run(self, identifier, data):
        batch = []
        totals = session_totals(data)
        planned = routine_planned(data)
        failures = Failures(data["max_failures"])
        slow = SlowResponses()
        boost = BoostWindow()
        start = last = time.monotonic()
        last_wall = time.time()
        end = start + data["duration"]
        passive_at, active_at = start, start + 0.45
        passive = active = before = primary = None
        budget_seen = False
        port = data["settings"]["port"]
        ingress = data["ingress"]
        outcome = "stopped"
        active_since = 0
        active_source = "base"
        active_event_id = None
        incident_id = None
        slow_incident_id = None
        boosted_incident = None
        sample_cancel_reason = None
        passive_started = 0
        passive_late = False
        gateway_data = unavailable_query("gateways", "not_measured")
        latest_counters = unavailable_query("counters", "not_measured")
        gateway_task = background(query_windows, "gateways", port, ProcessGroup(), seconds=1.0)
        gateway_refresh = start + max(2, data["interval"] - 2)
        gateway_task_stale = False
        context_at = start

        def event(kind, detail, **evidence):
            batch.append((utc_now(), "event", kind, {"detail": detail, **evidence}))

        def point(kind, sample):
            recorded = utc_now()
            batch.append((recorded, kind, sample["status"], sample))
            totals.add(kind, {**sample, "utc": recorded})

        def active_point(sample):
            point("active", {**sample, "attempt_utc": active_since, "cadence": active_source,
                             "event_id": active_event_id, "ingress": ingress, "entry_method": ingress})

        def request_boost(now, event_id):
            nonlocal boosted_incident
            remaining = data["reserve"] - totals.boost_used
            skipped = ("active", "当前持续异常已记录过一次加密采样。") if (
                incident_id and incident_id == boosted_incident) else boost.request(now, event_id, remaining)
            if skipped:
                reason, detail = skipped
                event("boost_skipped", detail, event_id=event_id, reason=reason)
            else:
                boosted_incident = incident_id
                boost.until = min(boost.until, end)
                event("boost_start", "短时加密采样开始，使用独立的异常采样预留。",
                      event_id=event_id, interval_seconds=BOOST_INTERVAL, window_seconds=BOOST_WINDOW,
                      remaining_reserve=remaining)

        event("start", "已启动本机网卡观测与限量轻量探针。", ingress=ingress)
        try:
            while not self.finished.is_set():
                now = time.monotonic()
                wall = time.time()
                if now >= context_at:
                    context_at = now + 1
                    if self.changed(data):
                        outcome = "context_changed"
                        event("context_changed", "档案、技术参数或接入环境已变化。请确认当前路径后启动新一段。",
                              ingress=ingress)
                        break
                if gap(now, last, wall, last_wall, data["passive_interval"]):
                    before = None
                    latest_counters = unavailable_query("counters", "not_measured")
                    gateway_data = unavailable_query("gateways", "not_measured")
                    gateway_refresh = now
                    gateway_task_stale = gateway_task is not None
                    passive_at, active_at = now, now + min(5, data["interval"])
                    if self.active:
                        sample_cancel_reason = "时间中断，探针未纳入连续失败"
                        self.active.stop()
                    if passive and not passive.done():
                        passive_late = True
                    failures.feed("not_measured", now)
                    totals.failure_streak = 0
                    slow = SlowResponses()
                    slow_incident_id = None
                    if boost.event_id:
                        event("boost_end", "时钟或睡眠中断，结束本次加密采样。",
                              event_id=boost.close(now), reason="gap")
                    point("passive", {"status": "not_measured", "reason": "睡眠或时钟跳变，窗口缺测。"})
                    event("gap", "检测到睡眠、时钟变化或进程中断。缺测时段保留为空。")
                last, last_wall = now, wall
                if now >= end:
                    outcome = "complete"
                    break
                if gateway_task and gateway_task.done():
                    try:
                        reading = gateway_task.result()
                        if not gateway_task_stale:
                            gateway_data = reading
                    except (ValueError, OSError):
                        gateway_data = unavailable_query("gateways", "failed")
                    gateway_task = None
                if gateway_task is None and now >= gateway_refresh and (not budget_seen or boost.event_id):
                    gateway_refresh = now + data["interval"]
                    gateway_data = unavailable_query("gateways", "not_measured")
                    gateway_task_stale = False
                    gateway_task = background(query_windows, "gateways", port, ProcessGroup(), seconds=1.0)
                if passive and passive.done():
                    current = passive.result()
                    passive = None
                    latest_counters = current if not passive_late else unavailable_query("counters", "not_measured")
                    if passive_late:
                        before = None
                    elif current["status"] == "ok":
                        if before:
                            sample, primary = lane_point(before, current, primary)
                            point("passive", sample)
                        before = current
                    else:
                        before = None
                        point("passive", {"status": "not_measured", "reason": current["status"]})
                    passive_late = False
                if passive and now - passive_started > START_SECONDS and not passive_late:
                    passive_late = True
                    latest_counters = unavailable_query("counters", "timeout")
                    before = None
                    point("passive", {"status": "not_measured", "reason": "网卡读取超出截止。"})
                if now >= passive_at:
                    passive_at = now + data["passive_interval"]
                    if passive is None:
                        passive = background(query_windows, "counters", port, ProcessGroup(),
                                             seconds=START_SECONDS)
                        passive_started = now
                if active and active.done():
                    sample = active.result()
                    active = None
                    with self.gate:
                        self.active = None
                    if sample_cancel_reason:
                        sample = {**sample, "status": "paused", "reason": sample_cancel_reason}
                        sample_cancel_reason = None
                    active_point(sample)
                    result = failures.feed(sample["status"], now)
                    latency = slow.feed({**sample, "cadence": active_source}, now)
                    if latency:
                        phase = latency.pop("kind")
                        if phase == "slow_response":
                            slow_incident_id = uuid4().hex
                            event(phase, "连续两次常规探针首字节偏慢。与本场次的成功样本对照，原因未知。",
                                  event_id=slow_incident_id, ingress=ingress, **latency)
                        else:
                            event(phase, "常规探针首字节回到本场次参考阈值以内。",
                                  event_id=slow_incident_id, ingress=ingress, **latency)
                            slow_incident_id = None
                    origin = active_event_id or incident_id
                    if sample["status"] not in {"ok", "not_measured", "cancelled", "paused"}:
                        event("probe_failure", "单次轻量 HTTPS 探针未成功，可查看请求阶段。",
                              event_id=origin, cadence=active_source, probe_status=sample["status"],
                              failure_stage=sample.get("failure_stage"), failure_stage_label=sample.get("failure_stage_label"),
                              ingress=ingress)
                    if result:
                        kind, detail = result
                        if kind == "failure":
                            incident_id = uuid4().hex
                            event(kind, "持续异常。" + detail, event_id=incident_id, ingress=ingress,
                                  failure_stage=sample.get("failure_stage"), consecutive=failures.streak)
                            if data["boost"]:
                                request_boost(now, incident_id)
                        else:
                            event(kind, detail, event_id=incident_id, ingress=ingress)
                            incident_id = None
                if active and self.active and not self.active.cancelled.is_set():
                    try:
                        with FileLease(self.store.root, "quick"):
                            pass
                    except Busy:
                        sample_cancel_reason = "手动快测开始，主动探针暂停。"
                        self.active.stop()
                        event("quick_pause", sample_cancel_reason)
                base_remaining = data["base_budget"] - totals.base_used
                reserve_remaining = data["reserve"] - totals.boost_used
                if active is None and not budget_seen and (base_remaining < TARGET.limit or totals.base_attempts >= planned):
                    completed = totals.base_attempts >= planned
                    if completed:
                        detail = "常规探针已完成全部计划次数，剩余时间继续记录网卡流量。"
                    else:
                        detail = ("日常主动探针预算已到限，网卡观测继续。异常采样须使用预留。" if data["reserve"]
                                  else "主动探针预算已到限，网卡观测继续。")
                    event("budget", detail, reason="routine_complete" if completed else "base_budget",
                          routine_attempts=totals.base_attempts, routine_planned=planned)
                    budget_seen = True
                if boost.event_id and active is None and (now >= boost.until or reserve_remaining < TARGET.limit):
                    reason = "budget" if reserve_remaining < TARGET.limit else "window_complete"
                    detail = "异常采样预留不足，恢复日常节奏。" if reason == "budget" else "短时加密采样窗口结束。"
                    event("boost_end", detail, event_id=boost.close(now), reason=reason)
                with self.gate:
                    requests, self.pending_marks = self.pending_marks, []
                for requested in requests:
                    request_boost(now, requested)
                boosted = bool(boost.event_id)
                due = (now >= boost.next_probe and now < boost.until and reserve_remaining >= TARGET.limit) if boosted else (
                    now >= active_at and not budget_seen)
                if active is None and due:
                    active_source = "boost" if boosted else "base"
                    active_event_id = boost.event_id if boosted else incident_id
                    deadline = min(now + TARGET.seconds, end, boost.until if boosted else end)
                    if boosted:
                        boost.next_probe = now + BOOST_INTERVAL
                    else:
                        active_at = now + data["interval"]
                    gateway = select_gateway(gateway_data, latest_counters)
                    with self.gate:
                        if not self.finished.is_set():
                            self.active = ProcessGroup(deadline)
                            active = background(self.active_probe, port, self.active, gateway, ingress)
                            active_since = utc_now()
                if batch:
                    self.write(identifier, batch, totals.view(now - start))
                self.finished.wait(0.15)
        except (OSError, ValueError, KeyError, sqlite3.Error) as error:
            outcome = "interrupted"
            event("interrupted", f"本地监测被中断（{type(error).__name__}）。")
        finally:
            with self.gate:
                self.finished.set()
                pending, self.pending_marks = self.pending_marks, []
                if self.active:
                    self.active.stop()
                    self.active = None
            if active:
                try:
                    last_sample = active.result(timeout=1.3)
                    if sample_cancel_reason:
                        last_sample = {**last_sample, "status": "paused", "reason": sample_cancel_reason}
                    active_point(last_sample)
                except (TimeoutError, OSError, ValueError):
                    active_point({"status": "not_measured", "reason": "停止时未取得完整探针证据。",
                                  "unobserved_reserved_bytes": TARGET.limit})
            if boost.event_id:
                event("boost_end", "本段监测结束，加密采样一并停止。",
                      event_id=boost.close(time.monotonic()), reason="session_end")
            for requested in pending:
                event("boost_skipped", "本段监测已结束，仅保存事件标记。", event_id=requested, reason="session_end")
            event("end", {"stopped": "已手动停止。", "complete": "已达到确认的监测时长。",
                          "context_changed": "当前路径发生变化，已结束本段。"}.get(outcome, "本段已中断。"))
            self.write(identifier, batch, totals.view(time.monotonic() - start), status=outcome)
            ensure_monitor_report(self, identifier)


SAMPLE_RANGE = " FROM monitor_samples WHERE session_id=? AND utc>=? AND utc<=?"
INCIDENTS = ("SELECT utc,status,data FROM monitor_samples WHERE session_id=? AND kind='event' "
             "AND status IN (?,?,?)")
POINT_CAPS = {"passive": MAX_POINTS, "active": MAX_POINTS // 3}


def validate_page(offset, limit):
    if type(offset) is not int or type(limit) is not int or not (0 <= offset <= 100_000 and 1 <= limit <= 200):
        raise ValueError("监测查询分页无效。")


def utc_bound(value):
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("监测时间范围无效。")
    moment = instant(value)
    if moment.tzinfo is None:
        raise ValueError("监测起止时间须包含时区。")
    return moment.astimezone(timezone.utc)


def validate_range(minutes, event_id, anchor, full, start_utc, end_utc):
    if type(minutes) is not int or not 1 <= minutes <= 1440:
        raise ValueError("监测查看时段应为 1–1440 分钟。")
    if anchor not in (None, "live", "end") or type(full) is not bool:
        raise ValueError("监测查看模式无效。")
    if event_id is not None and not (isinstance(event_id, str) and re.fullmatch(r"[0-9a-f]{32}", event_id)):
        raise ValueError("监测事件标识无效。")
    clip = start_utc is not None or end_utc is not None
    if sum((clip, full, event_id is not None)) > 1:
        raise ValueError("请只选择一种监测查看范围。")
    if clip:
        start, end = utc_bound(start_utc), utc_bound(end_utc)
        if not 0 <= (end - start).total_seconds() <= DEFAULTS["max_duration"]:
            raise ValueError("监测起止时间须有效且跨度不超过 24 小时。")


def local_day(value, *, next_day=False):
    try:
        day = date.fromisoformat(value) + timedelta(days=next_day)
        return stamp(datetime.combine(day, midnight.min).astimezone(timezone.utc))
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("监测筛选日期格式无效。") from error


def session_with_report(connection, row, root):
    session = session_row(row)
    if session["status"] != "running":
        session["report"] = monitor_report_state(connection, session["id"], root)
    return session


def selected_session(connection, identifier, root):
    row = connection.execute("SELECT * FROM monitor_sessions WHERE id=?", (identifier,)).fetchone()
    if not row:
        raise LookupError("监测会话不存在。")
    return session_with_report(connection, row, root)


def window_args(selected, window):
    return selected["id"], window["start_utc"], window["end_utc"]


def session_span(connection, selected, now):
    if not selected:
        return None, None, None
    end = instant(selected["ended_utc"]) if selected["ended_utc"] else now
    query = "SELECT utc FROM monitor_samples WHERE session_id=? ORDER BY utc "
    earliest = connection.execute(query + "ASC LIMIT 1", (selected["id"],)).fetchone()
    latest = connection.execute(query + "DESC LIMIT 1", (selected["id"],)).fetchone()
    start = min(instant(selected["started_utc"]), end)
    if earliest:
        start = min(start, instant(earliest["utc"]))
    recorded_end = max(end, instant(latest["utc"])) if latest else end
    return start, end, recorded_end


def window_bounds(connection, selected, now, minutes, event_id, anchor, full, start_utc, end_utc):
    session_start, session_end, recorded_end = session_span(connection, selected, now)
    start, end = now - timedelta(minutes=minutes), now
    mode = anchor or "end"
    if start_utc is not None:
        start, end, mode = utc_bound(start_utc), utc_bound(end_utc), "clip"
    elif event_id:
        if not selected:
            raise LookupError("此监测会话没有对应事件。")
        target = connection.execute(INCIDENTS + " AND json_extract(data,'$.event_id')=? LIMIT 1",
                                    (selected["id"], *INCIDENT_KINDS, event_id)).fetchone()
        if target is None:
            raise LookupError("此监测会话没有对应事件。")
        center = instant(target["utc"])
        start = max(session_start, center - timedelta(seconds=EVENT_WINDOW))
        end = min(recorded_end, center + timedelta(seconds=EVENT_WINDOW))
        mode = "event"
    elif selected and full:
        start = session_start
        end = session_end if anchor == "live" and not selected["ended_utc"] else recorded_end
        mode = "live" if anchor == "live" and not selected["ended_utc"] else "full"
    elif selected:
        end = session_end if anchor != "live" or not selected["ended_utc"] else now
        start = max(session_start, end - timedelta(minutes=minutes))
    elif anchor == "live":
        start = end = None
    domain_end = (session_end if anchor == "live" and selected and not selected["ended_utc"] and not event_id
                  else recorded_end)
    return {"start_utc": stamp(start) if start else None, "end_utc": stamp(end) if end else None,
            "session_start_utc": stamp(session_start) if session_start else None,
            "session_end_utc": stamp(domain_end) if domain_end else None,
            "event_id": event_id, "anchor": mode, "auto": mode == "live" and full,
            "raw_count": 0, "point_count": 0, "aggregated": False, "bucket_seconds": None,
            "cleaned": False, "event_count": 0, "gap_events": 0, "first_sample_utc": None, "last_sample_utc": None}


def sample_row(row):
    return {**json.loads(row["data"]), "utc": row["utc"], "kind": row["kind"], "status": row["status"]}


def session_totals(selected):
    return Totals(passive_interval=selected.get("passive_interval", DEFAULTS["passive_interval"]),
                  active_interval=selected.get("interval", DEFAULTS["interval"]))


def read_timeline(connection, selected, window):
    args = window_args(selected, window)
    counts = {row["kind"]: row["amount"] for row in connection.execute(
        "SELECT kind,count(*) AS amount" + SAMPLE_RANGE + " AND kind IN ('active','passive') GROUP BY kind", args)}
    window["raw_count"] = sum(counts.values())
    cleanup = selected["summary"].get("raw_cleanup_before")
    session_stats = selected["summary"]
    if cleanup:
        window["cleaned"] = window["start_utc"] < cleanup and window["end_utc"] >= selected["started_utc"]
    elif (selected.get("ended_utc") and window["start_utc"] <= selected["ended_utc"]
          and window["end_utc"] >= selected["started_utc"]
          and (session_stats.get("active_attempts") or session_stats.get("valid_windows"))):
        present = connection.execute("SELECT 1 FROM monitor_samples WHERE session_id=? "
                                     "AND kind IN ('active','passive') LIMIT 1", (selected["id"],)).fetchone()
        window["cleaned"] = present is None
    start, end = instant(window["start_utc"]), instant(window["end_utc"])
    elapsed = (end - start).total_seconds()
    aggregate = any(counts.get(kind, 0) > maximum for kind, maximum in POINT_CAPS.items())
    if aggregate:
        # At most two endpoints, two extrema per metric and three discontinuity classes per bucket and lane.
        slots = min(POINT_CAPS[kind] // (5 + 2 * len(keys)) for kind, keys in METRICS.items())
        width = max(1, ceil(elapsed / slots))
        window.update(aggregated=True, bucket_seconds=width)
    totals = session_totals(selected)
    points, buckets, previous = [], {}, {}
    interface_rows = []
    rows = connection.execute("SELECT utc,kind,status,data" + SAMPLE_RANGE +
                              " AND kind IN ('active','passive') ORDER BY utc,id", args)
    for row in rows:
        point = sample_row(row)
        totals.add(point["kind"], point)
        if window["first_sample_utc"] is None:
            window["first_sample_utc"] = point["utc"]
        window["last_sample_utc"] = point["utc"]
        interfaces = point.pop("interfaces", None)
        if not aggregate:
            points.append(point)
            if interfaces:
                interface_rows.append((point, interfaces))
                if len(interface_rows) > 3:
                    interface_rows.pop(0)
            continue
        kind = point["kind"]
        moment = instant(point["utc"])
        interval = totals.passive_interval if kind == "passive" else totals.active_interval
        prior = previous.get(kind)
        if prior and (moment - prior).total_seconds() > max(10, interval * 2):
            missing_at = prior + timedelta(seconds=interval)
            index = min(slots - 1, int((missing_at - start).total_seconds() // width))
            buckets.setdefault((kind, index), Bucket()).add(
                {"utc": stamp(missing_at), "kind": kind, "status": "not_measured", "gap": True,
                 "reason": "此采样间隔没有记录。"}, implicit=True)
        index = min(slots - 1, int((moment - start).total_seconds() // width))
        buckets.setdefault((kind, index), Bucket()).add(point)
        previous[kind] = moment
    if aggregate:
        points = [point for (_, index), bucket in buckets.items()
                  for point in bucket.points(start + timedelta(seconds=index * width),
                                             min(end, start + timedelta(seconds=(index + 1) * width)))]
        points.sort(key=lambda item: item["utc"])
    else:
        for point, interfaces in interface_rows:
            point["interfaces"] = interfaces
    window["point_count"] = len(points)
    return totals.view(elapsed), points


def read_events(connection, identifier, window):
    incident_index = connection.execute(INCIDENTS + " ORDER BY utc DESC,id DESC LIMIT 120", (identifier, *INCIDENT_KINDS))
    indexed = [event_row(row) for row in reversed(incident_index.fetchall())]
    args = identifier, window["start_utc"], window["end_utc"]
    counts = connection.execute("SELECT count(*) AS events, sum(status='gap') AS gaps" + SAMPLE_RANGE +
                                " AND kind='event'", args).fetchone()
    window.update(event_count=counts["events"], gap_events=counts["gaps"] or 0)
    events = connection.execute("SELECT utc,status,data" + SAMPLE_RANGE +
                                " AND kind='event' ORDER BY utc DESC,id DESC LIMIT 120", args).fetchall()
    return [event_row(row) for row in reversed(events)], indexed


def recent_statistics(connection, selected, now, session_start):
    end = instant(selected["ended_utc"]) if selected["ended_utc"] else now
    start = min(instant(session_start), end)
    starts = {minutes: max(start, end - timedelta(minutes=minutes)) for minutes in (5, 15)}
    groups = {minutes: session_totals(selected) for minutes in starts}
    rows = connection.execute("SELECT utc,kind,status,data" + SAMPLE_RANGE +
                              " AND kind IN ('active','passive') ORDER BY utc,id",
                              (selected["id"], stamp(starts[15]), stamp(end)))
    for row in rows:
        point = sample_row(row)
        for minutes, cutoff in starts.items():
            if point["utc"] >= stamp(cutoff):
                groups[minutes].add(point["kind"], point)
    return {str(minutes): {**totals.view((end - starts[minutes]).total_seconds()),
                           "start_utc": stamp(starts[minutes]), "end_utc": stamp(end)}
            for minutes, totals in groups.items()}


def comparison_reference(connection, selected):
    environment = selected.get("environment") or {}
    current_count = selected["summary"].get("base_ttfb_valid_samples", 0)
    progress = {"current_samples": current_count, "current_needed": max(0, 5 - current_count), "minimum_per_session": 5}
    absent = [label for label, valid in (("线路参数", selected.get("parameter_id")), ("接入网络", environment.get("network_id")),
                                       ("TUN 声明", environment.get("tun") in ("on", "off"))) if not valid]
    if absent:
        return {**progress, "mode": "unavailable", "missing_conditions": absent,
                "reason": f"缺少{'、'.join(absent)}，暂缺可比历史。"}
    started = instant(selected["started_utc"])
    local = started.astimezone()
    clock = local.hour * 60 + local.minute
    rows = connection.execute(
        "SELECT started_utc,summary FROM monitor_sessions WHERE ended_utc<? AND ended_utc>=? "
        "AND status IN ('stopped','complete') AND json_extract(context,'$.parameter_id')=? "
        "AND json_extract(context,'$.environment.network_id')=? AND json_extract(context,'$.environment.tun')=? "
        "AND coalesce(json_extract(context,'$.ingress'),'socks5')=? "
        "AND coalesce(json_extract(context,'$.target'),?)=? ORDER BY ended_utc DESC LIMIT 60",
        (selected["started_utc"], stamp(started - timedelta(days=30)), selected["parameter_id"],
         environment["network_id"], environment["tun"], selected["ingress"], TARGET.url, selected.get("target", TARGET.url)))
    medians, samples = [], 0
    for row in rows:
        local = instant(row["started_utc"]).astimezone()
        diff = abs(clock - (local.hour * 60 + local.minute))
        if min(diff, 1440 - diff) > 120:
            continue
        stats = json.loads(row["summary"])
        count = stats.get("base_ttfb_valid_samples") or 0
        value = stats.get("base_ttfb_median_ms")
        if count >= 5 and value is not None:
            samples += count
            medians.append(value)
    count = len(medians)
    return {**progress, "mode": "matched" if medians else "unavailable", "session_count": count, "sample_count": samples,
            "ttfb_median_ms": median(medians) if medians else None,
            "reason": ("同线路参数、入口、接入网络和 TUN 的近 30 天同类时段，以各场次的中位数对照。"
                       if medians else "暂无符合线路、入口、网络和相近时段条件且有效样本足够的历史。")}


def routine_planned(session):
    return ceil(session.get("duration", DEFAULTS["duration"]) / session.get("interval", DEFAULTS["interval"]))


def probe_activity(connection, current):
    if not current:
        return "stopped"
    latest = connection.execute("SELECT status FROM monitor_samples WHERE session_id=? AND kind='event' "
                                "AND status IN ('boost_start','boost_end') ORDER BY id DESC LIMIT 1", (current["id"],)).fetchone()
    if latest and latest["status"] == "boost_start":
        return "boost"
    summary = current["summary"]
    if summary.get("base_attempts", 0) >= routine_planned(current):
        return "routine_complete"
    if current.get("base_budget", current.get("budget", 0)) - summary.get("base_used", summary.get("used", 0)) < TARGET.limit:
        return "passive_only"
    return "paused" if summary.get("last_active_status") == "paused" else "routine"


SNAPSHOT_STATS = (
    "active_attempts", "active_ok", "active_failed", "active_failure_pct", "base_attempts", "boost_attempts",
    "active_paused", "active_missing", "active_cancelled", "last_success_utc", "last_probe_utc",
    "last_active_status", "last_active_utc", "ttfb_median_ms", "latest_ttfb_ms", "slowest_ttfb_ms",
    "ttfb_p95_ms", "ttfb_valid_samples", "ttfb_p95_minimum", "total_median_ms", "total_p95_ms",
    "rtt_latest_ms", "rtt_latest_utc", "longest_failure_streak", "valid_windows", "used",
)


def snapshot(connection, current, now, activity, clock_origin):
    if not current:
        return None
    source = current["summary"]
    stats = {key: source[key] for key in SNAPSHOT_STATS if key in source}
    identifier = current["id"]
    if "last_success_utc" not in source:
        last_success = connection.execute("SELECT utc FROM monitor_samples WHERE session_id=? "
                                          "AND kind='active' AND status='ok' ORDER BY id DESC LIMIT 1", (identifier,)).fetchone()
        stats["last_success_utc"] = last_success["utc"] if last_success else None

    captured = source.get("last_passive_utc")
    interface_name = source.get("last_interface_name")
    status = source.get("last_passive_status")
    rx, tx = source.get("rx_latest_mbps"), source.get("tx_latest_mbps")
    if "last_passive_status" not in source:
        row = connection.execute("SELECT utc,kind,status,data FROM monitor_samples WHERE session_id=? "
                                 "AND kind='passive' ORDER BY id DESC LIMIT 1", (identifier,)).fetchone()
        if row:
            probe = sample_row(row)
            captured, interface_name, status = probe["utc"], probe.get("interface_name"), probe["status"]
            rx, tx = probe.get("rx_mbps"), probe.get("tx_mbps")
    age = (now - instant(captured)).total_seconds() if captured else None
    recent = (status == "ok" and age is not None and 0 <= age <= max(10, current.get("passive_interval", 3) * 3)
              and number(rx) and number(tx))
    interface = {"name": interface_name, "utc": captured, "state": "recent" if recent else "stale" if captured else "unavailable",
                 "rx_mbps": rx if recent else None, "tx_mbps": tx if recent else None}
    row = connection.execute("SELECT utc,status,data FROM monitor_samples WHERE session_id=? AND kind='event' "
                             "AND status IN ('slow_response','slow_recovery','gap') ORDER BY id DESC LIMIT 1",
                             (identifier,)).fetchone()
    slow_event = {**event_row(row), "active": row["status"] == "slow_response"} if row and row["status"] != "gap" else None
    duration = current.get("duration", DEFAULTS["duration"])
    elapsed = source.get("elapsed_seconds")
    if clock_origin and identifier == clock_origin[0]:
        elapsed = max(0, time.monotonic() - clock_origin[1])
    if not number(elapsed):
        elapsed = max(0, (now - instant(current["started_utc"])).total_seconds())
    return {"id": identifier, "status": current["status"], "settings": current.get("settings", {}),
            "environment": current.get("environment", {}), "ingress": current["ingress"], "started_utc": current["started_utc"],
            "duration": duration, "elapsed_seconds": elapsed, "remaining_seconds": max(0, duration - elapsed),
            "routine_planned": routine_planned(current), "activity": activity, "stats": stats, "interface": interface,
            "slow_event": slow_event}


def millis(seconds):
    return seconds * 1000 if seconds is not None else None


def retention_cutoff(days):
    if type(days) is not int or not 1 <= days <= 365:
        raise ValueError("保留期须为 1–365 天。")
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="milliseconds")


def event_row(row):
    return {"utc": row["utc"], "kind": row["status"], **json.loads(row["data"])}


def session_row(row):
    item = dict(row)
    summary = json.loads(item.pop("summary"))
    context = json.loads(item.pop("context"))
    ingress = context.get("ingress", "socks5")
    return {**context, **item, "ingress": ingress, "summary": summary, "used": summary.get("used", 0)}


def render_report(data):
    from monitor_report import render_report as render

    return render(data)
