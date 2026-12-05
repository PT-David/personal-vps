"""Names for portable reports composed only from bounded labels and record identities."""
from datetime import datetime
from math import isfinite
import re
from unicodedata import normalize


PROTOCOL = {"hysteria2": "HY2", "hy2": "HY2", "vless": "VLESS", "anytls": "AnyTLS", "other": "其他"}
INGRESS_LABEL = {"socks5": "SOCKS5", "http_connect": "HTTP-CONNECT"}
TUN_LABEL = {"on": "TUN开", "off": "TUN关", "unknown": "TUN未知"}


def report_stamp(value):
    return datetime.fromisoformat(value).astimezone()


def short_line_name(value):
    label = normalize("NFKC", value).strip() if isinstance(value, str) else ""
    if any(char in label for char in r":/\?@=%") or re.search(r"\d{1,3}(?:\.\d{1,3}){3}", label):
        return "线路"
    label = re.sub(r"[^\w-]+", "-", label).strip("-_")[:16]
    return label or "线路"


def report_conditions(settings, environment, ingress):
    return "_".join((short_line_name(settings.get("name")), PROTOCOL.get(settings.get("protocol"), "协议未知"),
                     INGRESS_LABEL.get(ingress, "入口未知"), TUN_LABEL.get(environment.get("tun"), "TUN未知")))


def monitor_duration(session, started, finished):
    seconds = session.get("summary", {}).get("elapsed_seconds")
    if not isinstance(seconds, (int, float)) or not isfinite(seconds) or seconds < 0:
        seconds = (finished - started).total_seconds()
    minutes, seconds = divmod(max(0, min(86_400, round(seconds))), 60)
    return f"{minutes}m{seconds:02d}s"


def monitor_report_name(session, identifier, length):
    start = report_stamp(session["started_utc"])
    finished = report_stamp(session["ended_utc"])
    conditions = report_conditions(session.get("settings", {}), session.get("environment", {}), session.get("ingress"))
    duration = monitor_duration(session, start, finished)
    return f"reports/monitor/{start.date()}/{start:%Y%m%d_%H%M%S}_{conditions}_{duration}_monitor_{identifier[:length]}.html"


def monitor_window_name(selected, window):
    start = report_stamp(window["start_utc"])
    end = report_stamp(window["end_utc"])
    return f"{start:%Y%m%d_%H%M%S}_{end:%Y%m%d_%H%M%S}_window_{selected['id'][:12]}.html"


def quick_report_name(started, settings, environment, ingress, identifier):
    start = report_stamp(started)
    conditions = report_conditions(settings, environment, ingress)
    return f"reports/quick/{start.date()}/{start:%Y%m%d_%H%M%S}_{conditions}_quick_{identifier}.html"


def owns_quick_report(name, identifier):
    folder = r"reports/quick/\d{4}-\d{2}-\d{2}/"
    marker = rf"\d{{8}}_\d{{6}}_[\w-]{{1,16}}_[\w-]{{2,8}}_[\w-]{{2,12}}_TUN[\w]{{1,2}}_quick_{identifier}"
    legacy = rf"\d{{6}}-line[0-9a-f]{{8}}-{identifier}"
    return bool(re.fullmatch(rf"{folder}(?:{marker}|{legacy})\.html", name))
