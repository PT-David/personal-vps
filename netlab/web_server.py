"""Local dashboard transport. All network tests remain in the existing probe engine."""
from contextlib import closing
from functools import wraps
from hmac import compare_digest, digest
import json
import os
from pathlib import Path
import re
from secrets import token_hex, token_urlsafe
import sqlite3
import subprocess
import sys
from tempfile import NamedTemporaryFile
from threading import Event, Lock, Thread
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener
import webbrowser

from flask import Flask, abort, jsonify, make_response, render_template, request, send_file
from waitress import create_server
from waitress.wasyncore import close_all
from werkzeug.exceptions import HTTPException

from app_service import Services, make_environment, require_flag
from backup import create_backup, report_path
from data_usage import data_usage
from local_lock import Busy, FileLease
from monitor_archive import ensure_monitor_report, monitor_report_state
from monitor_report import chart_digest, chart_source, monitor_report_policy, render_report
from diagnostics import THRESHOLDS
from preferences import read_preferences, save_preferences
from report_names import monitor_window_name
from service_activity import SHUTDOWN_SECONDS
from version import VERSION


COOKIE = "netlab_session"
SCRIPT = Path(__file__).with_name("netlab.py")
WEB = Path(__file__).with_name("web")
ALLOWED_ASSETS = {"app.css", "app.js", "monitor_charts.js"}
STARTUP_SECONDS = 6


