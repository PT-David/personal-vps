"""End-to-end checks of the unpacked dashboard against a disposable Mixed proxy."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, suppress
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import json
import os
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from package_windows import build
from local_lock import Busy, FileLease
from storage import Store
from test_quick import HttpsTests


def browser_binary():
    if sys.platform == "win32":
        for variable in ("ProgramFiles(x86)", "ProgramFiles"):
            if os.environ.get(variable):
                for vendor, name in (("Microsoft/Edge", "msedge"), ("Google/Chrome", "chrome")):
                    exe = Path(os.environ[variable]) / vendor / "Application" / f"{name}.exe"
                    if exe.is_file():
                        return str(exe)
    return shutil.which("chromium") or shutil.which("google-chrome")


def launch_package(root, certificate):
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    env.update(SSL_CERT_FILE=str(certificate))
    if sys.platform == "win32":
        command = [os.environ["ComSpec"], "/d", "/c", "call", str(root / "Start.cmd")]
    else:
        command = [sys.executable, str(root / "app/netlab.py"), "--data-dir", str(root), "start"]
    result = subprocess.run([*command, "--web", "--no-browser"], env=env, capture_output=True, timeout=15)
    if result.returncode:
        raise RuntimeError(result.stdout.decode("utf-8", errors="replace") + result.stderr.decode("utf-8", errors="replace"))


def exited_process(pid):
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x00100000, False, pid)
    if not handle:
        assert ctypes.get_last_error() == 87, "Cannot check the old dashboard process"
        return
    try:
        assert kernel.WaitForSingleObject(handle, 5000) == 0, "Old dashboard process did not exit"
    finally:
        kernel.CloseHandle(handle)


def history_fixture(store, profile):
    now = datetime.now(timezone.utc)
    ids = []
    for hours, rate, ingress in ((10, 5, "socks5"), (9, 6, "http_connect"), (5, 7, "socks5"),
                                 (4, 50_000, "http_connect"), (3, None, "http_connect")):
        environment = store.environment()
        if hours == 10:
            environment.update(network_name="", network_id=None)
        run, _ = store.begin_run(profile["revision"], environment=environment, ingress=ingress)
        stored = store.details(run)
        start = (now - timedelta(hours=hours)).isoformat(timespec="milliseconds")
        with closing(store.connect()) as db, db:
            db.execute("UPDATE runs SET start_utc=? WHERE id=?", (start, run))
        path = store.root / f"reports/quick/fixtures/{run}.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("<h1>合成历史图表报告</h1>", encoding="utf-8")
        store.save_sample(run, {"target": "https_download", "status": "ok" if rate else "timeout",
                               "target_url": "https://speed.cloudflare.com/__down?bytes=4000000",
                               "direction": "download", "expected_bytes": 4_000_000, "actual_bytes": 4_000_000 if rate else 0,
                               "mbps": rate, "ttfb_s": rate / 100 if rate else None, "method": "HTTPS fixture"})
        details = {**stored["details"], "application_bytes": 4_000_000 if rate else 0}
        store.finish_run(run, "complete" if rate else "failed", details, path)
        ids.append(run)
    return ids


def drag_chart(page, locator, start, end):
    locator.scroll_into_view_if_needed()
    rect = locator.bounding_box()
    y = rect["y"] + rect["height"] / 2
    page.mouse.move(rect["x"] + rect["width"] * start, y)
    page.mouse.down()
    page.mouse.move(rect["x"] + rect["width"] * end, y, steps=8)
    page.mouse.up()


def monitor_interactions(page, store, output):
    with closing(store.connect()) as db, db:
        session = db.execute("SELECT id,started_utc,context FROM monitor_sessions WHERE status='running'").fetchone()
        started = datetime.fromisoformat(session["started_utc"])
        assert json.loads(session["context"])["duration"] == 600
        moment = started + timedelta(seconds=1)
        rows = ((moment, "timeout", {"ttfb_ms": 670, "total_ms": 900, "reason": "合成超时"}),
                (moment + timedelta(seconds=.5), "not_measured", {"reason": "合成缺测"}),
                (moment + timedelta(seconds=1), "paused", {"reason": "合成暂停"}))
        db.executemany("INSERT INTO monitor_samples(session_id,utc,kind,status,data) VALUES (?,?,'active',?,?)",
                       [(session["id"], time.isoformat(timespec="milliseconds"), status, json.dumps(data))
                        for time, status, data in rows])
    graph = page.locator('svg.netlab-chart-svg[data-lane="https"]')
    area = graph.locator(".netlab-chart-plot-area")
    axis = graph.locator(".netlab-chart-time-axis")
    tooltip = graph.locator("..").locator(".netlab-chart-tooltip")
    for status in ("failure", "missing", "pause"):
        expect(graph.locator(f'[data-status="{status}"]').first).to_be_attached(timeout=10000)
    assert datetime.fromisoformat(graph.get_attribute("data-range-start").replace("Z", "+00:00")) == started
    expect(page.locator("#monitor-range")).to_have_value("auto")
    page.locator("#monitor-live-status").scroll_into_view_if_needed()
    page.screenshot(path=output / "04-monitor-1280x720.png")

    area.scroll_into_view_if_needed()
    position = area.evaluate("""(node, sample) => {
        const bounds = node.getBoundingClientRect();
        const {rangeStart, rangeEnd} = node.ownerSVGElement.dataset;
        const fraction = (Date.parse(sample) - Date.parse(rangeStart)) / (Date.parse(rangeEnd) - Date.parse(rangeStart));
        return {x: bounds.x + fraction * bounds.width, y: bounds.y + bounds.height / 2};
    }""", moment.isoformat(timespec="milliseconds"))
    page.mouse.move(position["x"], position["y"])
    expect(tooltip).to_contain_text("670 ms")
    page.mouse.click(position["x"], position["y"])
    expect(tooltip).to_contain_text("已固定")
    page.screenshot(path=output / "09-monitor-point.png")

    zoom = page.get_by_role("button", name="放大选段", exact=True)
    clear = page.get_by_role("button", name="取消选段", exact=True)
    drag_chart(page, area, .25, .7)
    expect(clear).to_be_enabled()
    expect(zoom).to_be_enabled()
    page.screenshot(path=output / "10-monitor-draft.png")
    zoom.click()
    expect(page.get_by_role("button", name="恢复实时", exact=True)).to_be_visible()
    original = graph.get_attribute("data-range-start"), graph.get_attribute("data-range-end")
    drag_chart(page, area, .2, .8)
    expect(clear).to_be_enabled()
    graph.press("Escape")
    expect(clear).to_be_disabled()
    assert original == (graph.get_attribute("data-range-start"), graph.get_attribute("data-range-end"))
    drag_chart(page, area, .2, .8)
    clear.click()
    expect(clear).to_be_disabled()
    assert original == (graph.get_attribute("data-range-start"), graph.get_attribute("data-range-end"))

    drag_chart(page, axis, .65, .87)
    assert original[0] != graph.get_attribute("data-range-start")
    spans = page.locator(".netlab-chart-svg").evaluate_all("(nodes) => nodes.map(n => [n.dataset.rangeStart, n.dataset.rangeEnd])")
    assert len(spans) == 3 and spans[0] == spans[1] == spans[2]
    page.get_by_role("button", name="恢复实时", exact=True).click()
    expect(page.locator("#monitor-range")).to_have_value("auto")
    for label, fraction in (("设为起点", .2), ("设为终点", .75)):
        page.get_by_role("button", name=label, exact=True).click()
        area.scroll_into_view_if_needed()
        rect = area.bounding_box()
        page.mouse.click(rect["x"] + rect["width"] * fraction, rect["y"] + rect["height"] / 2)
    expect(zoom).to_be_enabled()

    raw = page.locator("#passive-samples")
    summary = raw.locator(":scope > summary")
    samples = raw.get_by_role("table").filter(has=page.get_by_role("columnheader", name="报表接口", exact=True))
    summary.click()
    expect(samples).to_be_visible(timeout=10000)
    summary.evaluate("(node) => window.monitorTestFocus = node")
    summary.focus()
    page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
    before = page.evaluate("scrollY")
    assert before > 500
    for _ in range(3):
        with page.expect_response(lambda response: "/api/monitor?" in response.url and response.status == 200, timeout=10000):
            page.wait_for_timeout(100)
    assert abs(page.evaluate("scrollY") - before) <= 2
    assert page.evaluate("window.monitorTestFocus === document.activeElement")
    expect(raw).to_have_attribute("open", "")
    expect(samples).to_be_visible()
    expect(clear).to_be_enabled()
    expect(page.get_by_role("button", name="关闭固定点", exact=True)).to_be_enabled()


def run_checks(output, folder, fixture):
    from test_service_lifecycle import request, session

    archive, _ = build(folder)
    root = folder / "便携 测试目录"
    with ZipFile(archive) as data:
        data.extractall(root)
    store = Store(root)
    root = store.root
    profile = store.save_profile({"name": "合成 CS", "protocol": "hy2", "port": fixture.port,
                                  "device_id": "fixture-device", "line_id": "fixture-line", "node_id": "fixture-node",
                                  "device_name": "演示 VPS", "entry_allowed": False}, None)
    store.save_environment({"network_id": "fixture-lan", "network_name": "验证 Wi-Fi", "tun": "off"})
    launch_package(root, fixture.certificate)
    descriptor = root / "data/local-dashboard.json"
    identity = descriptor.read_text(encoding="utf-8")
    launch_package(root, fixture.certificate)
    assert descriptor.read_text(encoding="utf-8") == identity, "The same management instance must reopen"
    instance = json.loads(identity)
    origin = f"http://127.0.0.1:{instance['port']}"
    local_origins = {origin}
    binary = browser_binary()
    assert binary, "A system Chromium browser is required for this evidence"
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=binary, args=["--no-sandbox", "--disable-background-networking"])
        context = browser.new_context(viewport={"width": 1280, "height": 720}, locale="zh-CN")
        page = context.new_page()
        page.set_default_timeout(8000)
        non_local = []

        def local_only(route):
            if any(route.request.url.startswith(base + "/") for base in local_origins):
                route.continue_()
            else:
                non_local.append(route.request.url.split("?", 1)[0])
                route.abort()

        page.context.route("**/*", local_only)
        saved_monitor = None
        try:
            page.goto(f"{origin}/#key={instance['key']}")
            expect(page.get_by_text("本机服务已连接")).to_be_visible()
            expect(page.get_by_role("heading", name="概览")).to_be_visible()
            assert "#" not in page.url
            page.get_by_role("button", name="立即快测").click()
            expect(page.get_by_role("link", name="打开本次报告")).to_be_visible(timeout=20000)
            page.screenshot(path=output / "01-quick-1280x720.png")
            with page.expect_popup() as popup:
                page.get_by_role("link", name="打开本次报告").click()
            expect(popup.value.get_by_role("heading", name="VPS NetLab 快测")).to_be_visible()
            popup.value.close()
            evidence = page.locator("summary").filter(has_text="限量下载（4 MB）请求证据").first
            evidence.click()
            expect(evidence.locator("..").get_by_text("HTTP 响应码")).to_be_visible()
            expect(evidence.locator("..").get_by_role("cell", name="SOCKS5 CONNECT", exact=True)).to_be_visible()
            completed = store.history({"profile": profile["id"]}, limit=1)[0]
            assert completed["details"]["modules"]["https"] == "complete"
            assert completed["details"]["entry_method"] == "socks5"
            assert completed["application_bytes"] >= 4_000_000
            page.get_by_role("link", name="概览").click()
            page.locator("#switch-line").click()
            page.locator("#condition-tun").select_option("on")
            page.locator("#condition-ingress").select_option("http_connect")
            page.get_by_role("button", name="设为临时条件", exact=True).click()
            page.get_by_role("button", name="确认使用临时条件").click()
            page.reload()
            expect(page.get_by_text("临时对照条件", exact=True).first).to_be_visible()
            fixture.server.scenario = "incomplete_download"
            try:
                page.get_by_role("button", name="立即快测").click()
                expect(page.get_by_text("部分速率", exact=True).first).to_be_visible(timeout=18000)
                expect(page.get_by_role("cell", name="接收响应载荷", exact=True).first).to_be_visible()
                page.screenshot(path=output / "05-partial-1280x720.png")
                partial = store.history({"profile": profile["id"]}, limit=1)[0]
                assert partial["details"]["environment"]["tun"] == "on"
                assert partial["details"]["modules"]["https"] == "partial"
                assert partial["details"]["entry_method"] == "http_connect"
                assert store.environment()["tun"] == "off"
                outcome = next(s for s in store.samples(partial["id"]) if s["target"] == "https_download")
                assert outcome["failure_stage"] == "payload" and outcome["actual_bytes"] == 8192
                assert any(stage["key"] == "http_connect" and stage.get("code") == 200 for stage in outcome["stages"])
            finally:
                fixture.server.scenario = ""
            page.locator("#switch-line").click()
            page.get_by_role("button", name="恢复常用", exact=True).click()
            page.get_by_role("button", name="确认恢复常用").click()
            page.get_by_role("button", name="再测一次").click()
            page.get_by_role("button", name="按上次条件重测").click()
            page.wait_for_function("""async previous => {
                const response = await fetch('/api/job', {headers:{'X-NetLab-CSRF':sessionStorage.getItem('netlab-csrf')}});
                const {job} = await response.json();
                return job?.run_id && job.run_id !== previous && job.status !== 'running';
            }""", arg=partial["id"], polling=250, timeout=20000)
            expect(page.get_by_role("link", name="打开本次报告")).to_be_visible(timeout=20000)
            repeated = store.history({"profile": profile["id"]}, limit=1)[0]
            assert repeated["id"] != partial["id"]
            assert repeated["details"]["entry_method"] == "http_connect"
            assert repeated["details"]["environment"]["tun"] == "on"
            timeline = history_fixture(store, profile)
            page.get_by_role("link", name="历史与报告").click()
            page.get_by_role("button", name="应用筛选").click()
            graph = page.get_by_role("group", name="完整下载速率实际时间轴")
            peak = graph.locator(f'[data-run="{timeline[3]}"]')
            expect(peak).to_have_attribute("data-value", "50000")
            positions = [float(graph.locator(f'[data-run="{identifier}"] circle').first.get_attribute("cx")) for identifier in timeline[:3]]
            assert positions[2] - positions[1] > 3 * (positions[1] - positions[0])
            ticks = graph.locator("[data-time-tick]").all_text_contents()
            assert len(set(ticks)) == len(ticks) >= 2 and all(":" in tick for tick in ticks), ticks
            expect(graph.locator(f'[data-run="{timeline[-1]}"] path')).to_have_attribute("stroke", "#a51d2b")
            graph.scroll_into_view_if_needed()
            page.screenshot(path=output / "11-history-time-axis.png")
            focus_range = page.get_by_role("button", name="聚焦常见范围").first
            focus_range.click()
            expect(peak).to_have_count(0)
            page.get_by_role("button", name="显示所有数值").first.click()
            peak.focus()
            peak.press("Enter")
            expect(page.get_by_role("link", name="打开该次报告")).to_be_visible()
            with page.expect_popup() as historic_report:
                page.get_by_role("link", name="打开该次报告").click()
            expect(historic_report.value.get_by_role("heading", name="合成历史图表报告")).to_be_visible()
            assert f"/api/runs/{timeline[3]}/report" in historic_report.value.url
            historic_report.value.close()
            graph.locator(f'[data-run="{timeline[0]}"]').click()
            page.get_by_role("button", name="查看该次详情").click()
            page.get_by_role("heading", name="历史性能参考").scroll_into_view_if_needed()
            expect(page.get_by_text("历史参考未建立。缺少接入网络", exact=False)).to_be_visible()
            page.screenshot(path=output / "12-reference-details.png")
            page.get_by_role("button", name="返回历史列表").click()
            page.get_by_role("button", name="查看详情").first.click()
            expect(page.get_by_role("heading", name="运行详情")).to_be_visible()
            page.get_by_role("button", name="脱敏导出").click()
            expect(page.get_by_role("link", name="netlab-share-", exact=False)).to_be_visible()
            page.locator("#dialog-close").click()
            page.get_by_role("link", name="档案", exact=True).click()
            expect(page.get_by_role("heading", name="完整档案预览")).to_be_visible()
            page.get_by_label("搜索字段").fill("带宽")
            page.screenshot(path=output / "02-profile-1280x720.png")
            page.get_by_role("button", name="复制为变体").click()
            expect(page.locator("#copy-vps-same")).to_be_checked()
            page.locator("#copy-vps-other").check()
            page.get_by_role("button", name="预览差异").click()
            expect(page.get_by_role("heading", name="VPS 字段与授权")).to_be_visible()
            expect(page.get_by_text("新 VPS 使用独立身份。", exact=False)).to_be_visible()
            page.locator("#dialog-close").click()
            page.get_by_role("button", name="取消编辑").click()
            page.get_by_role("button", name="复制为变体").click()
            page.locator("#edit-name").fill("可以删除的演示档案")
            page.get_by_role("button", name="预览差异").click()
            page.get_by_role("button", name="保存档案").click()
            page.get_by_role("button", name="删除档案").click()
            page.get_by_role("button", name="预览删除范围").click()
            page.get_by_role("button", name="确认移除").click()
            expect(page.get_by_text("档案入口已移除。")).to_be_visible()
            page.get_by_role("link", name="设置").click()
            font = page.locator("#display-text-size")
            expect(font).to_have_value("100")
            font.select_option("125")
            assert page.evaluate("parseFloat(getComputedStyle(document.body).fontSize)") == 20
            page.get_by_role("button", name="保存显示设置").click()
            expect(page.get_by_text("设置已保存。", exact=True)).to_be_visible()
            page.reload()
            expect(font).to_have_value("125")
            page.get_by_role("link", name="监测", exact=True).click()
            page.get_by_role("button", name="观察 1 分钟").click()
            page.get_by_role("button", name="确认启动").click()
            expect(page.get_by_role("button", name="停止监测")).to_be_visible()
            page.get_by_role("link", name="设置", exact=True).click()
            neighbor = page.context.new_page()
            neighbor.goto("about:blank")
            page.bring_to_front()
            previous = instance
            page.get_by_role("button", name="停止服务", exact=True).click()
            page.get_by_role("button", name="确认停止").click()
            # Keep the browser UI pumping requests while Start waits for the old lease.
            with ThreadPoolExecutor(max_workers=1) as executor:
                reopened = executor.submit(launch_package, root, fixture.certificate)
                expect(page.get_by_role("heading", name="本机服务已停止")).to_be_visible(timeout=10000)
                reopened.result()
            instance = json.loads(descriptor.read_text(encoding="utf-8"))
            assert instance["key"] != json.loads(identity)["key"], "Start must open a new instance after shutdown"
            assert not page.is_closed() and not neighbor.is_closed()
            exited_process(previous["pid"])
            if previous["port"] != instance["port"]:
                with socket.socket() as old_listener:
                    old_listener.settimeout(0.5)
                    assert old_listener.connect_ex(("127.0.0.1", previous["port"])) != 0
            try:
                with FileLease(root, "dashboard"):
                    raise AssertionError("Start reopened without taking the dashboard lock")
            except Busy:
                pass
            with closing(store.connect()) as connection:
                stopped = connection.execute("SELECT status,ended_utc FROM monitor_sessions ORDER BY started_utc DESC LIMIT 1").fetchone()
                assert stopped["status"] == "stopped" and stopped["ended_utc"]
            origin = f"http://127.0.0.1:{instance['port']}"
            local_origins.add(origin)
            page = page.context.new_page()
            page.set_viewport_size({"width": 1280, "height": 720})
            page.set_default_timeout(8000)
            page.goto(f"{origin}/?view=settings#key={instance['key']}")
            font = page.locator("#display-text-size")
            expect(font).to_have_value("125")
            page.get_by_role("button", name="查看空间明细").click()
            expect(page.get_by_role("heading", name="本地数据占用")).to_be_visible()
            expect(page.get_by_role("dialog").get_by_text("查看精确字节")).to_be_visible()
            page.locator("#dialog-close").click()
            page.get_by_role("button", name="创建私人备份").click()
            expect(page.get_by_text("已创建私人备份", exact=False)).to_be_visible()
            page.get_by_role("button", name="恢复备份").click()
            page.get_by_label("新目录名称").fill("演示独立恢复")
            page.get_by_role("button", name="确认恢复").click()
            expect(page.get_by_text("备份已恢复到独立目录", exact=False)).to_be_visible()
            page.get_by_role("link", name="使用指南").click()
            expect(page.get_by_role("heading", name="使用指南", exact=True)).to_be_visible()
            page.screenshot(path=output / "06-guide-1280x720.png")
            page.set_viewport_size({"width": 800, "height": 720})
            for view in ("概览", "即时检测", "监测", "档案", "历史与报告", "设置", "使用指南"):
                page.get_by_role("link", name=view, exact=True).first.click()
                expect(page.get_by_role("heading", name=view, exact=True).first).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), view
            page.get_by_role("link", name="概览").click()
            expect(page.get_by_role("heading", name="概览")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            page.screenshot(path=output / "03-overview-800x720.png")
            page.set_viewport_size({"width": 1280, "height": 720})
            page.locator("#switch-line").click()
            page.locator("#condition-ingress").select_option("http_connect")
            page.get_by_role("button", name="设为常用", exact=True).click()
            page.get_by_role("button", name="确认设为常用").click()
            page.get_by_role("link", name="监测", exact=True).click()
            page.get_by_role("button", name="观察 10 分钟").click()
            page.get_by_role("button", name="确认启动").click()
            expect(page.get_by_role("button", name="停止监测")).to_be_visible()
            page.get_by_role("button", name="标记此刻网络异常").click()
            page.get_by_role("button", name="保存异常标记").click()
            expect(page.get_by_text("已保存异常标记。")).to_be_visible()
            # A replacement browser tab can observe the still-running service.
            page.close()
            page = browser.new_page(viewport={"width": 1280, "height": 720}, locale="zh-CN")
            page.context.route("**/*", local_only)
            page.set_default_timeout(8000)
            page.goto(f"{origin}/?view=monitor#key={instance['key']}")
            expect(page.get_by_role("button", name="停止监测")).to_be_visible()
            page.wait_for_function("""async () => {
                const token = sessionStorage.getItem('netlab-csrf');
                if (!token) return false;
                const data = await fetch('/api/monitor', {headers:{'X-NetLab-CSRF':token}}).then(r => r.json());
                return data.summary?.used === 16384 &&
                    (data.summary.valid_windows >= 1 || data.points.some(p => p.reason === 'not_applicable'));
            }""", polling=500, timeout=12000)
            monitor_interactions(page, store, output)
            page.locator("#monitor-event").select_option(index=1)
            expect(page.locator("#monitor-event")).not_to_have_value("")
            page.get_by_role("button", name="停止监测").click()
            page.get_by_role("button", name="确认停止").click()
            page.get_by_role("button", name="查看刚结束的会话").click()
            complete_report = page.get_by_role("link", name="打开完整会话报告")
            expect(complete_report).to_be_visible(timeout=10000)
            expect(page.get_by_role("link", name="打开选段报告")).to_be_visible()
            with page.expect_download() as selected_report:
                page.get_by_role("link", name="下载选段报告").click()
            content = Path(selected_report.value.path()).read_text(encoding="utf-8")
            assert "监测选段报告" in content and "当前时间窗统计" in content
            with page.expect_popup() as monitor_report:
                complete_report.click()
            expect(monitor_report.value.get_by_role("heading", name="NetLab 监测报告")).to_be_visible()
            expect(monitor_report.value.locator("svg.netlab-chart-svg")).to_have_count(3)
            monitor_report.value.close()
            saved_monitor = max((root / "reports/monitor").glob("*/*.html"), key=lambda path: path.stat().st_mtime_ns)
            page.get_by_role("link", name="历史与报告", exact=True).click()
            page.get_by_role("button", name="监测历史", exact=True).click()
            expect(page.get_by_role("link", name="打开完整会话报告").first).to_be_visible()
            # Model 125% browser zoom on a 1280×720 viewport by giving Edge 1024×576
            # CSS pixels and using 1.25 device pixels per CSS pixel.
            zoomed = browser.new_page(viewport={"width": 1024, "height": 576}, device_scale_factor=1.25, locale="zh-CN")
            try:
                zoomed.context.route("**/*", local_only)
                zoomed.goto(f"{origin}/#key={instance['key']}")
                expect(zoomed.get_by_text("本机服务已连接")).to_be_visible()
                for name in ("概览", "即时检测", "监测", "档案", "历史与报告", "设置", "使用指南"):
                    zoomed.get_by_role("link", name=name, exact=True).first.click()
                    expect(zoomed.get_by_role("heading", name=name, exact=True).first).to_be_visible()
                    assert zoomed.evaluate("document.documentElement.scrollWidth <= innerWidth && devicePixelRatio === 1.25"), name
                    assert zoomed.evaluate("parseFloat(getComputedStyle(document.body).fontSize) >= 16")
                zoomed.screenshot(path=output / "07-guide-125pct-1280x720.png")
                zoomed.get_by_role("link", name="档案", exact=True).first.click()
                zoomed.screenshot(path=output / "08-profile-125pct-1280x720.png")
            finally:
                zoomed.close()
            assert not non_local, non_local
            print("Extracted dashboard: SOCKS5 complete, HTTP CONNECT partial, 16 KiB HTTP CONNECT monitoring and event replay")
            print("Layout: all 7 views at 800px with 125% app font and at 1024 CSS px rendered at 1.25 DPR (1280 px)")
        finally:
            current = None
            if descriptor.exists():
                with suppress(OSError, HTTPException, AssertionError):
                    current = json.loads(descriptor.read_text(encoding="utf-8"))
                    client, headers = session(current)
                    with closing(client):
                        request(client, "POST", "/api/shutdown", headers=headers, body={"confirmed": True})
            deadline = time.monotonic() + 8
            while descriptor.exists() and time.monotonic() < deadline:
                page.wait_for_timeout(100)
            assert not descriptor.exists(), "Dashboard did not release its instance state"
            if current:
                exited_process(current["pid"])
            if saved_monitor:
                offline = browser.new_page()
                if sys.platform == "win32":
                    offline.goto(saved_monitor.as_uri())
                else:
                    # The managed Chromium policy blocks file: navigation.
                    offline.set_content(saved_monitor.read_text(encoding="utf-8"))
                expect(offline.get_by_role("heading", name="NetLab 监测报告")).to_be_visible()
                expect(offline.locator("svg.netlab-chart-svg")).to_have_count(3)
                offline_plot = offline.locator('svg[data-lane="traffic"]')
                before = offline_plot.get_attribute("data-range-start")
                drag_chart(offline, offline_plot.locator(".netlab-chart-plot-area"), .2, .8)
                offline.get_by_role("button", name="放大选段", exact=True).click()
                assert offline_plot.get_attribute("data-range-start") != before
                offline.close()
            browser.close()


if __name__ == "__main__":
    output = Path(sys.argv[1]).resolve()
    output.mkdir(parents=True, exist_ok=True)
    HttpsTests.setUpClass()
    try:
        with TemporaryDirectory(prefix="NetLab-browser-", ignore_cleanup_errors=True) as directory:
            run_checks(output, Path(directory), HttpsTests)
    finally:
        HttpsTests.doClassCleanups()
