"""Bounded passive counters and active HTTPS on one portable time axis."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from html import escape
import json
import re
import sqlite3
from math import ceil
from statistics import median
from threading import Event, Lock, Thread
import time
from uuid import uuid4

from gateway import select_gateway
from history import display_bytes, display_number
from https_probe import transfer
from local_lock import Busy, FileLease
from report import gateway_reason_text, icmp_result_text, status_text
from probes import ProcessGroup, QUICK_LIGHT, background, icmp_probe, socket_probe, utc_now
from run_context import ingress_label, ingress_mode, parameter_id
from windows_metrics import START_SECONDS, compare_counters, query_windows, unavailable_query


TARGET = next(item for item in QUICK_LIGHT if item.key == "https_small")
BOOST_INTERVAL = 5
BOOST_WINDOW = 60
BOOST_COOLDOWN = 120
MAX_RESERVE = ceil(BOOST_WINDOW / BOOST_INTERVAL) * TARGET.limit
EVENT_WINDOW = 120
INCIDENT_KINDS = ("manual_mark", "failure")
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
            "reserve": reserve, "boost": boost, "ingress": ingress}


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


class Totals:
    def __init__(self):
        self.received = self.sent = self.used = self.attempts = self.ok = 0
        self.base_used = self.boost_used = self.unobserved_reserved_bytes = 0
        self.rx_peak = self.tx_peak = None
        self.latest_rate = None
        self.valid_windows = 0
        self.rates = {"idle": [], "busy": []}
        self.responses = []

    def add(self, kind, data):
        if kind == "passive":
            self.latest_rate = None
            if data["status"] == "ok":
                self.valid_windows += 1
                self.received += data["rx_bytes"]
                self.sent += data["tx_bytes"]
                self.rx_peak = max(self.rx_peak or 0, data["rx_mbps"])
                self.tx_peak = max(self.tx_peak or 0, data["tx_mbps"])
                self.latest_rate = max(data["rx_mbps"], data["tx_mbps"])
            return
        measured = data.get("actual_bytes") or 0
        self.used += measured
        if data.get("cadence") == "boost":
            self.boost_used += measured
        else:
            self.base_used += measured
        self.unobserved_reserved_bytes += data.get("unobserved_reserved_bytes") or 0
        if data["status"] not in {"paused", "not_measured", "cancelled"}:
            self.attempts += 1
        if data["status"] == "ok":
            self.ok += 1
            if (value := data.get("ttfb_ms")) is not None:
                self.responses.append(value)
                recent = self.latest_rate
                if recent is not None and (recent <= 0.1 or recent >= 1.0):
                    self.rates["idle" if recent <= 0.1 else "busy"].append(value)

    def view(self, elapsed):
        samples = self.responses
        failed = self.attempts - self.ok
        comparison = "空闲与较忙窗口都需要至少 3 个成功请求才能比较。"
        if all(len(values) >= 3 for values in self.rates.values()):
            comparison = (f"按同时间最近的物理网卡窗口，较空闲时首字节中位 {median(self.rates['idle']):.0f} ms，"
                          f"较忙时 {median(self.rates['busy']):.0f} ms。该对照仅描述同时观察到的相关性。")
        return {"rx_bytes": self.received if self.valid_windows else None,
                "tx_bytes": self.sent if self.valid_windows else None,
                "valid_windows": self.valid_windows, "used": self.used, "base_used": self.base_used,
                "boost_used": self.boost_used, "unobserved_reserved_bytes": self.unobserved_reserved_bytes,
                "active_attempts": self.attempts, "active_ok": self.ok, "active_failed": failed,
                "active_failure_pct": failed * 100 / self.attempts if self.attempts else None,
                "elapsed_seconds": elapsed,
                "ttfb_median_ms": median(samples) if samples else None,
                "ttfb_p95_ms": sorted(samples)[ceil(0.95 * len(samples)) - 1] if len(samples) >= 20 else None,
                "rx_peak_mbps": self.rx_peak, "tx_peak_mbps": self.tx_peak, "comparison": comparison}


class Monitor:
    def __init__(self, store):
        self.store = store
        self.gate = Lock()
        self.finished = Event()
        self.thread = None
        self.active = None
        self.identifier = None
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

    def start(self, profile, environment, raw):
        options = config(raw)
        current = {"profile_id": profile["id"], "parameter_id": parameter_id(profile["settings"]),
                   "revision": profile["revision"], "settings": {key: profile["settings"].get(key)
                              for key in ("name", "protocol", "port", "device_name")},
                   "environment": dict(environment), "mode": ingress_mode(options["ingress"]), **options}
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

    def status(self, identifier=None, minutes=60, *, event_id=None):
        if not 1 <= minutes <= 1440:
            raise ValueError("监测查看时段应为 1–1440 分钟。")
        if event_id is not None and not (isinstance(event_id, str) and re.fullmatch(r"[0-9a-f]{32}", event_id)):
            raise ValueError("监测事件标识无效。")
        with closing(self.store.connect()) as connection:
            rows = connection.execute("SELECT * FROM monitor_sessions ORDER BY started_utc DESC LIMIT 30").fetchall()
            sessions = [session_row(row) for row in rows]
            current = next((row for row in sessions if row["status"] == "running"), None)
            selected = (self.session(identifier) if identifier else current or (sessions[0] if sessions else None))
            if identifier and not selected:
                raise LookupError("监测会话不存在。")
            points = []
            events = []
            event_index = []
            window = None
            if selected:
                end = datetime.fromisoformat(selected["ended_utc"]) if selected["ended_utc"] else datetime.now(timezone.utc)
                started = datetime.fromisoformat(selected["started_utc"])
                span_query = "SELECT utc FROM monitor_samples WHERE session_id=? ORDER BY utc "
                earliest = connection.execute(span_query + "ASC LIMIT 1", (selected["id"],)).fetchone()
                if earliest:
                    started = min(started, datetime.fromisoformat(earliest["utc"]))
                cutoff = max(started, end - timedelta(minutes=minutes))
                incidents = ("SELECT utc,status,data FROM monitor_samples WHERE session_id=? AND kind='event' "
                             "AND status IN (?,?)")
                incident_args = (selected["id"], *INCIDENT_KINDS)
                event_index = [event_row(event) for event in reversed(connection.execute(
                    incidents + " ORDER BY utc DESC,id DESC LIMIT 120", incident_args).fetchall())]
                if event_id:
                    target = connection.execute(incidents + " AND json_extract(data,'$.event_id')=? LIMIT 1",
                                                (*incident_args, event_id)).fetchone()
                    if target is None:
                        raise LookupError("此监测会话没有对应事件。")
                    center = datetime.fromisoformat(target["utc"])
                    latest = connection.execute(span_query + "DESC LIMIT 1", (selected["id"],)).fetchone()
                    cutoff = max(started, center - timedelta(seconds=EVENT_WINDOW))
                    end = min(max(end, datetime.fromisoformat(latest["utc"])), center + timedelta(seconds=EVENT_WINDOW))
                window = {"start_utc": cutoff.isoformat(timespec="milliseconds"),
                          "end_utc": end.isoformat(timespec="milliseconds"), "event_id": event_id}
                query = "SELECT utc,kind,status,data FROM monitor_samples WHERE session_id=? AND utc>=? AND utc<=?"
                args = selected["id"], window["start_utc"], window["end_utc"]
                events = [event_row(row) for row in reversed(connection.execute(query + " AND kind='event'"
                          " ORDER BY utc DESC,id DESC LIMIT 80", args).fetchall())]
                lanes = []
                for kind, limit in (("passive", MAX_POINTS), ("active", MAX_POINTS // 3)):
                    rows = connection.execute(query + " AND kind=? ORDER BY utc DESC,id DESC LIMIT ?", (*args, kind, limit))
                    for index, row in enumerate(rows):
                        data = json.loads(row["data"])
                        if index > 2:
                            data.pop("interfaces", None)
                        lanes.append({"utc": row["utc"], "kind": row["kind"], "status": row["status"], **data})
                points = sorted(lanes, key=lambda slot: slot["utc"])
            elif event_id:
                raise LookupError("此监测会话没有对应事件。")
        return {"current": current, "sessions": sessions, "selected": selected, "points": points,
                "events": events, "event_index": event_index, "window": window,
                "summary": selected["summary"] if selected else {}, "defaults": DEFAULTS}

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
            if expected_count is not None:
                count = connection.execute("SELECT count(*)" + CLEANABLE, (stamp, stamp)).fetchone()[0]
                if count != expected_count:
                    raise ValueError("待清理的样本已变化，请重新预览。")
            return connection.execute("DELETE" + CLEANABLE, (stamp, stamp)).rowcount

    def changed(self, frozen):
        current = self.store.latest_profile()
        environment = self.store.environment()
        return (not current or current["id"] != frozen["profile_id"]
                or parameter_id(current["settings"]) != frozen["parameter_id"]
                or any(environment.get(key) != frozen["environment"].get(key) for key in ("tun", "network_id")))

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
        totals = Totals()
        failures = Failures(data["max_failures"])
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
            batch.append((utc_now(), kind, sample["status"], sample))
            totals.add(kind, sample)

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
                if active is None and base_remaining < TARGET.limit and not budget_seen:
                    detail = ("日常主动探针预算已到限，网卡观测继续。异常采样须使用预留。" if data["reserve"]
                              else "主动探针预算已到限，网卡观测继续。")
                    event("budget", detail, reason="base_budget")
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
    selected, summary = data["selected"], data["summary"]
    heading = selected["settings"].get("name") or "未知线路"
    fields = (
        ("开始时间", selected["started_utc"]),
        ("结束时间", selected.get("ended_utc") or "仍在监测"),
        ("结束状态", {"running": "进行中", "stopped": "已停止", "complete": "完成",
                       "context_changed": "环境变化后停止", "interrupted": "已中断"}.get(selected["status"], "未知")),
        ("实际探针方式", ingress_label(selected["ingress"])),
        ("应用探针载荷", display_bytes(summary.get("used"))),
        ("日常载荷／异常额外载荷", f"{display_bytes(summary.get('base_used'))} / {display_bytes(summary.get('boost_used'))}"),
        ("已确认预算／异常预留", f"{display_bytes(selected.get('budget'))} / {display_bytes(selected.get('reserve'))}"),
        ("未取得结果的预留上限", display_bytes(summary.get("unobserved_reserved_bytes"))),
        ("轻量 HTTPS 成功／尝试", f"{summary.get('active_ok', '未记录')} / {summary.get('active_attempts', '未记录')}"),
        ("轻量 HTTPS 失败率", display_number(summary.get("active_failure_pct"), "%", 1)),
        ("有效网卡窗口", str(summary.get("valid_windows", "未记录"))),
        ("接收字节", display_bytes(summary.get("rx_bytes"))),
        ("发送字节", display_bytes(summary.get("tx_bytes"))),
        ("首字节响应中位", display_number(summary.get("ttfb_median_ms"), "ms", 0)),
        ("首字节响应 P95", display_number(summary.get("ttfb_p95_ms"), "ms", 0, missing="样本不足")),
    )
    choices = "".join(f"<dt>{escape(label)}</dt><dd>{escape(value)}</dd>" for label, value in fields)
    rows = "".join("<tr>" + "".join(f"<td>{escape(str(value))}</td>" for value in (
        slot["utc"], {"active": "轻量 HTTPS", "passive": "网卡"}.get(slot["kind"], "未知"),
        status_text(slot["status"]), display_number(slot.get("rx_mbps"), "Mbps"),
        display_number(slot.get("tx_mbps"), "Mbps"), display_number(slot.get("ttfb_ms"), "ms"),
        display_number(slot.get("total_ms"), "ms"), display_number(slot.get("rtt_ms"), "ms"),
        display_bytes(slot.get("actual_bytes")), slot.get("failure_stage_label") or "未记录",
        ingress_label(slot.get("entry_method", selected["ingress"])) if slot["kind"] == "active" else "不适用",
        {"base": "日常", "boost": "加密"}.get(slot.get("cadence"), "未记录"),
        status_text(slot.get("gateway_status", "not_measured")),
        gateway_reason_text((slot.get("gateway_selection") or {}).get("reason"))
        if slot.get("gateway_selection") else "未记录")) + "</tr>" for slot in data["points"])
    events = "".join(f"<li>{escape(item['utc'])} {escape(item['detail'])}</li>" for item in data["events"])
    return ("<!doctype html><html lang='zh-CN'><meta charset='utf-8'><title>NetLab 监测报告</title>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'><style>"
            "body{max-width:74rem;margin:24px auto;padding:16px;font:16px/1.5 system-ui,sans-serif;color:#17303b}"
            "h1{font-size:28px}h2{font-size:20px;margin:24px 0 8px}td,th{padding:8px;font-size:15px;"
            "border-bottom:1px solid #d3e1e2;text-align:left;min-width:5em}th{background:#eaf1f1}"
            "dl{display:grid;grid-template-columns:minmax(9em,12em) minmax(0,1fr);gap:8px 16px}"
            "dd{margin:0}table{border-collapse:collapse}.scroll{overflow-x:auto}"
            "@media(max-width:480px){dl{grid-template-columns:1fr}}</style>"
            f"<h1>NetLab 监测报告</h1><h2>{escape(heading)}</h2><dl>{choices}</dl>"
            f"<p>{escape(summary.get('comparison', '尚无对照样本。'))}</p>"
            "<p>网卡显示本机全部流量。代理轻量 HTTPS 使用 Cloudflare 16 KiB 目标。"
            "未采样的间隔留空。请求失败率只针对探针，线路容量、业务丢包和根因未测。</p>"
            f"<h2>事件</h2><ul>{events}</ul><h2>最近可显示样本</h2><div class='scroll'><table><thead><tr>"
            "<th>UTC</th><th>类型</th><th>结果</th><th>接收</th><th>发送</th><th>首字节</th><th>总耗时</th>"
            f"<th>网关 RTT</th><th>探针实收</th><th>失败阶段</th><th>入口</th><th>探针节奏</th><th>网关结果</th><th>网关依据</th>"
            f"</tr></thead><tbody>{rows}</tbody></table></div></html>")
