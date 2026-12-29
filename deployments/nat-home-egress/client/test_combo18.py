"""Issue 18. Real Tk controls on an isolated project. No network operations."""

from copy import deepcopy
import unittest

import editor
import egress
import nodes
import test_modes
import test_workbench
from test_positions import find


@unittest.skipUnless(test_modes.CORE, "verified core required")
class MultiExit(unittest.TestCase):
    setUp = test_modes.Cases.setUp
    add_nodes = test_modes.Cases.add_nodes
    open_gui = test_workbench.Workbench.open_gui

    def start(self):
        draft = editor.Draft(self.folder)
        p = deepcopy(draft.p)
        p["location"] = self.p["location"]
        draft.change(p)
        root, app, idle = self.open_gui()
        root.geometry("940x630")
        idle()
        return root, app, idle

    def test_picker_quick_add_and_no_legacy_exits(self):
        root, app, idle = self.start()
        before = test_workbench.snapshot(self.root)
        self.assertEqual(app.stage, 2)
        picker = app.picker
        picker.tree.selection_set("1")
        idle()
        find(app.home, "new_exit").invoke()
        idle()
        win = root.grab_current()
        find(win, "name").insert(0, "东京")
        win.accept.invoke()
        idle()
        tokyo = next(tag for tag, label in egress.labels(app.p).items() if label == "东京")
        self.assertEqual(picker.groups, {"1": tokyo})
        picker.tree.selection_set("4")
        idle()
        picker.dest.set("东京")
        picker.dest.event_generate("<<ComboboxSelected>>")
        idle()
        self.assertEqual(picker.groups, {"1": tokyo, "4": tokyo})
        picker.accept.invoke()
        idle()
        self.assertEqual(app.stage, 3)
        p = deepcopy(app.p)
        p["default"] = tokyo
        editor.edit_rule(p, test_workbench.site("direct.example.org", "direct"))
        app.commit(p, "合成示例")
        app.guide()
        idle()
        self.assertEqual(app.stage, 4)
        self.assertTrue(app.suggested)
        self.assertTrue(all(set(m["selected"]) == {tokyo} for m in app.suggested))
        win = app.mode("new")
        idle()
        self.assertEqual(list(win.picks), [tokyo])
        win.vless.invoke()
        win.accept.invoke()
        idle()
        self.assertEqual(app.stage, 5)
        self.assertEqual(set(app.p["modes"][app.mode_id()]["selected"]), {tokyo})
        self.assertEqual(app.modes.item(app.mode_id(), "values")[7], "未核验")
        self.assertEqual(test_workbench.snapshot(self.root), before)

    def multi(self, wide=False, capture=lambda *args: None):
        root, app, idle = self.start()
        before = test_workbench.snapshot(self.root)
        if wide:
            root.geometry("1120x752")
        app.tabs.select(1)
        idle()
        find(app.lib, "manage_exits").invoke()
        idle()
        manager = root.grab_current()
        self.assertTrue(manager.drop.instate(["disabled"]))
        manager.table.selection_set("HOME")
        idle()
        manager.edit.invoke()
        idle()
        win = root.grab_current()
        field = find(win, "name")
        field.delete(0, "end")
        field.insert(0, "台湾家宽")
        win.accept.invoke()
        idle()
        self.assertEqual(egress.labels(app.p)["HOME"], "台湾家宽")

        def add(name):
            manager.name.set(name)
            manager.new.invoke()
            idle()
            tag = manager.selected()
            self.assertEqual(egress.labels(app.p)[tag], name)
            return tag

        jp = add("日本")
        us = add("美国")
        spare = add("美国备用")
        self.assertFalse(manager.drop.instate(["disabled"]))
        manager.drop.invoke()
        idle()
        root.grab_current().accept.invoke()
        idle()
        self.assertNotIn(spare, egress.labels(app.p))
        manager.accept.invoke()
        idle()

        app.draft.rename_set("日常分流")
        p = deepcopy(app.p)
        for index, tag in enumerate(("HOME", "LC", jp, us), 1):
            editor.edit_rule(p, test_workbench.site(chr(96 + index) + ".example.org", tag), index=index - 1)
            label = egress.labels(p)[tag]
            for i in (1, 5 if tag == "LC" else 3):
                if tag == jp and i != 1:
                    continue
                profile = test_modes.profile(i)
                alias = label + (" · TCP" if i == 1 else " · 日常")
                nodes.put(
                    p, nodes.candidate(nodes.from_profile(profile, self.app), tag, alias), confirmed=True
                )
        app.commit(p, "已准备合成节点")
        idle()
        manager = app.manage_exits()
        manager.table.selection_set(jp)
        manager.name.set("日本备用")
        idle()
        self.assertTrue(manager.drop.instate(["disabled"]))
        self.assertIn("第 3 条", manager.details.get("1.0", "end"))
        capture(manager, "manager")
        manager.accept.invoke()
        app.guide()
        idle()
        self.assertEqual(app.stage, 4)

        win = app.mode("new")
        idle()
        self.assertEqual(set(win.picks), {"LC", "HOME", jp, us})
        win.name.set("日常")
        for tag, selector in win.picks.items():
            if tag != jp:
                selector.set(next(name for name in selector["values"] if "日常" in name))
        idle()
        self.assertEqual(len(win.chosen()), 4)
        for selector in win.picks.values():
            self.assertTrue(selector.winfo_viewable())
            bottom = selector.winfo_rooty() + selector.winfo_height() - win.canvas.winfo_rooty()
            self.assertLessEqual(bottom, win.canvas.winfo_height())
        capture(win, "daily")
        win.accept.invoke()
        idle()
        daily = app.mode_id()
        self.assertEqual(len(app.p["modes"]), 1)
        day = app.p["modes"][daily]
        self.assertEqual(
            [app.p["nodes"][day["selected"][key]]["kind"] for key in ("HOME", "LC", jp, us)],
            ["HY2", "HY2-hop", "VLESS", "HY2"],
        )

        win = app.mode("copy")
        win.name.set("TCP 备用")
        win.vless.invoke()
        idle()
        self.assertEqual(len(win.chosen()), 4)
        self.assertTrue(all(app.p["nodes"][i]["kind"] == "VLESS" for i in win.chosen().values()))
        capture(win, "backup")
        win.accept.invoke()
        idle()
        backup = app.mode_id()
        self.assertEqual(app.p["modes"][backup]["rule_set"], day["rule_set"])
        self.assertEqual(len(app.draft.project["rule_sets"]), 1)
        self.assertEqual(app.p["modes"][daily], day)
        self.assertEqual(len(app.modes.get_children()), 2)
        self.assertEqual(app.modes.item(backup, "values")[7], "未核验")
        capture(root, "dashboard")
        app.info_btn.invoke()
        idle()
        info = root.grab_current()
        report = info.contents.get("1.0", "end")
        for node in app.p["modes"][backup]["selected"].values():
            self.assertIn(app.p["nodes"][node]["alias"], report)
        capture(info, "details")
        info.accept.invoke()
        idle()

        win = app.mode("edit")
        win.picks[jp].current(0)
        idle()
        self.assertIn("日本", win.notice.value)
        self.assertEqual(win.accept["text"], "保留草稿")
        capture(win, "missing")
        win.accept.invoke()
        idle()
        self.assertNotIn(jp, app.p["modes"][backup]["selected"])
        self.assertIn("日本", app.instructions.get())
        self.assertIn("第 3 条", app.instructions.get())
        self.assertEqual(app.p["modes"][daily], day)
        snapshot = test_workbench.snapshot(self.folder)
        win = app.mode("edit")
        self.assertNotIn(jp, win.chosen())
        win.vless.invoke()
        self.assertIn(jp, win.chosen())
        win.actions.children["cancel"].invoke()
        idle()
        self.assertEqual(test_workbench.snapshot(self.folder), snapshot)
        self.assertEqual(test_workbench.snapshot(self.root), before)
        return root, app, idle

    def test_manage_compose_copy_cancel_940(self):
        self.multi()

    def test_manage_compose_copy_cancel_wide(self):
        self.multi(True)

    def test_all_vless_does_not_guess_between_profiles_or_keep_a_wrong_protocol(self):
        root, app, idle = self.start()
        p = deepcopy(app.p)
        editor.edit_rule(p, test_workbench.site("a.example.org", "HOME"))
        for tag, n, alias in (("LC", 1, "甲"), ("LC", 2, "乙"), ("HOME", 3, "丙")):
            node = nodes.from_profile(test_modes.profile(n), self.app)
            nodes.put(p, nodes.candidate(node, tag, alias), confirmed=True)
        app.commit(p, "示例")
        app.guide()
        idle()
        win = app.mode("new")
        idle()
        self.assertEqual(set(win.chosen()), {"HOME"})
        win.vless.invoke()
        idle()
        self.assertFalse(win.chosen())
        self.assertEqual(win.status["LC"]["text"], "请选择 VLESS")
        self.assertEqual(win.status["HOME"]["text"], "无 VLESS")
        self.assertEqual(win.accept["text"], "保留草稿")
        win.picks["LC"].current(2)
        chosen = win.chosen()
        win.vless.invoke()
        idle()
        self.assertEqual(win.chosen(), chosen)
        win.destroy()

    def test_many_mappings_scroll_to_keyboard_focus(self):
        root, app, idle = self.start()
        p = deepcopy(app.p)
        for index in range(12):
            tag = egress.add(p, f"区域 {index + 1}")
            editor.edit_rule(p, test_workbench.site(f"{index}.example.org", tag))
        app.commit(p, "测试")
        win = app.mode("new")
        idle()
        self.assertEqual(len(win.picks), 13)
        self.assertTrue(win.scroll.winfo_viewable())
        last = list(win.picks.values())[-1]
        for item in (last, win.picks["LC"]):
            item.focus_force()
            idle()
            top = item.winfo_rooty() - win.canvas.winfo_rooty()
            self.assertGreaterEqual(top, 0)
            self.assertLessEqual(top + item.winfo_height(), win.canvas.winfo_height())
        win.destroy()
