"""Issue 18. Real Tk dialogs, synthetic records. No client, external files or network."""

import gc
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import compare_ui
import comparison
import editor
import egress
import gui
import impact_ui
import matcher
import nodes
import policy
import setup_ui
import test_modes
from test_compare import book, site
from test_positions import find
from test_result_ui import labels
from test_workbench import snapshot
from widgets import Dialog


def sample():
    p = editor.prepare(policy.project())
    egress.rename(p, "HOME", "台湾家宽")
    jp, us = egress.add(p, "日本"), egress.add(p, "美国")

    def put(tag, number, alias):
        ob = nodes.from_profile(test_modes.profile(number), {"CoreBasicItem": {}})
        return nodes.put(p, nodes.candidate(ob, tag, alias), confirmed=True)

    daily = {
        "HOME": put("HOME", 3, "台湾日常"),
        "LC": put("LC", 5, "莱卡云跳跃"),
        jp: put(jp, 1, "日本专线"),
        us: put(us, 4, "美国日常"),
    }
    backup = {
        "HOME": put("HOME", 2, "台湾备用"),
        "LC": put("LC", 1, "莱卡云备用"),
        jp: daily[jp],
        us: put(us, 2, "美国备用"),
    }
    for i, (letter, tag) in enumerate(zip("abcd", daily, strict=True)):
        editor.edit_rule(p, site(letter + ".example.org", tag, remarks="站点 " + letter.upper()), index=i)
    return p, jp, us, policy.put_mode(p, "日常", daily), policy.put_mode(p, "TCP 备用", backup)