def make_app(services, server_state, shutdown, *, wake_idle=lambda: None):
    app = Flask(__name__, static_folder=None, template_folder=WEB)
    app.config.update(MAX_CONTENT_LENGTH=24_576)
    key = server_state["key"]
    session = token_urlsafe(32)
    csrf = token_urlsafe(32)
    signature = token_hex(32).encode()
    previews = {}
    cleanup_reviews = {}
    exports = {}
    guard = Lock()
    traffic = {"read": (20.0, time.monotonic()), "write": (14.0, time.monotonic())}
    runtime_settings = Lock()
    services.activity.configure_idle(read_preferences(services.store)["runtime"]["idle_minutes"])

    def before_limit(mode, capacity, refill):
        now = time.monotonic()
        with guard:
            balance, earlier = traffic[mode]
            balance = min(capacity, balance + (now - earlier) * refill)
            traffic[mode] = max(0, balance - 1), now
        if balance < 1:
            abort(429, "操作太频繁，请稍后重试。")

    def safe_same(candidate, expected):
        return isinstance(candidate, str) and candidate.isascii() and compare_digest(candidate, expected)

    def token_for(kind, identifier):
        expires = str(int(time.time()) + 300)
        signed = digest(signature, f"{kind}:{identifier}:{expires}".encode(), "sha256").hex()
        return f"{expires}.{signed}"

    def enforce_view(kind, identifier):
        received = request.args.get("view", "")
        expires, _, signed = received.partition(".")
        if (not safe_same(request.cookies.get(COOKIE), session) or not expires.isascii()
                or not expires.isdecimal() or len(expires) > 12 or int(expires) < time.time()
                or not safe_same(signed, digest(signature, f"{kind}:{identifier}:{expires}".encode(), "sha256").hex())):
            abort(403, "打开凭据过期，请从 NetLab 重新打开。")

    @app.before_request
    def local_only():
        expected = f"127.0.0.1:{server_state['port']}"
        if request.remote_addr != "127.0.0.1" or request.host != expected:
            abort(403, "管理服务仅接受当前本机地址。")
        if request.method == "POST":
            if request.headers.get("Origin") != f"http://{expected}":
                abort(403, "来源校验失败。请从 NetLab 管理页面操作。")
            if request.mimetype != "application/json":
                abort(415, "此操作需要 JSON 请求。")
            before_limit("write", 14, 4)
        elif request.path.startswith("/api/"):
            before_limit("read", 20, 12)

    @app.after_request
    def response_headers(response):
        content_policy = response.headers.get("Content-Security-Policy")
        response.headers.update({
            "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
                                       "img-src 'self'; connect-src 'self'; form-action 'none'; "
                                       "base-uri 'none'; frame-ancestors 'none'",
        })
        if content_policy:
            response.headers["Content-Security-Policy"] = content_policy
        elif request.path.endswith("/report"):
            response.headers["Content-Security-Policy"] = (
                "sandbox; default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
            )
        return response

    def authenticated(handler):
        @wraps(handler)
        def check(*args, **kwargs):
            if not (safe_same(request.cookies.get(COOKIE), session) and
                    safe_same(request.headers.get("X-NetLab-CSRF"), csrf)):
                abort(401, "管理会话未建立。请从 Start.cmd 重新打开。")
            if request.endpoint in {"close", "shutdown_status"}:
                return handler(*args, **kwargs)
            interactive = request.endpoint not in {"job", "monitoring", "activity"}
            with services.activity.request(interactive=interactive, write=interactive and request.method == "POST"):
                return handler(*args, **kwargs)
        return check

    def payload():
        data = request.get_json()
        if not isinstance(data, dict):
            raise ValueError("JSON 请求格式无效。")
        return data

    def profile_id(item):
        identifier = item.get("profile_id")
        if not isinstance(identifier, str) or not identifier or len(identifier) > 128:
            raise ValueError("请选择指定档案。")
        return identifier

    @app.errorhandler(HTTPException)
    def http_error(error):
        return {"error": error.description}, error.code

    @app.errorhandler(Busy)
    def busy_error(error):
        return {"error": str(error)}, 409

    @app.errorhandler(LookupError)
    def missing_error(error):
        return {"error": str(error)}, 404

    @app.errorhandler(ValueError)
    @app.errorhandler(TypeError)
    def input_error(error):
        message = str(error) if isinstance(error, ValueError) else "输入类型无效。"
        return {"error": message}, 400

    @app.errorhandler(OSError)
    @app.errorhandler(sqlite3.Error)
    def local_error(error):
        return {"error": f"本地读写未完成（{type(error).__name__}）。请检查文件是否占用或目录是否可写。"}, 409

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/assets/<filename>")
    def asset(filename):
        if filename not in ALLOWED_ASSETS:
            abort(404)
        return send_file(WEB / filename)

    @app.get("/health")
    def health():
        if not safe_same(request.headers.get("X-NetLab-Ready"), key):
            abort(404)
        runtime = services.runtime_state()
        return {"ready": runtime["status"] != "stopping", "version": services.version,
                "status": runtime["status"], "shutdown": runtime["shutdown"]}

    @app.route("/api/session", methods=["GET", "POST"])
    def sign_in():
        if request.method == "GET":
            return authenticated(lambda: {"csrf": csrf})()
        if not safe_same(payload().get("key"), key):
            abort(403, "本次启动链接无效。请从 Start.cmd 重新打开。")
        with services.activity.request(interactive=True):
            response = make_response(jsonify(csrf=csrf))
        response.set_cookie(COOKIE, session, httponly=True, samesite="Strict", path="/")
        return response

    @app.get("/api/state")
    @authenticated
    def state():
        return services.state()

    @app.get("/api/history")
    @authenticated
    def history():
        if request.args.get("kind") == "monitor":
            result = services.monitor.history(profile=request.args.get("profile") or None,
                                              from_date=request.args.get("from") or None,
                                              to_date=request.args.get("to") or None,
                                              offset=int(request.args.get("offset") or 0))
            for session in result["sessions"]:
                session.update(monitor_links(session))
            return result
        return services.history(request.args)

    @app.get("/api/runs/<identifier>")
    @authenticated
    def run(identifier):
        data = services.run_details(identifier)
        data["report_url"] = (
            f"/api/runs/{identifier}/report?view={token_for('report', identifier)}"
            if data["run"]["report_available"] else None
        )
        return data

    @app.get("/api/runs/<identifier>/report")
    def report(identifier):
        enforce_view("report", identifier)
        item = services.store.details(identifier)
        filename = services.store.report_file(item["report"]) if item else None
        if filename is None:
            abort(404, "离线报告缺失，运行和样本仍可在历史中查看。")
        return send_file(filename, mimetype="text/html")

    @app.post("/api/runs/<identifier>/export")
    @authenticated
    def export(identifier):
        archive = services.export(identifier)
        item = token_urlsafe(18)
        with guard:
            if len(exports) >= 32:
                exports.pop(next(iter(exports)))
            exports[item] = archive
        return {"name": archive.name, "download_url": f"/api/exports/{item}?view={token_for('export', item)}"}

    @app.get("/api/exports/<identifier>")
    def download(identifier):
        enforce_view("export", identifier)
        with guard:
            archive = exports.get(identifier)
        if archive is None:
            abort(404)
        root = services.store.root / "exports"
        if not root.resolve().is_relative_to(services.store.root) or archive.resolve() != archive or not archive.is_file():
            abort(404)
        return send_file(archive, as_attachment=True)

    @app.get("/api/job")
    @authenticated
    def job():
        return {"job": services.jobs.view(), "runtime": services.runtime_state()}

    @app.post("/api/activity")
    @authenticated
    def activity():
        item = payload()
        visible, tab = item.get("visible"), item.get("tab_id")
        if type(visible) is not bool or not isinstance(tab, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", tab):
            raise ValueError("窗口状态无效。")
        services.activity.observe_tab(tab, visible)
        return {"runtime": services.runtime_state()}

    def update_preferences(item, *, reset=False):
        group = item.get("group")
        updates = {} if reset else item.get("values")
        field = item.get("field") if reset else None
        if group != "runtime":
            return save_preferences(services.store, group, updates, reset=reset, field=field)
        with runtime_settings:
            saved = save_preferences(services.store, group, updates, reset=reset, field=field)
            services.activity.configure_idle(saved["runtime"]["idle_minutes"])
            wake_idle()
            return saved

    @app.post("/api/preferences")
    @authenticated
    def preferences():
        return {"preferences": update_preferences(payload())}

    @app.post("/api/preferences/reset")
    @authenticated
    def reset_preferences():
        return {"preferences": update_preferences(payload(), reset=True)}

    @app.post("/api/data/open")
    @authenticated
    def open_data():
        services.open_data_folder(payload().get("area"))
        return {"opened": True}

    @app.get("/api/data/usage")
    @authenticated
    def usage():
        return data_usage(services.store)

    @app.post("/api/conditions")
    @authenticated
    def save_conditions():
        return services.save_conditions(payload())

    @app.post("/api/jobs/quick")
    @authenticated
    def quick():
        return {"job": services.start_quick(payload())}, 202

    @app.post("/api/jobs/cancel")
    @authenticated
    def cancel():
        return {"cancelled": services.jobs.stop(payload().get("id"))}

    @app.post("/api/jobs/self-check")
    @authenticated
    def self_check():
        return {"job": services.start_check()}, 202

    @app.post("/api/environment")
    @authenticated
    def environment():
        return {"environment": make_environment(services.store, payload().get("environment"))}

    @app.post("/api/profiles/save")
    @authenticated
    def save():
        return {"profile": services.save_profile(payload())}

    @app.post("/api/profiles/select")
    @authenticated
    def select():
        data = payload()
        require_flag(data, "confirmed", "请在代理客户端切换到对应线路后确认。")
        selected = services.profile(profile_id(data), require_active=True)
        services.store.select_profile(selected)
        return {"selected_profile_id": selected["id"]}

    @app.post("/api/profiles/archive")
    @authenticated
    def archive():
        data = payload()
        if type(data.get("active")) is not bool:
            raise ValueError("请选择归档或恢复。")
        item = services.profile(profile_id(data))
        services.store.set_active(item["id"], data["active"])
        return {"active": data["active"]}

    @app.post("/api/profiles/favorite")
    @authenticated
    def favorite():
        return {"favorite": services.store.toggle_favorite(services.profile(profile_id(payload())))}

    @app.post("/api/profiles/delete-preview")
    @authenticated
    def preview():
        identifier = services.profile(profile_id(payload()))["id"]
        plan, summary = services.preview_delete(identifier)
        token = token_urlsafe(24)
        with guard:
            if len(previews) >= 8:
                previews.pop(next(iter(previews)))
            previews[token] = identifier, plan, time.monotonic()
        return {**summary, "confirmation": token}

    @app.post("/api/profiles/delete")
    @authenticated
    def delete():
        data = payload()
        with guard:
            preview = previews.pop(data.get("confirmation"), None)
        if not preview or preview[0] != data.get("profile_id") or time.monotonic() - preview[2] > 300:
            raise ValueError("请重新预览并确认删除范围。")
        return services.delete(preview[0], preview[1], permanent=data.get("permanent") is True,
                               backup_first=data.get("backup") is True)

    @app.get("/api/backups")
    @authenticated
    def backups():
        return {"backups": [{"name": p.name, "size": p.stat().st_size} for p in services.backup_files()[:50]]}

    @app.post("/api/backups/create")
    @authenticated
    def backup():
        return {"name": create_backup(services.store.root, services.store.db).name}

    @app.post("/api/backups/restore")
    @authenticated
    def restore():
        return {"folder": services.restore(payload()).name}

    @app.post("/api/settings/thresholds")
    @authenticated
    def thresholds():
        item = payload()
        values = THRESHOLDS if item.get("reset") is True else (float(item.get("severe")), float(item.get("degraded")))
        services.store.set_reference_thresholds(*values)
        return {"saved": True}

    @app.post("/api/settings/compact")
    @authenticated
    def compact():
        require_flag(payload(), "confirmed", "请确认整理 SQLite。")
        return services.compact()

    @app.post("/api/runs/<identifier>/excluded")
    @authenticated
    def excluded(identifier):
        data = payload()
        if type(data.get("excluded")) is not bool:
            raise ValueError("请选择历史纳入状态。")
        services.store.set_run_excluded(identifier, data["excluded"])
        return {"excluded": data["excluded"]}

    def monitor_options():
        return {"minutes": int(request.args.get("minutes", 60)), "event_id": request.args.get("event_id"),
                "anchor": request.args.get("anchor"), "full": request.args.get("full") == "1",
                "start_utc": request.args.get("start_utc"), "end_utc": request.args.get("end_utc")}

    def monitor_links(session, *, selected_range=None):
        identifier = session["id"]
        report = session.get("report")
        if report is None:
            with closing(services.store.connect()) as connection:
                report = monitor_report_state(connection, identifier, services.store.root)
        path = f"/api/monitor/{identifier}/report"
        query = {"view": token_for("monitor", identifier)}
        complete_url = f"{path}?{urlencode(query)}" if report["status"] == "ready" else None
        window_url = None
        download_url = None
        if selected_range:
            options = {key: value for key, value in selected_range.items() if value is not None and value is not False}
            if options.get("full") is True:
                options["full"] = "1"
            window_url = f"{path}?{urlencode({**query, **options, 'scope': 'window'})}"
            download_url = f"{window_url}&download=1"
        return {"report_state": report["status"], "report_path": report.get("path"),
                "report_url": complete_url, "window_report_url": window_url, "window_download_url": download_url}

    @app.get("/api/monitor")
    @authenticated
    def monitoring():
        options = monitor_options()
        data = services.monitor.status(request.args.get("session"), **options)
        if (selected := data["selected"]) is not None:
            # Freeze a selected live time window before exporting it to avoid a drifting right edge.
            if (window := data.get("window")) and not options["full"]:
                options = {**options, "start_utc": window["start_utc"], "end_utc": window["end_utc"],
                           "event_id": None, "full": False}
            selected.update(monitor_links(selected, selected_range=options))
        return data

    @app.get("/api/monitor/samples")
    @authenticated
    def monitor_samples():
        return services.monitor.samples(request.args.get("session"), **monitor_options(),
                                        kind=request.args.get("kind"), offset=int(request.args.get("offset") or 0))

    @app.post("/api/monitor/start")
    @authenticated
    def monitor_start():
        return {"session": services.start_monitor(payload())}, 202

    @app.post("/api/monitor/mark")
    @authenticated
    def monitor_mark():
        boost = payload().get("boost", False)
        if type(boost) is not bool:
            raise ValueError("请选择是否加密采样。")
        return services.monitor.mark(boost=boost)

    @app.post("/api/monitor/stop")
    @authenticated
    def monitor_stop():
        require_flag(payload(), "confirmed", "请确认停止本次监测。")
        return {"stopping": services.monitor.stop()}

    @app.post("/api/monitor/cleanup-preview")
    @authenticated
    def monitor_cleanup_preview():
        days = payload().get("days", read_preferences(services.store)["data"]["retention_days"])
        preview = services.monitor.cleanup_preview(days)
        token = token_urlsafe(24)
        with guard:
            if len(cleanup_reviews) >= 8:
                cleanup_reviews.pop(next(iter(cleanup_reviews)))
            cleanup_reviews[token] = (time.monotonic(), preview)
        return {**preview, "confirmation": token}

    @app.post("/api/monitor/cleanup")
    @authenticated
    def monitor_cleanup():
        item = payload()
        require_flag(item, "confirmed", "请确认清理预览中的原始监测样本。")
        require_flag(item, "backup", "清理前须备份本地数据。")
        token = item.get("confirmation")
        with guard:
            review = cleanup_reviews.pop(token, None) if isinstance(token, str) else None
        if review is None or time.monotonic() - review[0] > 300:
            raise ValueError("清理预览已失效，请重新查看。")
        _, preview = review
        if preview["count"] == 0:
            return {"removed": 0}
        archive = create_backup(services.store.root, services.store.db)
        removed = services.monitor.cleanup(preview["days"], before=preview["before"],
                                           expected_count=preview["count"])
        return {"removed": removed, "backup": archive.name}

    @app.post("/api/monitor/<identifier>/report")
    @authenticated
    def generate_monitor_report(identifier):
        record = ensure_monitor_report(services.monitor, identifier)
        return monitor_links({"id": identifier, "report": record})

    @app.get("/api/monitor/<identifier>/report")
    def monitor_report(identifier):
        enforce_view("monitor", identifier)
        if request.args.get("scope") == "window":
            selected = services.monitor.status(identifier, **monitor_options())
            source = chart_source()
            response = app.response_class(render_report({**selected, "report_kind": "window"}, source=source),
                                          mimetype="text/html")
            if request.args.get("download") == "1":
                name = monitor_window_name(selected["selected"], selected["window"])
                response.headers["Content-Disposition"] = f'attachment; filename="{name}"'
            chart_hash = chart_digest(source)
        else:
            with closing(services.store.connect()) as connection:
                record = monitor_report_state(connection, identifier, services.store.root)
            if record["status"] != "ready":
                abort(404, "完整会话报告尚未生成或已移动，请从监测历史重新生成。")
            response = send_file(report_path(services.store.root, record["path"]), mimetype="text/html")
            chart_hash = record["chart_digest"]
        response.headers["Content-Security-Policy"] = monitor_report_policy(chart_hash, sandbox=True)
        return response

    @app.post("/api/shutdown")
    @authenticated
    def close():
        require_flag(payload(), "confirmed", "请确认停止本地服务。")
        requested = services.activity.stop()
        runtime = services.runtime_state()
        if requested:
            Thread(target=shutdown, daemon=True).start()
        return {"stopping": True, "runtime": runtime}

    @app.get("/api/shutdown")
    @authenticated
    def shutdown_status():
        return {"runtime": services.runtime_state()}

    return app


def state_file(root):
    path = root / "data" / "local-dashboard.json"
    if path.is_symlink() or not path.resolve().is_relative_to(root / "data"):
        raise ValueError("本地服务状态路径无效。")
    return path


def write_state(path, state):
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False, prefix=".netlab-web-") as temp:
        json.dump(state, temp)
        temp_path = Path(temp.name)
    try:
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def descriptor(root):
    try:
        data = json.loads(state_file(root).read_text(encoding="utf-8"))
        if type(data["port"]) is not int or not 1 <= data["port"] <= 65535:
            return None
        return data
    except (AttributeError, KeyError, TypeError, ValueError, OSError):
        return None


