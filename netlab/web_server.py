"""Local dashboard transport. All network tests remain in the existing probe engine."""
from functools import wraps
from hmac import compare_digest, digest
import json
import os
from pathlib import Path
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
from backup import create_backup
from local_lock import Busy, FileLease
from monitor import render_report
from diagnostics import THRESHOLDS
from preferences import read_preferences, save_preferences
from version import VERSION


COOKIE = "netlab_session"
SCRIPT = Path(__file__).with_name("netlab.py")
WEB = Path(__file__).with_name("web")
ALLOWED_ASSETS = {"app.css", "app.js"}


def make_app(services, server_state, shutdown):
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
        response.headers.update({
            "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
                                       "img-src 'self'; connect-src 'self'; form-action 'none'; "
                                       "base-uri 'none'; frame-ancestors 'none'",
        })
        if request.path.endswith("/report"):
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
            interactive = request.endpoint not in {"job", "monitoring", "activity"}
            with services.activity.request(interactive=interactive):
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
        return {"ready": services.runtime_state()["status"] != "stopping", "version": services.version}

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
        visible = payload().get("visible")
        if type(visible) is not bool:
            raise ValueError("窗口状态无效。")
        if visible:
            services.activity.visible()
        return {"runtime": services.runtime_state()}

    @app.post("/api/preferences")
    @authenticated
    def preferences():
        item = payload()
        return {"preferences": save_preferences(services.store, item.get("group"), item.get("values"))}

    @app.post("/api/preferences/reset")
    @authenticated
    def reset_preferences():
        item = payload()
        return {"preferences": save_preferences(services.store, item.get("group"), {}, reset=True,
                                                 field=item.get("field"))}

    @app.post("/api/data/open")
    @authenticated
    def open_data():
        services.open_data_folder(payload().get("area"))
        return {"opened": True}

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
        return {"bytes": services.compact()}

    @app.post("/api/runs/<identifier>/excluded")
    @authenticated
    def excluded(identifier):
        data = payload()
        if type(data.get("excluded")) is not bool:
            raise ValueError("请选择历史纳入状态。")
        services.store.set_run_excluded(identifier, data["excluded"])
        return {"excluded": data["excluded"]}

    @app.get("/api/monitor")
    @authenticated
    def monitoring():
        minutes = int(request.args.get("minutes", 60))
        data = services.monitor.status(request.args.get("session"), minutes, event_id=request.args.get("event_id"))
        if data["selected"] and data["selected"]["status"] != "running":
            identifier = data["selected"]["id"]
            query = {"view": token_for("monitor", identifier), "minutes": minutes}
            if event_id := (data.get("window") or {}).get("event_id"):
                query["event_id"] = event_id
            data["selected"]["report_url"] = f"/api/monitor/{identifier}/report?{urlencode(query)}"
        return data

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

    @app.get("/api/monitor/<identifier>/report")
    def monitor_report(identifier):
        enforce_view("monitor", identifier)
        data = services.monitor.status(identifier, int(request.args.get("minutes", 60)), event_id=request.args.get("event_id"))
        return app.response_class(render_report(data), mimetype="text/html")

    @app.post("/api/shutdown")
    @authenticated
    def close():
        require_flag(payload(), "confirmed", "请确认停止本地服务。")
        if services.activity.stop():
            Thread(target=shutdown, daemon=True).start()
        return {"stopping": True}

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


def dashboard_state(root):
    try:
        data = json.loads(state_file(root).read_text(encoding="utf-8"))
        if type(data["port"]) is not int or not 1 <= data["port"] <= 65535:
            return None
        url = f"http://127.0.0.1:{data['port']}/health"
        check = Request(url, headers={"X-NetLab-Ready": data["key"]})
        with build_opener(ProxyHandler({})).open(check, timeout=0.4) as reply:
            health = json.load(reply)
            return {**data, "ready": health.get("ready") is True, "version": health.get("version")}
    except (AttributeError, KeyError, TypeError, ValueError, OSError, URLError):
        return None


def launch(root, *, port=0, open_browser=True):
    deadline = time.monotonic() + 6
    child = None
    previous_locked = False
    while time.monotonic() < deadline:
        data = dashboard_state(root)
        if data and data["ready"]:
            if data["version"] != VERSION:
                raise OSError("同一目录的旧版管理服务仍在运行。请在原网页停止服务，再从浏览器菜单完全退出原浏览器，"
                              "然后重新双击 Start.cmd。")
            break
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
            raise OSError("上一实例仍占用本地管理锁。若已在旧网页停止服务，请从菜单完全退出原浏览器，再双击 Start.cmd。"
                          "关闭标签页后，浏览器仍可能保留连接。")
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
    filename = state_file(store.root)
    state = {"key": token_urlsafe(32), "port": port}
    services = Services(store, version, run)
    server = None
    closed = Event()
    connections = {}

    def close_connections():
        server.close()
        close_all(connections, ignore_all=True)

    def shutdown():
        services.jobs.stop()
        services.monitor.stop()
        services.jobs.wait(45)
        services.monitor.join(4)
        time.sleep(0.2)
        server.task_dispatcher.shutdown(timeout=2)
        server.trigger.pull_trigger(close_connections)

    def wait_until_idle():
        while not closed.wait(15):
            try:
                seconds = 60 * read_preferences(store)["runtime"]["idle_minutes"]
                if not services.activity.possibly_idle(seconds):
                    continue
                if services.active_monitor() or services.active_job():
                    services.activity.visible()
                    continue
                with FileLease(store.root, "quick"), FileLease(store.root, "active-probe"):
                    expire = services.activity.stop_if_idle(seconds, lambda: services.active_monitor()
                                                            or services.active_job() is not None)
                if expire:
                    shutdown()
                    return
            except Busy:
                services.activity.visible()
            except (OSError, sqlite3.Error):
                # A storage problem must never be interpreted as permission to stop.
                continue

    try:
        services.monitor.recover()
        app = make_app(services, state, shutdown)
        server = create_server(app, map=connections, host="127.0.0.1", port=port, threads=4, connection_limit=24,
                               max_request_body_size=24_576, channel_timeout=25, clear_untrusted_proxy_headers=True)
        state["port"] = int(server.effective_port)
        write_state(filename, state)
        Thread(target=wait_until_idle, name="netlab-idle", daemon=True).start()
        server.run()
    finally:
        closed.set()
        services.monitor.stop()
        services.monitor.join(2)
        if server:
            filename.unlink(missing_ok=True)
            server.close()
        lease.close()
    return 0