class Predictions(unittest.TestCase):
    def setUp(self):
        self.addCleanup(gc.collect)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "local"
        self.root = gui.tk.Tk()
        self.app = gui.App(self.root, self.folder, auto=False)
        self.addCleanup(self.app.close)
        p, self.jp, self.us, self.daily, self.tcp = sample()
        self.app.commit(p, "")
        self.root.geometry("940x630")
        self.app.tabs.select(2)
        self.rules = self.app.book
        self.rules.choose(self.app.draft.sid, self.daily)
        self.root.update()

    def both(self):
        panel = compare_ui.show(self.rules)
        by_id = {mid: name for name, (_, mid) in panel.choices.items()}
        panel.left.set(by_id[self.daily])
        panel.right.set(by_id[self.tcp])
        self.root.update()
        return panel

    def test_four_exits_one_rule_set_no_writes(self):
        before = snapshot(self.folder)
        original = deepcopy(self.app.p)
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError),
            patch("socket.socket.connect", side_effect=AssertionError),
        ):
            panel = self.both()
            self.assertIn("莱卡云　HY2", panel.view.rows[2][1])
            self.assertIn("日本　VLESS", panel.view.rows[2][1])
            self.assertEqual(panel.view.rows[2][2], "VLESS")
            for prefix, tag, day, name, backup, number in (
                ("a", "HOME", "HY2", "台湾日常", "台湾备用", 1),
                ("b", "LC", "HY2", "莱卡云跳跃", "莱卡云备用", 2),
                ("c", self.jp, "VLESS", "日本专线", "日本专线", 3),
                ("d", self.us, "HY2", "美国日常", "美国备用", 4),
                ("sub.a", "LC", "HY2", "莱卡云跳跃", "莱卡云备用", None),
                ("other", "LC", "HY2", "莱卡云跳跃", "莱卡云备用", None),
            ):
                panel.target.set(prefix + ".example.org")
                panel.run.invoke()
                self.root.update()
                self.assertEqual([(r.number, r.tag) for r in panel.results], [(number, tag)] * 2)
                self.assertEqual(panel.view.rows[2][1:3], (day, "VLESS"))
                self.assertEqual(panel.view.rows[3][1:3], ("开启" if tag == "LC" else "关闭", "关闭"))
                self.assertIn(name, labels(panel.table))
                self.assertIn(backup, labels(panel.table))
            panel.details.invoke()
            self.root.update()
            self.assertIn("美国日常", "".join(labels(panel.more)))
            self.assertNotIn(self.us, "".join(labels(panel.more)))
            panel.destroy()
            win = impact_ui.show(self.rules)
            win.target.set("c.example.org")
            win.run.invoke()
            self.root.update()
            self.assertIn("日本", win.title_text.get())
            self.assertIn("第 3 条", "".join(labels(win.content)))
            self.assertIn("日本专线", "".join(labels(win.content)))
            win.destroy()
        self.assertEqual(self.app.p, original)
        self.assertEqual(snapshot(self.folder), before)

    def test_missing_line_is_not_direct_and_no_lc_is_valid(self):
        p = deepcopy(self.app.p)
        del p["modes"][self.tcp]["selected"][self.jp]
        self.app.commit(p, "")
        panel = self.both()
        self.assertIn("缺少线路", panel.title_text.get())
        panel.target.set("c.example.org")
        panel.run.invoke()
        self.root.update()
        self.assertIn("缺少线路", panel.title_text.get())
        self.assertIn("右侧「日本」", panel.title_text.get())
        self.assertIn("日本", "".join(labels(panel.notices)))
        self.assertIn("日本专线", labels(panel.table))
        self.assertEqual(panel.view.rows[2][1:3], ("VLESS", "缺少线路"))
        self.assertNotIn("直连", "".join(labels(panel.table)))
        panel.destroy()
        self.rules.choose(self.app.draft.sid, self.tcp)
        win = impact_ui.show(self.rules)
        win.target.set("c.example.org")
        win.run.invoke()
        self.assertIn("缺少线路", win.title_text.get())
        for token in ("日本", "TCP 备用", "第 3 条"):
            self.assertIn(token, "".join(labels(win.content)))
        win.destroy()

        p = deepcopy(self.app.p)
        p["default"] = self.us
        p["rules"][1]["outboundTag"] = "direct"
        for m in p["modes"].values():
            del m["selected"]["LC"]
        p["modes"][self.tcp]["selected"][self.jp] = p["modes"][self.daily]["selected"][self.jp]
        self.app.commit(p, "")
        panel = self.both()
        self.assertNotIn("莱卡云", "".join(labels(panel.table)))
        for host, expected in (("other", "美国"), ("b", "本机直连")):
            panel.target.set(host + ".example.org")
            panel.run.invoke()
            self.assertEqual(panel.view.rows[0][1:3], (expected, expected))
        panel.destroy()

    def test_rename_and_assignment_preserve_identity(self):
        r = self.rules
        self.assertIn("台湾家宽", r.exit_box["values"])
        r.group.set("日本")
        self.root.update()
        (rid,) = r.tree.get_children()
        self.assertIn("日本专线", r.tree.item(rid, "values")[5])
        p = deepcopy(self.app.p)
        egress.rename(p, self.jp, "东京")
        egress.add(p, "日本")
        self.app.commit(p, "")
        self.root.update()
        self.assertEqual(r.group.get(), "东京")
        self.assertEqual(r.tree.get_children(), (rid,))
        r.defaults()
        win = self.root.grab_current()
        find(win, "exit").set("东京")
        win.accept.invoke()
        self.assertEqual(self.app.p["default"], self.jp)
        r.tree.selection_set(rid)
        r.destination.set("美国")
        r.batch("exit")
        self.root.grab_current().accept.invoke()
        self.root.update()
        self.assertEqual(self.app.p["rules"][2]["outboundTag"], self.us)
        self.assertFalse(r.tree.get_children())
        self.assertEqual(matcher.analyze(self.app.p, "other.example.org").tag, self.jp)
        r.clear_filter()
        r.tree.selection_set(rid)
        r.edit(True)
        win = self.root.grab_current()
        self.assertEqual(find(win, "exit").get(), "美国")
        find(win, "exit").set("东京")
        win.accept.invoke()
        self.assertEqual(self.app.p["rules"][2]["outboundTag"], self.jp)

    def test_unknown_default_and_foreign_name_require_explicit_mapping(self):
        data = policy.project()
        jp = egress.add(data, "日本")
        us = egress.add(data, "美国")
        data.update(default=us, rules=[site("c.example.org", jp), site("b.example.org", "LC")])
        export = policy.export_rules(data)
        before = snapshot(self.folder)

        def load(payload):
            win = Dialog(self.root, "规则导入", "import_rules")
            dialog = setup_ui.Importer(self.app, win.body, win, payload)
            self.root.update()
            return dialog

        pending = load(export)
        self.assertTrue(pending.accept.instate(["disabled"]))
        self.assertEqual(pending.current_tag, jp)
        self.assertIn("日本", pending.tree.item("0", "values")[2])
        pending.target.set("日本")
        pending.map_button.invoke()
        self.root.update()
        self.assertEqual(pending.current_tag, us)
        self.assertEqual(pending.target.get(), "")
        self.assertTrue(pending.accept.instate(["disabled"]))
        pending.mode.set("追加到本地末尾")
        pending.paint()
        self.root.update()
        self.assertFalse(pending.accept.instate(["disabled"]))
        self.assertFalse(pending.tree.exists("default"))
        self.assertEqual(pending.build()["default"], "LC")
        pending.mode.set("替换全部本地规则")
        pending.paint()
        self.root.update()
        self.assertTrue(pending.accept.instate(["disabled"]))
        self.assertEqual(pending.current_tag, us)
        pending.target.set("美国")
        pending.map_button.invoke()
        self.root.update()
        self.assertFalse(pending.accept.instate(["disabled"]))
        preview = pending.build()
        self.assertEqual(preview["default"], self.us)
        self.assertEqual(preview["rules"][0]["outboundTag"], self.jp)
        self.assertEqual(preview["rules"][1]["outboundTag"], "LC")
        pending.dialog.destroy()
        self.assertEqual(snapshot(self.folder), before)
        same = load(dict(export, default=jp))
        same.target.set("日本")
        same.map_button.invoke()
        self.root.update()
        self.assertFalse(same.accept.instate(["disabled"]))
        self.assertEqual(same.build()["default"], self.jp)
        self.assertEqual(same.tree.item("default", "values")[3], "日本")
        same.dialog.destroy()
        local = load(policy.export_rules(self.app.p))
        self.assertFalse(local.accept.instate(["disabled"]))
        self.assertTrue(local.map_button.instate(["disabled"]))
        self.assertEqual(local.build()["rules"], self.app.p["rules"])
        local.dialog.destroy()
        collision = load(dict(export, exits={"proxy": "美国"}))
        self.assertTrue(collision.accept.instate(["disabled"]))
        self.assertFalse(collision.rows)
        collision.dialog.destroy()
        self.assertEqual(snapshot(self.folder), before)


class PortOrder(unittest.TestCase):
    def test_compare_same_port_lists_in_different_order(self):
        a = site("a.example.org", "LC", port="443,80,99-101")
        b = dict(a, port="80,99-101,443")
        self.assertFalse(comparison.difference(book([a]), book([b])).fields)
        changed = comparison.difference(book([a]), book([dict(b, outboundTag="HOME")]))
        self.assertTrue(changed.first_change)
        self.assertTrue(comparison.difference(book([a]), book([dict(b, port="80,443")])).fields)