def dashboard_state(root):
    data = descriptor(root)
    if not data:
        return None
    try:
        url = f"http://127.0.0.1:{data['port']}/health"
        check = Request(url, headers={"X-NetLab-Ready": data["key"]})
        with build_opener(ProxyHandler({})).open(check, timeout=0.4) as reply:
            health = json.load(reply)
            return {**data, "ready": health.get("ready") is True, "version": health.get("version"),
                    "status": health.get("status"), "shutdown": health.get("shutdown")}
    except (AttributeError, KeyError, TypeError, ValueError, OSError, URLError):
        return None


def launch(root, *, port=0, open_browser=True):
    deadline = time.monotonic() + STARTUP_SECONDS
    child = None
    previous_locked = False
    observed_shutdown = False
    while time.monotonic() < deadline:
        data = dashboard_state(root)
        if data and data["ready"]:
            if data["version"] != VERSION:
                raise OSError(f"同一目录的旧版管理服务仍在运行（本机端口 {data['port']}）。"
                              f"请在这个实例的管理页停止服务，再从此目录双击 Start.cmd：{root}")
            break
        if not observed_shutdown:
            draining = data.get("shutdown") if data else None
            remaining = draining.get("remaining_s") if isinstance(draining, dict) else None
            if data is None and (previous := descriptor(root)):
                until = previous.get("stopping_until")
                if type(until) in {int, float}:
                    remaining = until - time.time()
            if type(remaining) in {int, float} and 0 <= remaining <= SHUTDOWN_SECONDS:
                deadline = max(deadline, time.monotonic() + remaining + STARTUP_SECONDS)
                observed_shutdown = True
        exit_code = child.poll() if child is not None else 0
        if exit_code not in {None, 0}:
            raise OSError("本地管理服务未能启动，请核对端口与数据目录。")
        if exit_code == 0:
            try:
                # A previous instance may still be releasing its listener after exiting the UI.
                with FileLease(root, "dashboard"):
                    pass
            except Busy:
                previous_locked = True
                time.sleep(0.1)
                continue
            previous_locked = False
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
            child = subprocess.Popen([sys.executable, str(SCRIPT), "--data-dir", str(root), "serve-local", "--port", str(port)],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=flags, start_new_session=os.name != "nt")
        time.sleep(0.1)
    else:
        if previous_locked:
            raise OSError(f"上一实例仍占用本地管理锁，无法核实当前持锁进程。数据目录：{root}。"
                          "若此目录的旧管理页仍可响应，请在该页停止服务。等本次写入完成后从此目录重试 Start.cmd。"
                          "若旧页持续无响应，请保存其他工作后正常重启 Windows，再从此目录启动。")
        raise OSError("本地管理服务启动超时。")
    if open_browser:
        link = f"http://127.0.0.1:{data['port']}/#key={data['key']}"
        opened = os.startfile(link) if os.name == "nt" else webbrowser.open(link)
        if opened is False:
            raise OSError("未找到默认浏览器。可使用 Start.cmd --cli。")
    return data["port"]


