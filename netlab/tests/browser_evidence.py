"""End-to-end checks of the unpacked dashboard against a disposable Mixed proxy."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from package_windows import build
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


def run_checks(output, folder, fixture):
    archive, _ = build(folder)
    root = folder / "便携 测试目录"
    with ZipFile(archive) as data:
        data.extractall(root)
    store = Store(root)
    profile = store.save_profile({"name": "合成 CS", "protocol": "hy2", "port": fixture.port,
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
        page = browser.new_page(viewport={"width": 1280, "height": 720}, locale="zh-CN")
        page.set_default_timeout(8000)
        non_local = []

        def local_only(route):
            if any(route.request.url.startswith(base + "/") for base in local_origins):
                route.continue_()
            else:
                non_local.append(route.request.url.split("?", 1)[0])
                route.abort()

        page.context.route("**/*", local_only)
        try:
            page.goto(f"{origin}/#key={instance['key']}")
            expect(page.get_by_text("本机服务已连接")).to_be_visible()
            expect(page.get_by_role("heading", name="概览")).to_be_visible()
            assert "#" not in page.url
            page.get_by_role("button", name="切换线路").click()
            page.get_by_role("button", name="已切换，使用此档案").click()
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
            page.locator("#current-tun").select_option("on")
            page.get_by_role("button", name="保存当前网络").click()
            expect(page.get_by_text("当前网络设置已保存。")).to_be_visible()
            fixture.server.scenario = "incomplete_download"
            try:
                page.get_by_role("link", name="即时检测", exact=True).click()
                page.locator("#quick-entry-method").select_option("http_connect")
                page.get_by_role("button", name="再测一次").click()
                expect(page.get_by_text("部分速率", exact=True).first).to_be_visible(timeout=18000)
                expect(page.get_by_role("cell", name="接收响应载荷", exact=True).first).to_be_visible()
                page.screenshot(path=output / "05-partial-1280x720.png")
                partial = store.history({"profile": profile["id"]}, limit=1)[0]
                assert partial["details"]["environment"]["tun"] == "on"
                assert partial["details"]["modules"]["https"] == "partial"
                assert partial["details"]["entry_method"] == "http_connect"
                outcome = next(s for s in store.samples(partial["id"]) if s["target"] == "https_download")
                assert outcome["failure_stage"] == "payload" and outcome["actual_bytes"] == 8192
                assert any(stage["key"] == "http_connect" and stage.get("code") == 200 for stage in outcome["stages"])
            finally:
                fixture.server.scenario = ""
            page.get_by_role("link", name="历史与报告").click()
            page.get_by_role("button", name="应用筛选").click()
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
            page.evaluate("""() => fetch('/api/shutdown', {
                method:'POST', headers:{'Content-Type':'application/json',
                'X-NetLab-CSRF':sessionStorage.getItem('netlab-csrf')}, body:'{"confirmed":true}'
            }).then(response => {if (!response.ok) throw Error('Shutdown failed');})""")
            launch_package(root, fixture.certificate)
            instance = json.loads(descriptor.read_text(encoding="utf-8"))
            assert instance["key"] != json.loads(identity)["key"], "Start must open a new instance after shutdown"
            origin = f"http://127.0.0.1:{instance['port']}"
            local_origins.add(origin)
            page.goto(f"{origin}/?view=settings#key={instance['key']}")
            expect(font).to_have_value("125")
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
            page.get_by_role("link", name="监测", exact=True).click()
            page.get_by_role("button", name="观察 1 分钟").click()
            page.locator("#monitor-entry-method").select_option("http_connect")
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
            page.locator("#monitor-event").select_option(index=1)
            expect(page.locator("#monitor-event")).not_to_have_value("")
            page.screenshot(path=output / "04-monitor-1280x720.png")
            page.get_by_role("button", name="停止监测").click()
            page.get_by_role("button", name="确认停止").click()
            expect(page.get_by_role("link", name="打开离线报告")).to_be_visible(timeout=10000)
            with page.expect_popup() as monitor_report:
                page.get_by_role("link", name="打开离线报告").click()
            expect(monitor_report.value.get_by_role("heading", name="NetLab 监测报告")).to_be_visible()
            monitor_report.value.close()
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
            if page.evaluate("sessionStorage.getItem('netlab-csrf')"):
                page.evaluate("""() => fetch('/api/shutdown', {
                    method:'POST', headers:{'Content-Type':'application/json',
                    'X-NetLab-CSRF':sessionStorage.getItem('netlab-csrf')}, body:'{"confirmed":true}'
                }).catch(() => {})""")
            browser.close()
    deadline = time.monotonic() + 8
    while descriptor.exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not descriptor.exists(), "Dashboard did not release its instance state"


if __name__ == "__main__":
    output = Path(sys.argv[1]).resolve()
    output.mkdir(parents=True, exist_ok=True)
    HttpsTests.setUpClass()
    try:
        with TemporaryDirectory(prefix="NetLab-browser-") as directory:
            run_checks(output, Path(directory), HttpsTests)
    finally:
        HttpsTests.doClassCleanups()
