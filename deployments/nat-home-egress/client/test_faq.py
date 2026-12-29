"""Check the native reader without a browser, network or client profile."""

import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import faq_ui
import widgets


class Faq(unittest.TestCase):
    def test_topics_and_ranking(self):
        topics = faq_ui.topics()
        old = "unbind bind scan import outdated drift scope backlog inspect reload network refs preview rows layers remove external filtered protected history restore directories upgrade".split()
        self.assertTrue(set(old) <= topics.keys())
        for topic in topics.values():
            self.assertTrue(topic.title and topic.body and topic.label)
            self.assertNotIn("<p>", topic.body)
            self.assertNotIn("href=", topic.body)
            self.assertTrue(set(topic.links) <= topics.keys())
        for query, key in {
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
            "设置与诊断 → 预览与清理": "history",
            "重新识别": "scan",
            "解除绑定": "unbind",
            "解绑": "unbind",
            "绑定": "bind",
            "移动到第 N 条": "position",
            "移动到第 23 条": "position",
            "确认移动": "position",
            "确认插入": "position",
            "所选规则之后": "position",
            "插入位置": "position",
            "新增规则": "position",
            "新建规则集": "refs",
            "删除组合": "remove",
            "只补写": "backlog",
            "回退本地生成版": "restore",
            "有 2 份旧绑定需要核对": "orphan",
            "核对并解除这一条": "orphan",
            "查看已移除组合（33）": "filtered",
            "筛查组合": "filtered",
            "检查加载": "inspect",
            "正在使用，配置一致": "inspect",
            "检查 v2rayN 当前节点": "inspect",
            "未选用": "inspect",
            "只读诊断": "inspect",
            "「查看引用」": "refs",
            "升级回退": "upgrade",
            "旧目录": "directories",
            "重新扫描": "scan",
        }.items():
            with self.subTest(query=query):
                self.assertEqual(faq_ui.lookup(topics, query)[0], key)
        self.assertFalse(faq_ui.lookup(topics, "missing.sample.987"))
        self.assertIn("按提示排查", topics["protected"].body)
        self.assertIn("移除", topics["filtered"].body)
        self.assertIn("历史存档（N）", topics["filtered"].body)
        self.assertIn("不会恢复", topics["filtered"].body)
        self.assertIn("短编号", topics["names"].body)
        self.assertIn("智能 VLESS 社交", topics["names"].body)
        self.assertIn("组合详情", topics["home"].body)
        self.assertIn("Page Down", topics["home"].body)
        self.assertIn("修订 6.1", topics["upgrade"].body)
        self.assertIn("旧绑定", topics["orphan"].body)
        self.assertIn("已选中，待重载", topics["inspect"].body)

    def test_closing_help_does_not_reclaim_focus_that_already_moved(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        widgets.theme(root)
        form, other = tk.Entry(root), tk.Entry(root)
        form.pack()
        other.pack()
        root.update()
        form.focus_force()
        root.update()
        panel = faq_ui.show(SimpleNamespace(root=root))
        root.update()
        self.assertIs(panel.previous, form)
        self.assertIs(root.grab_current(), panel)
        # Windows redirects focus back to a visible modal that owns the grab.
        # Simulate a dismissed panel with deferred destruction: explicitly end
        # modality, move to another field, then check the delayed destroy path.
        panel.grab_release()
        panel.withdraw()
        root.update()
        self.assertIsNone(root.grab_current())
        other.focus_force()
        root.update()
        self.assertIs(root.focus_get(), other)
        with patch.object(form, "focus_set") as focus:
            panel.destroy()
            focus.assert_not_called()
        root.update()
        self.assertIs(root.focus_get(), other)

    def test_nested_help_is_local_and_preserves_editor(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        widgets.theme(root)
        root.geometry("940x630")
        doc = tk.Text(root, width=36, height=6, exportselection=False)
        doc.pack()
        doc.insert("1.0", "草稿\n" * 60)
        doc.yview_moveto(0.5)
        doc.tag_add("sel", "30.0", "30.2")
        root.update()
        before = (doc.get("1.0", "end"), doc.yview(), doc.tag_ranges("sel"))
        guide = Mock()
        app = SimpleNamespace(root=root, help_page=guide)
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError()),
            patch("webbrowser.open", side_effect=AssertionError()),
        ):
            owner = widgets.Dialog(root, "预览与清理", "history_preview", 550)
            owner.present("返回", owner.destroy)
            for _ in range(2):
                panel = faq_ui.show(app, "预览与清理", parent=owner)
                root.update()
                self.assertIs(root.grab_current(), panel)
                self.assertEqual(panel.matches[0], "history")
                self.assertIn("存档", panel.answer.get("1.0", "end"))
                panel.query.set("新增规则")
                root.update()
                self.assertEqual(panel.matches[0], "position")
                self.assertIn("第 4 条", panel.answer.get("1.0", "end"))
                panel.query.set("missing.sample.987")
                root.update()
                self.assertFalse(panel.matches)
                self.assertNotIn("第 4 条", panel.answer.get("1.0", "end"))
                panel.query.set("")
                panel.field.focus_force()
                root.update()
                panel.field.event_generate("<Down>")
                root.update()
                self.assertEqual(panel.results.curselection(), (1,))
                panel.results.event_generate("<Escape>")
                root.update()
                self.assertIs(root.grab_current(), owner)
            guide.assert_not_called()
            owner.destroy()
            self.assertEqual(before, (doc.get("1.0", "end"), doc.yview(), doc.tag_ranges("sel")))
            panel = faq_ui.show(app)
            panel.field.focus_force()
            root.update()
            panel.field.event_generate("<F1>")
            root.update()
            guide.assert_called_once_with()
            panel.destroy()
