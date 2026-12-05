"""Conservative monitoring statistics and bounded graph representations."""
from collections import Counter, deque
from datetime import datetime
from math import ceil, isfinite
from statistics import median


MISSING = {"paused", "not_measured", "cancelled"}
METRICS = {"passive": ("rx_mbps", "tx_mbps"), "active": ("ttfb_ms", "total_ms", "rtt_ms")}
LOW_RATE = 0.1
HIGH_RATE = 1.0
COHORT_COUNT = 3
P95_COUNT = 20


def number(value):
    return type(value) in (int, float) and isfinite(value) and value >= 0


def stamp(value):
    return value.isoformat(timespec="milliseconds")


def instant(value):
    # Browser Date.toISOString() uses Z, which Python 3.10 does not parse directly.
    return datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)


def latency_fields(values, key, median_key):
    return {f"latest_{key}": values[-1] if values else None,
            f"best_{key}": min(values) if values else None,
            f"slowest_{key}": max(values) if values else None,
            median_key: median(values) if values else None}


def p95(values):
    return sorted(values)[ceil(0.95 * len(values)) - 1] if len(values) >= P95_COUNT else None


class Totals:
    def __init__(self, *, passive_interval=3, active_interval=30):
        self.passive_interval = passive_interval
        self.active_interval = active_interval
        self.received = self.sent = self.used = self.attempts = self.ok = 0
        self.base_used = self.boost_used = self.unobserved_reserved_bytes = 0
        self.base_attempts = self.boost_attempts = 0
        self.rx_peak = self.tx_peak = None
        self.latest_rate = self.rx_latest = self.tx_latest = self.last_passive = None
        self.last_passive_status = self.last_interface = None
        self.last_probe = self.last_success = self.rtt_latest = self.rtt_latest_utc = None
        self.last_status = self.last_active = None
        self.passive_count = self.valid_windows = self.passive_seconds = 0
        self.passive_gaps = self.active_missing = self.active_paused = self.active_cancelled = 0
        self.failure_streak = self.longest_failure = 0
        self.responses = []
        self.normal_responses = []
        self.durations = []
        self.cohorts = {"low": [], "high": []}
        self.ungrouped = 0

    def add(self, kind, data):
        if kind == "passive":
            self.passive_count += 1
            self.latest_rate = None
            self.last_passive_status = data["status"]
            if data["status"] != "ok" or not all(number(data.get(key)) for key in
                                                 ("rx_bytes", "tx_bytes", "rx_mbps", "tx_mbps")):
                if self.last_passive_status == "ok":
                    self.last_passive_status = "not_measured"
                self.passive_gaps += 1
                return
            self.valid_windows += 1
            self.received += data["rx_bytes"]
            self.sent += data["tx_bytes"]
            self.rx_latest = data["rx_mbps"]
            self.tx_latest = data["tx_mbps"]
            self.rx_peak = max(self.rx_peak or 0, self.rx_latest)
            self.tx_peak = max(self.tx_peak or 0, self.tx_latest)
            self.last_passive = data.get("utc")
            self.last_interface = data.get("interface_name")
            self.latest_rate = max(self.rx_latest, self.tx_latest)
            self.passive_seconds += data.get("window_s") or 0
            return

        measured = data.get("actual_bytes") or 0
        self.used += measured
        if data.get("cadence") == "boost":
            self.boost_used += measured
        else:
            self.base_used += measured
        self.unobserved_reserved_bytes += data.get("unobserved_reserved_bytes") or 0
        status = self.last_status = data["status"]
        self.last_active = data.get("utc")
        if status in MISSING:
            self.active_missing += status == "not_measured"
            self.active_paused += status == "paused"
            self.active_cancelled += status == "cancelled"
            self.failure_streak = 0
            return
        probe = data.get("attempt_utc") or data.get("utc")
        if probe and self.last_probe and (instant(probe) - instant(self.last_probe)).total_seconds() > 1.8 * self.active_interval:
            self.failure_streak = 0
        self.last_probe = probe or self.last_probe
        self.attempts += 1
        if data.get("cadence") == "boost":
            self.boost_attempts += 1
        else:
            self.base_attempts += 1
        if number(data.get("rtt_ms")):
            self.rtt_latest = data["rtt_ms"]
            self.rtt_latest_utc = data.get("utc") or probe
        if status != "ok":
            self.failure_streak += 1
            self.longest_failure = max(self.longest_failure, self.failure_streak)
            return
        self.failure_streak = 0
        self.ok += 1
        self.last_success = data.get("utc") or probe
        first_byte = data.get("ttfb_ms")
        if number(data.get("total_ms")):
            self.durations.append(data["total_ms"])
        if number(first_byte):
            self.responses.append(first_byte)
            if data.get("cadence", "base") == "base":
                self.normal_responses.append(first_byte)
        rate = self.latest_rate
        if self.last_passive and data.get("utc"):
            elapsed = (instant(data["utc"]) - instant(self.last_passive)).total_seconds()
            if not 0 <= elapsed <= max(10, 3 * self.passive_interval):
                rate = None
        if number(first_byte) and rate is not None and rate <= LOW_RATE:
            self.cohorts["low"].append(first_byte)
        elif number(first_byte) and rate is not None and rate >= HIGH_RATE:
            self.cohorts["high"].append(first_byte)
        else:
            self.ungrouped += 1

    def view(self, elapsed):
        failed = self.attempts - self.ok
        measured_seconds = min(max(0, elapsed), self.passive_seconds)
        groups = {label: {"count": len(values), "ttfb_median_ms": median(values) if values else None,
                          "needed": max(0, COHORT_COUNT - len(values))} for label, values in self.cohorts.items()}
        low, high = groups["low"], groups["high"]
        delta = None
        if low["needed"] or high["needed"]:
            comparison = f"低流量组还需 {low['needed']} 次，较高流量组还需 {high['needed']} 次有效请求。"
        else:
            delta = high["ttfb_median_ms"] - low["ttfb_median_ms"]
            comparison = (f"低流量时首字节中位 {low['ttfb_median_ms']:.0f} ms，"
                          f"较高流量时 {high['ttfb_median_ms']:.0f} ms。仅描述同时观察到的关联。")
        return {"rx_bytes": self.received if self.valid_windows else None,
                "tx_bytes": self.sent if self.valid_windows else None, "passive_count": self.passive_count,
                "valid_windows": self.valid_windows, "passive_gaps": self.passive_gaps,
                "passive_measured_seconds": measured_seconds,
                "passive_uncovered_seconds": max(0, elapsed - measured_seconds),
                "passive_coverage_pct": measured_seconds * 100 / elapsed if elapsed > 0 else None,
                "used": self.used, "base_used": self.base_used, "boost_used": self.boost_used,
                "unobserved_reserved_bytes": self.unobserved_reserved_bytes, "active_attempts": self.attempts,
                "base_attempts": self.base_attempts, "boost_attempts": self.boost_attempts,
                "active_ok": self.ok, "active_failed": failed, "active_missing": self.active_missing,
                "active_paused": self.active_paused, "active_cancelled": self.active_cancelled,
                "active_failure_pct": failed * 100 / self.attempts if self.attempts else None,
                "longest_failure_streak": self.longest_failure, "last_probe_utc": self.last_probe,
                "last_success_utc": self.last_success,
                "last_active_status": self.last_status, "last_active_utc": self.last_active, "elapsed_seconds": elapsed,
                **latency_fields(self.responses, "ttfb_ms", "ttfb_median_ms"),
                **latency_fields(self.durations, "total_ms", "total_median_ms"),
                "ttfb_p95_ms": p95(self.responses), "total_p95_ms": p95(self.durations),
                "ttfb_valid_samples": len(self.responses), "total_valid_samples": len(self.durations),
                "ttfb_p95_minimum": P95_COUNT,
                "base_ttfb_valid_samples": len(self.normal_responses),
                "base_ttfb_median_ms": median(self.normal_responses) if self.normal_responses else None,
                "rtt_latest_ms": self.rtt_latest, "rtt_latest_utc": self.rtt_latest_utc,
                "rx_latest_mbps": self.rx_latest, "tx_latest_mbps": self.tx_latest,
                "last_passive_utc": self.last_passive, "last_passive_status": self.last_passive_status,
                "last_interface_name": self.last_interface, "rx_peak_mbps": self.rx_peak, "tx_peak_mbps": self.tx_peak,
                "cohorts": {**groups, "ungrouped": self.ungrouped, "low_max_mbps": LOW_RATE,
                            "high_min_mbps": HIGH_RATE, "minimum_per_group": COHORT_COUNT,
                            "delta_ms": delta, "delta_pct": delta * 100 / low["ttfb_median_ms"]
                            if delta is not None and low["ttfb_median_ms"] else None},
                "comparison": comparison}


