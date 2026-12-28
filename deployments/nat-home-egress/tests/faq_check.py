"""Offline FAQ and guide checks. Pass --browser for an isolated Chromium search exercise."""

import argparse
import base64
import hashlib
import re
import shutil
from pathlib import Path


CLIENT = Path(__file__).resolve().parents[1] / "client"
FAQ = CLIENT / "faq.html"
GUIDE = CLIENT / "guide.html"

# Keep the UI wording and common searches discoverable together.
QUERIES = {
    "解除绑定": "unbind",
    "解绑": "unbind",
    "断开关联": "unbind",
    "绑定已导入节点": "bind",
    "绑定已导入的智能节点（1）": "bind",
    "重新识别": "scan",
    "重新扫描": "scan",
    "复制导入路径": "import",
    "未绑定后再修改": "outdated",
    "新旧副本": "outdated",
    "异常绑定": "drift",
    "保存并更新": "scope",
    "按范围保存": "scope",
    "只补写": "backlog",
    "重启服务": "reload",
    "检查加载": "inspect",
    "重新核对加载": "inspect",
    "只读诊断": "inspect",
    "联网验证": "network",
    "联网比较当前组合": "network",
    "查看引用": "refs",
    "规则集引用": "refs",
    "删除所选规则（3）": "rows",
    "清空可见规则（12）": "rows",
    "删除组合": "remove",
    "存档": "history",
    "预览与清理": "history",
    "加载 核对": "inspect",
    "检查加载/核对加载": "inspect",
    "绑定与解绑": "unbind",
    "解绑按钮": "unbind",
    "选择本次保存范围": "scope",
    "仅生成": "scope",
    "异常锁定": "drift",
    "重载服务": "reload",
    "新旧版本": "outdated",
    "绑定操作": "bind",
}


def check_files():
    page = FAQ.read_text(encoding="utf-8")
    guide = GUIDE.read_text(encoding="utf-8")
    for html, target, linked in ((page, "guide.html", guide), (guide, "faq.html", page)):
        ids = re.findall(r'\bid="([^"]+)"', html)
        assert len(ids) == len(set(ids))
        assert f'href="{target}' in html
        for url in re.findall(r'\b(?:href|src)="([^"]+)"', html):
            path, _, key = url.partition("#")
            if path.startswith("images/") and html is guide:
                assert (CLIENT / path).is_file()
                continue
            assert path in ("", target)
            if key:
                assert f'id="{key}"' in (html if not path else linked)
    assert len(set(re.findall(r'src="(images/[^"]+)"', guide))) == 21
    (script,) = re.findall(r"<script>(.*?)</script>", page, re.DOTALL)
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode("ascii")
    assert "default-src 'none'" in page and f"script-src 'sha256-{digest}'" in page
    for section in set(QUERIES.values()):
        assert f'<details id="{section}"' in page
    print("FAQ static checks passed. Inline script digest, two-way links, all 21 illustrations.")


def check_search():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as engine:
        browser = engine.chromium.launch(executable_path=shutil.which("chromium"))
        context = browser.new_context(offline=True, accept_downloads=False)
        page = context.new_page()
        errors, requests = [], []
        page.on("pageerror", lambda exc: errors.append(type(exc).__name__))
        page.on("request", lambda req: requests.append(req.url.split(":")[0]))
        page.set_content(FAQ.read_text(encoding="utf-8"))
        field = page.locator("#q")
        for query, section in QUERIES.items():
            field.fill(query)
            assert page.locator("details#" + section).is_visible(), section
        field.fill("missing-sample-987")
        assert page.locator("details:visible").count() == 0
        assert page.locator("#empty").is_visible()
        field.press("Escape")
        assert page.locator("details:visible").count() == page.locator("details").count()
        for width in (320, 680, 960):
            page.set_viewport_size({"width": width, "height": 580})
            field.fill("解绑")
            field.press("Enter")
            assert page.locator("details#unbind[open]").is_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            page.locator("#reset").click()
            assert field.input_value() == ""
        field.fill("旧副本")
        page.locator("#outdated summary").click()
        page.locator("#reset").click()
        assert not requests and not errors
        browser.close()
    print(f"FAQ browser checks passed. {len(QUERIES)} terms, keyboard, widths, no network requests.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    check_files()
    if args.browser:
        check_search()
