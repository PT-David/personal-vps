"""Write completed monitor reports independently of the sampling transaction."""
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
from tempfile import NamedTemporaryFile
from threading import Lock

from backup import report_path
from monitor_report import chart_digest, chart_source, render_report
from probes import utc_now
from report_names import monitor_report_name


REPORT_KEY = "monitor_report:"
REPORT_LOCK = Lock()
SESSION_ID = re.compile(r"[0-9a-f]{32}")
SHA256_BASE64 = re.compile(r"[A-Za-z0-9+/]{43}=")


def monitor_report_state(connection, identifier, root):
    row = connection.execute("SELECT value FROM app_state WHERE key=?", (REPORT_KEY + identifier,)).fetchone()
    try:
        record = json.loads(row[0]) if row else {}
        if record.get("status") == "failed":
            return {"status": "failed"}
        if record.get("status") == "ready":
            filename = report_path(root, record["path"])
            named = record.get("session_id") == identifier and any(
                filename.name.endswith(f"_monitor_{identifier[:size]}.html") for size in (12, 20, 32))
            if ((filename.name == f"{identifier}.html" or named) and filename.parent.parent.name == "monitor"
                    and filename.resolve() == filename and filename.is_file()
                    and SHA256_BASE64.fullmatch(record["chart_digest"])):
                return record
    except (KeyError, TypeError, ValueError, OSError, AttributeError):
        pass
    return {"status": "missing"}


def store_report_state(store, identifier, record):
    with closing(store.connect()) as connection, connection:
        connection.execute("INSERT INTO app_state(key,value) VALUES (?,?) "
                           "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                           (REPORT_KEY + identifier, json.dumps(record, separators=(",", ":"))))


def ensure_monitor_report(monitor, identifier):
    if not SESSION_ID.fullmatch(identifier):
        raise ValueError("监测会话编号无效。")
    store = monitor.store
    with REPORT_LOCK:
        try:
            with closing(store.connect()) as connection:
                prior = monitor_report_state(connection, identifier, store.root)
            session = monitor.session(identifier)
        except (OSError, sqlite3.Error):
            return report_failed(store, identifier)
        if prior["status"] == "ready":
            return prior
        if not session:
            raise LookupError("找不到监测会话。")
        if session["status"] == "running":
            raise ValueError("会话结束后才能生成完整报告。")
        return write_report(monitor, identifier, session)


def write_report(monitor, identifier, session):
    store = monitor.store
    temporary = None
    try:
        for length in (12, 20, 32):
            relative = monitor_report_name(session, identifier, length)
            output = report_path(store.root, relative)
            if output.resolve() != output:
                raise ValueError("监测报告路径不能经过链接。")
            if not output.exists():
                break
        else:
            raise OSError("监测报告的目标文件已存在。")
        data = monitor.status(identifier, full=True, anchor="end")
        source = chart_source()
        content = render_report({**data, "report_kind": "full"}, source=source)
        output.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=output.parent,
                                prefix=".monitor-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        temporary.replace(output)
        record = {"status": "ready", "path": relative, "session_id": identifier,
                  "generated_utc": utc_now(), "chart_digest": chart_digest(source)}
        store_report_state(store, identifier, record)
        return record
    except (OSError, sqlite3.Error, ValueError):
        return report_failed(store, identifier)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def report_failed(store, identifier):
    record = {"status": "failed"}
    try:
        store_report_state(store, identifier, record)
    except (OSError, sqlite3.Error):
        pass
    return record