class SlowResponses:
    """Compare consecutive successful routine probes with this session's recent ordinary samples."""
    def __init__(self):
        self.reference = deque(maxlen=20)
        self.streak = 0
        self.open = False
        self.next_notice = float("-inf")

    def feed(self, sample, now):
        if sample.get("cadence") != "base":
            return None
        value = sample.get("ttfb_ms")
        if sample["status"] != "ok" or not number(value):
            self.streak = 0
            return None
        typical = median(self.reference) if len(self.reference) >= 5 else None
        threshold = max(typical * 2.5, typical + 150) if typical is not None else None
        if threshold is not None and value >= threshold:
            self.streak += 1
            if self.streak >= 2 and not self.open and now >= self.next_notice:
                self.open = True
                return {"kind": "slow_response", "reference_count": len(self.reference),
                        "reference_median_ms": typical, "threshold_ms": threshold,
                        "consecutive": self.streak, "ttfb_ms": value}
            return None
        self.streak = 0
        self.reference.append(value)
        if self.open:
            self.open = False
            self.next_notice = now + 120
            return {"kind": "slow_recovery", "ttfb_ms": value, "threshold_ms": threshold}
        return None


class Bucket:
    """Keep actual representative rows and extrema for a time bucket."""
    def __init__(self):
        self.counts = Counter()
        self.minimum = {}
        self.maximum = {}
        self.first = self.last = None
        self.discontinuities = {}
        self.gaps = 0

    def add(self, point, *, implicit=False):
        status = point["status"]
        if not implicit:
            self.counts[status] += 1
        else:
            self.gaps += 1
        if status == "ok":
            if self.first is None:
                self.first = point
            self.last = point
        else:
            category = "paused" if status == "paused" else "gap" if status in MISSING else "failure"
            self.discontinuities.setdefault(category, point)
        for key in METRICS[point["kind"]]:
            value = point.get(key)
            if not number(value):
                continue
            if key not in self.minimum or value < self.minimum[key][key]:
                self.minimum[key] = point
            if key not in self.maximum or value > self.maximum[key][key]:
                self.maximum[key] = point

    def points(self, start, end):
        metadata = {"start_utc": stamp(start), "end_utc": stamp(end), "count": sum(self.counts.values()),
                    "status_counts": dict(self.counts), "min": {key: row[key] for key, row in self.minimum.items()},
                    "max": {key: row[key] for key, row in self.maximum.items()},
                    "peak_times": {key: row["utc"] for key, row in self.maximum.items()}, "implicit_gaps": self.gaps}
        candidates = (self.first, self.last, *self.minimum.values(), *self.maximum.values(), *self.discontinuities.values())
        return [{**point, "bucket": metadata} for point in {id(row): row for row in candidates if row is not None}.values()]