def serve(store, version, run, *, port=0):
    try:
        lease = FileLease(store.root, "dashboard").acquire()
    except Busy:
        return 0
    filename = None
    services = None
    server = None
    closed = Event()
    idle_changed = Event()
    connections = {}

    def close_connections():
        try:
            server.close()
        finally:
            close_all(connections, ignore_all=True)

    def active_work():
        return services.active_monitor() or services.active_job() is not None

    def stop_work():
        services.jobs.stop()
        services.monitor.stop()

    def shutdown():
        deadline = time.monotonic() + SHUTDOWN_SECONDS

        def remaining():
            return max(0, deadline - time.monotonic())

        services.activity.set_shutdown_stage("saving")
        stop_work()
        # Start can still recognize an orderly drain when all HTTP workers are busy.
        try:
            write_state(filename, {**state, "stopping_until": time.time() + remaining()})
        except OSError:
            pass
        # Already-admitted requests may still be saving or returning a newly started task.
        if not services.activity.wait_requests(remaining()):
            services.activity.set_shutdown_stage("unconfirmed")
            return
        stop_work()
        services.jobs.wait(remaining())
        services.monitor.join(remaining())
        if active_work() or (services.jobs.worker and services.jobs.worker.is_alive()):
            services.activity.set_shutdown_stage("unconfirmed")
            return
        services.activity.set_shutdown_stage("closing")
        if closed.wait(0.55):
            return
        try:
            server.task_dispatcher.shutdown(timeout=2)
        finally:
            server.trigger.pull_trigger(close_connections)

    def wait_until_idle():
        while not closed.is_set():
            try:
                seconds = 60 * services.activity.idle_minutes
                if seconds:
                    services.activity.observe_work(active_work())
                    if services.activity.possibly_idle(seconds):
                        with FileLease(store.root, "quick"), FileLease(store.root, "active-probe"):
                            if services.activity.stop_if_idle(seconds, active_work):
                                shutdown()
                                return
            except Busy:
                services.activity.visible()
            except (OSError, sqlite3.Error):
                # A storage problem must never be interpreted as permission to stop.
                pass
            idle_changed.wait(1 if seconds else 15)
            idle_changed.clear()

    try:
        filename = state_file(store.root)
        services = Services(store, version, run)
        state = {"key": token_urlsafe(32), "port": port, "pid": os.getpid(),
                 "started_utc": services.activity.started_utc}
        services.monitor.recover()
        app = make_app(services, state, shutdown, wake_idle=idle_changed.set)
        server = create_server(app, map=connections, host="127.0.0.1", port=port, threads=4, connection_limit=24,
                               max_request_body_size=24_576, channel_timeout=25, clear_untrusted_proxy_headers=True)
        state["port"] = int(server.effective_port)
        write_state(filename, state)
        Thread(target=wait_until_idle, name="netlab-idle", daemon=True).start()
        server.run()
    finally:
        closed.set()
        idle_changed.set()
        try:
            if services:
                stop_work()
                services.monitor.join(2)
            if server:
                close_connections()
                for _ in range(5):
                    try:
                        filename.unlink(missing_ok=True)
                        break
                    except PermissionError:
                        time.sleep(0.04)
        finally:
            lease.close()
    return 0
