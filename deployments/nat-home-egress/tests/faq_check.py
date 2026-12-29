"""Offline FAQ and guide checks. Pass --browser for an isolated Chromium search exercise."""

import argparse
import base64
import hashlib
import re
import shutil
import sys
from pathlib import Path

CLIENT = Path(__file__).resolve().parents[1] / "client"
FAQ = CLIENT / "faq.html"
GUIDE = CLIENT / "guide.html"

# Keep the UI wording and common searches discoverable together.
QUERIES = {
    "查看入口": "sniff",
    "嗅探": "sniff",
    "仅路由": "sniff",
    "只给 IP": "sniff",
    "metadataOnly": "sniff",
    "没有 SNI": "sniff",
    "QUIC": "sniff",
    "FakeDNS": "sniff",
    "TUN 开关与文件不一致": "tunnel",
    "前置核心": "tunnel",
    "此模式无法确认去向": "tunnel",
    "保护优先": "tunnel",
    "0/4": "tunnel",
    "查看哪些节点变了": "sourcechanges",
    "拥塞控制": "sourcechanges",
    "继承全局": "sourcechanges",
    "仅凭 IP 无法区分": "observations",
    "地址变化": "observations",
    "缺少对照": "observations",
    "本次记录": "observations",
    "待完成删除": "localdelete",
    "只删除测试集": "localdelete",
    "CoreTypeItem": "nativefields",
    "核心留空": "nativefields",
    "TransportExtra": "nativefields",
    "XhttpMode": "nativefields",
    "应用映射": "nativefields",
    "管理出口": "multi",
    "自定义出口": "multi",
    "新增出口": "multi",
    "移除出口": "multi",
    "第三条直连": "multi",
    "全部改用 VLESS": "backup",
    "先补齐组合线路": "backup",
    "多出口未核验": "backup",
    "TCP 备用": "backup",
    "修订 7": "upgrade",
    "检查 v2rayN 当前节点": "inspect",
    "核对旧绑定": "orphan",
    "有 N 份旧绑定需要核对": "orphan",
    "查看已移除组合（30）": "filtered",
    "插入位置": "position",
    "移动到第 N 条": "position",
    "新增规则": "position",
    "未选用": "inspect",
    "已选中，待重载": "inspect",
    "正在使用，配置一致": "inspect",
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
    "组合详情": "home",
    "首页组合列表": "home",
    "名称显示不全": "home",
    "编辑分流规则": "home",
    "帮助返回": "home",
    "返回原焦点": "home",
    "Page Down": "home",
    "短编号": "names",
    "同名规则集": "names",
    "重名规则集": "names",
    "新建组合": "names",
    "自动命名": "names",
    "组合名称留空": "names",
    "历史存档（3）": "filtered",
    "历史搜索": "filtered",
    "历史归属": "filtered",
    "删除了为什么还能找到": "filtered",
    "历史存档入口": "filtered",
    "全库保留最近": "history",
    "修订 6.1": "upgrade",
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
    "删除测试组合": "remove",
    "确认从项目移除": "remove",
    "从当前项目移除组合": "remove",
    "核对并解除这一项绑定": "external",
    "副本缺失": "external",
    "写入已锁定": "external",
    "确认一次性清理": "filtered",
    "清理结果与保留原因": "filtered",
    "恢复草稿": "restore",
    "恢复不同步的草稿": "restore",
    "找回草稿": "restore",
    "更新自动清理设置": "history",
    "重新预览": "filtered",
    "同时移除独立规则集": "remove",
    "删除规则集": "remove",
    "已停用": "layers",
    "项目里已删": "layers",
    "磁盘上仍有历史": "layers",
    "正在使用": "external",
    "导入未绑定": "external",
    "先在 v2rayN 删除": "external",
    "手改文件": "external",
    "两份同内容": "external",
    "已移除": "filtered",
    "筛查组合": "filtered",
    "按组合清理": "filtered",
    "确认清理": "filtered",
    "混合快照": "protected",
    "上版": "protected",
    "无法确认归属": "protected",
    "历史 恢复": "restore",
    "旧版数据目录": "directories",
    "VPS-P3": "directories",
    "vps-p3d": "directories",
    "VPS-P3D2": "directories",
    "可逆改名": "directories",
    "迁移旧设置": "upgrade",
    "original-v3": "upgrade",
    "升级回退": "upgrade",
    "试匹配前后": "firsthit",
    "第一条命中": "firsthit",
    "试匹配": "preview",
    "不确定": "preview",
    "比较规则 / 组合": "compare",
    "两个组合": "compare",
    "比较同一目标": "compare",
}


def check_native():
    sys.path.insert(0, str(CLIENT))
    try:
        import faq_ui

        items = faq_ui.topics()
        for query, section in QUERIES.items():
            assert faq_ui.lookup(items, query)[:1] == [section], query
        print(f"Native FAQ search passed. {len(QUERIES)} top results from {len(items)} questions.")
    finally:
        sys.path.pop(0)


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
    readme = (CLIENT / "README.md").read_text(encoding="utf-8")
    for target, key in re.findall(r"\]\((faq\.html|guide\.html)#([^()]+)\)", readme):
        assert f'id="{key}"' in (page if target == "faq.html" else guide), key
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
        for query, section in [
            ("删除组合", "remove"),
            ("历史存档", "filtered"),
            ("组合详情", "home"),
            ("旧版数据目录", "directories"),
        ]:
            page.locator(f'button[data-find="{query}"]').click()
            assert field.input_value() == query
            assert page.locator(f"details#{section}[open]").is_visible()
            field.press("Enter")
            assert page.locator(f"details#{section} summary:focus").count() == 1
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
            field.fill("旧版数据目录")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            page.locator("#directories a[href='#upgrade']").click()
            page.locator("details#upgrade[open] summary:focus").wait_for(state="visible", timeout=2500)
            page.locator("#reset").click()
            page.locator("footer a[href='#top']").click()
            page.locator("#q:focus").wait_for(state="visible", timeout=2500)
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
    check_native()
    if args.browser:
        check_search()
