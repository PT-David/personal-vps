"""Issue 19. Source drift and independent, local-only deletion with synthetic records."""

import sqlite3
import unittest
from contextlib import closing
from copy import deepcopy
from unittest.mock import patch

import editor
import egress
import nodes
import policy
import publish
import sources
import test_modes
import test_publication as fx
import test_workbench
import verification_ui
import verify_windows as verify
from common import Refused, atomic, decode, packed
from test_workbench import snapshot


class Adapter(unittest.TestCase):
    def setUp(self):
        self.app = dict(CoreBasicItem={}, HysteriaItem=dict(UpMbps=100, DownMbps=100))

    def test_hysteria_only_ignores_inactive_grpc_xhttp_modes(self):
        row = test_modes.profile(3)
        old = nodes.from_profile(row, self.app)
        for residual in (
            dict(GrpcMode="multi"),
            dict(XhttpMode="auto"),
            dict(GrpcMode="gun", XhttpMode="stream-up"),
        ):
            value = dict(row, TransportExtra=packed(residual))
            self.assertEqual(nodes.from_profile(value, self.app), old)
            self.assertRaises(Refused, nodes.from_profile, dict(value, CertSha=""), self.app)
            self.assertRaises(Refused, nodes.from_profile, dict(value, AllowInsecure="true"), self.app)
            self.assertRaises(Refused, nodes.from_profile, dict(value, ConfigVersion=5), self.app)
            self.assertRaises(Refused, nodes.from_profile, dict(value, CoreType=1), self.app)
            self.assertRaises(
                Refused,
                nodes.from_profile,
                dict(test_modes.profile(1), TransportExtra=packed(residual)),
                self.app,
            )
        for malformed in (False, 0, "false", "0", "[]", "null"):
            self.assertRaisesRegex(
                Refused, "TransportExtra", nodes.from_profile, dict(row, TransportExtra=malformed), self.app
            )
        for value in (0, False, "unknown", "none"):
            with self.assertRaisesRegex(Refused, "TransportExtra"):
                nodes.from_profile(
                    dict(row, TransportExtra=packed({"Unsupported": value, "XhttpMode": "auto"})), self.app
                )
        self.assertRaisesRegex(
            Refused, "Network", nodes.from_profile, dict(row, Network="unknown"), self.app
        )

    def test_inheritance_per_direction_and_final_override(self):
        row = dict(test_modes.profile(4), Finalmask="")
        for override, expected in [
            ({}, ("100mbps", "100mbps")),
            (dict(UpMbps=0, DownMbps=0), (None, None)),
            (dict(UpMbps=60, DownMbps=30), ("60mbps", "30mbps")),
            (dict(UpMbps=0, DownMbps=-1), (None, "100mbps")),
            (dict(UpMbps=-1, DownMbps=40), ("100mbps", "40mbps")),
        ]:
            src = dict(row, ProtoExtra=packed(override))
            ob = nodes.from_profile(src, self.app)
            q = ob["streamSettings"]["finalmask"]["quicParams"]
            self.assertEqual((q.get("brutalUp"), q.get("brutalDown")), expected)
            self.assertEqual(q["congestion"], "brutal" if any(expected) else "bbr")
            src["Finalmask"] = packed(dict(quicParams=dict(congestion="reno")))
            self.assertEqual(
                nodes.from_profile(src, self.app)["streamSettings"]["finalmask"], decode(src["Finalmask"])
            )


@unittest.skipUnless(test_modes.CORE, "verified core required")
class Drift(unittest.TestCase):
    setUp = fx.Publication.setUp
    add_nodes = fx.Publication.add_nodes
    bind = fx.Publication.bind
    open_gui = fx.Publication.open_gui
    edit = fx.Publication.edit
    listener = test_workbench.Workbench.listener
    activate = test_workbench.Workbench.activate

    def source(self, key, **fields):
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            for name, value in fields.items():
                assert name in (
                    "Port",
                    "Password",
                    "Finalmask",
                    "ProtoExtra",
                    "TransportExtra",
                    "Network",
                    "CertSha",
                )
                db.execute("UPDATE ProfileItem SET " + name + "=? WHERE IndexId=?", (value, str(key)))
            db.commit()

    def report(self):
        with (
            patch("verify_windows.listener", return_value=self.listener()),
            patch("verify_windows.query", side_effect=AssertionError),
        ):
            report, _, local = verify.inspect_desktop(self.folder, self.p["location"])
        return dict(zip(sorted(self.d.saved["modes"]), report["modes"])), local

    def test_unrelated_source_does_not_change_active_verdict(self):
        self.activate(self.hy)
        self.assertTrue(self.report()[0][self.hy]["loaded"])
        self.source(1, Port=6550)
        mask = decode(sources.profiles(self.root, ["5"])["5"]["Finalmask"])
        mask["udp"][0]["settings"]["interval"] = 22
        self.source(5, Finalmask=packed(mask))
        before = snapshot(self.root.parent)
        rows, local = self.report()
        self.assertEqual(rows[self.hy]["code"], "ready")
        self.assertTrue(rows[self.hy]["loaded"])
        self.assertEqual(rows[self.av]["code"], "other")
        self.assertEqual(sorted(len(a["modes"]) for a in local["changes"]), [1, 2])
        self.assertEqual({v for a in local["changes"] for v in a["categories"]}, {"入口端口", "跳跃间隔"})
        with patch("verify_windows.listener", return_value=self.listener()):
            self.assertEqual(verify.inspect_mode(self.folder, self.hy)["code"], "ready")
            verify.running(self.folder, self.hy)
        self.assertEqual(before, snapshot(self.root.parent))
        self.activate(self.av)
        rows, _ = self.report()
        self.assertTrue(rows[self.av]["loaded"])
        self.assertEqual(rows[self.av]["code"], "source")
        self.assertTrue(rows[self.bv]["sourceChanged"])
        with patch("verify_windows.listener", return_value=self.listener()):
            self.assertRaises(Refused, verify.running, self.folder, self.av)
        self.app["CoreBasicItem"]["EnableFragment"] = True
        atomic(self.root / "guiConfigs/guiNConfig.json", self.app)
        self.assertFalse(self.report()[0][self.av]["loaded"])

    def pending_removal(self):
        d = self.d
        unused = d.add_set("测试", copy=True)
        d.publish(d.plan({unused}), [], True)
        d.select(unused)
        d.drop_set()
        p = deepcopy(d.p)
        egress.add(p, "备用城市")
        d.change(p)
        self.source(1, Port=30110)
        return unused, editor.Draft(self.folder)

    def test_unreferenced_removal_is_independent_of_source_drift(self):
        self.activate(self.hy)
        unused, d = self.pending_removal()
        before = snapshot(self.root)
        records = publish.managed(self.folder)
        old, _, manifest = publish.current(self.folder)
        original = snapshot(old)
        plan = d.plan({unused}, False)
        self.assertTrue(plan["local_deletion"])
        self.assertEqual(plan["eligible"], [])
        self.assertEqual(plan["changed"], [])
        d.publish(plan, [], True)
        new = editor.Draft(self.folder)
        self.assertNotIn(unused, new.saved["rule_sets"])
        self.assertNotIn("exits", new.saved)
        self.assertIn("备用城市", new.project["exits"].values())
        self.assertEqual(new.pending(), (set(), True))
        self.assertEqual(old.name, publish.state(self.folder)["previous"])
        self.assertEqual(snapshot(old), original)
        self.assertEqual(publish.current(self.folder)[2]["files"], manifest["files"])
        self.assertEqual(publish.managed(self.folder), records)
        self.assertEqual(snapshot(self.root), before)
        self.assertRaises(Refused, new.plan, set(), True)
        new.discard()
        publish.rollback(self.folder)
        self.assertIn(unused, editor.Draft(self.folder).saved["rule_sets"])
        self.assertEqual(snapshot(self.root), before)

    def test_pure_deletion_preserves_unwritten_copies_other_draft_and_undo(self):
        d = self.d
        unused = d.add_set("测试", copy=True)
        d.publish(d.plan({unused}), [], True)
        self.edit(d, self.a, "tracked.example.org", "HOME")
        d.publish(d.plan({self.a}), [self.hy], True)
        deferred = self.first - {self.hy}
        self.assertEqual(set(d.plan()["outstanding"]), deferred)
        d.select(unused)
        d.drop_set()
        self.edit(d, self.b, "pending.example.org", "block")
        pending = deepcopy(d.project["rule_sets"][self.b])
        self.source(1, Port=31113)
        before = snapshot(self.root)
        records = publish.managed(self.folder)
        plan = d.plan({unused}, False)
        self.assertTrue(plan["local_deletion"])
        self.assertEqual(plan["eligible"], [])
        self.assertEqual(set(plan["outstanding"]), deferred)
        d.publish(plan, [], True)
        reopened = editor.Draft(self.folder)
        self.assertNotIn(unused, reopened.saved["rule_sets"])
        self.assertEqual(reopened.project["rule_sets"][self.b], pending)
        self.assertEqual(reopened.pending(), ({self.b}, False))
        reopened.select(self.b)
        reopened.undo()
        self.assertFalse(reopened.dirty)
        self.assertNotIn(unused, reopened.project["rule_sets"])
        self.assertEqual(publish.managed(self.folder), records)
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(
            {k for k, v in publish.scan(self.folder).items() if v["status"] == "outdated"}, deferred
        )

    def bandwidth(self):
        self.app["HysteriaItem"].update(UpMbps=100, DownMbps=100)
        atomic(self.root / "guiConfigs/guiNConfig.json", self.app)
        self.source(
            3,
            Finalmask="",
            ProtoExtra=packed(dict(UpMbps=-1, DownMbps=-1)),
            TransportExtra=packed(dict(GrpcMode="multi", XhttpMode="auto")),
        )
        self.source(4, Finalmask="", ProtoExtra=packed(dict(UpMbps=35, DownMbps=0)))
        self.source(5, ProtoExtra=packed(dict(UpMbps=-1, DownMbps=-1)))
        p = deepcopy(self.d.p)
        for key in ("3", "4"):
            old = next(i for i, n in p["nodes"].items() if n["source"] == key)
            ob = nodes.from_profile(sources.profiles(self.root, [key])[key], self.app)
            entry = nodes.candidate(ob, p["nodes"][old]["exit"], "日常固定 " + key, key)
            nodes.put(p, entry, old, True)
        self.d.change(p)
        self.d.publish(self.d.plan(set(), True), [self.hy], True)
        self.activate(self.hy)
        self.app["HysteriaItem"].update(UpMbps=0, DownMbps=0)
        atomic(self.root / "guiConfigs/guiNConfig.json", self.app)

    def test_bandwidth_change_review_no_implicit_trust_single_publication(self):
        self.bandwidth()
        before = snapshot(self.root.parent)
        copies = {mid: path.read_bytes() for mid, path in self.copies.items()}
        db = sources.database(self.root).read_bytes()
        with (
            patch("verify_windows.listener", return_value=self.listener()),
            patch("verify_windows.query", side_effect=AssertionError),
        ):
            root, app, idle = self.open_gui()
            root.geometry("940x630")
            app.paint_home(self.hy)
            app.check.invoke()
            idle()
            self.assertEqual(app.codes[self.hy], "source")
            self.assertTrue(app.source_link.winfo_viewable())
            self.assertTrue(app.source_link.winfo_width() > 80)
            app.source_link.invoke()
            idle()
            win = root.grab_current()
            self.assertEqual(len(win.table.get_children()), 1)
            self.assertIn("日常固定 3", win.detail.cget("text"))
            self.assertIn("继承全局", win.detail.cget("text"))
            self.assertIn("拥塞控制", win.detail.cget("text"))
            self.assertNotRegex(win.detail.cget("text"), "入口|身份|端口|认证")
            exported = packed(verification_ui.redacted(app))
            self.assertIn("拥塞控制", exported)
            self.assertNotIn("日常固定", exported)
            win.accept.invoke()
            idle()
            root.grab_current().destroy()
            idle()
            self.assertEqual(before, snapshot(self.root.parent))
            win.accept.invoke()
            root.grab_current().accept.invoke()
            idle()
            self.assertEqual(
                before.get(self.root.relative_to(self.root.parent) / "guiConfigs/guiNDB.db"), db
            )
            self.assertTrue(app.draft.dirty)
            self.assertEqual(copies, {mid: path.read_bytes() for mid, path in self.copies.items()})
            plan = app.draft.plan(set(), True)
            self.assertEqual(plan["changed"], [self.hy])
            self.assertEqual(plan["eligible"], [self.hy])
            app.draft.publish(plan, [self.hy], True)
            self.assertEqual([k for k, v in copies.items() if self.copies[k].read_bytes() != v], [self.hy])
            self.assertEqual(verify.inspect_mode(self.folder, self.hy)["code"], "reload")
            self.activate(self.hy)
            self.assertEqual(verify.inspect_mode(self.folder, self.hy)["code"], "ready")
            self.assertEqual(db, sources.database(self.root).read_bytes())

    def test_identity_not_accepted_and_missing_source_does_not_hide_other_nodes(self):
        self.activate(self.av)
        self.source(3, Password="new-synthetic-credential")
        self.source(4, Network="unsupported")
        self.source(5, CertSha="")
        self.source(6, TransportExtra=packed({"Other": False}))
        before = snapshot(self.root.parent)
        rows, local = self.report()
        self.assertEqual(rows[self.av]["code"], "ready")
        self.assertEqual(len(local["changes"]), 4)
        data = packed(local["changes"])
        self.assertIn("认证或证书", data)
        self.assertIn("传输字段未适配", data)
        self.assertIn("Network", data)
        self.assertIn("TransportExtra", data)
        self.assertNotIn("unsupported", data)
        self.assertNotIn("Other", data)
        self.assertNotIn("credential", data)
        self.assertRaises(Refused, self.d.plan)
        self.assertEqual(before, snapshot(self.root.parent))

    def test_long_shared_source_keeps_table_visible_and_full_confirmation_scrollable(self):
        project = deepcopy(self.d.p)
        for i in range(22):
            last = "同一出口的长名称测试组合" * 3 + str(i)
            policy.put_mode(project, last, project["modes"][self.av]["selected"], rule_set=self.a)
        self.d.change(project)
        self.source(1, Port=33411)
        before = snapshot(self.root.parent)
        root, app, idle = self.open_gui()
        app.source_link.invoke()
        idle()
        win = root.grab_current()
        win.geometry("760x390")
        idle()
        self.assertGreater(win.table.winfo_height(), 70)
        more = win.actions.children["source_details"]
        self.assertTrue(more.winfo_viewable())
        more.invoke()
        idle()
        detail = root.grab_current()
        self.assertIn(last, detail.contents.get("1.0", "end"))
        detail.destroy()
        win.accept.invoke()
        idle()
        confirm = root.grab_current()
        box = confirm.contents
        # Tk computes wrapped line heights lazily. Exercise the actual visible
        # text at each end instead of trusting its initial estimated fraction.
        box.count("1.0", "end", "update", "ypixels")
        self.assertIsNotNone(box.bbox("1.0"))
        self.assertIsNone(box.bbox("end-1c"))
        self.assertIn(last, box.get("1.0", "end"))
        self.assertIn("入口端口", box.get("1.0", "end"))
        self.assertIn("独立核实", confirm.reminder.cget("text"))
        box.see("end-1c")
        idle()
        self.assertIsNotNone(box.bbox("end-1c"))
        self.assertGreater(box.yview()[0], 0)
        self.assertTrue(confirm.reminder.winfo_viewable())
        self.assertTrue(confirm.accept.winfo_viewable())
        box.see("1.0")
        idle()
        self.assertIsNotNone(box.bbox("1.0"))
        self.assertLess(box.yview()[1], 1)
        confirm.destroy()
        win.destroy()
        idle()
        self.assertEqual(before, snapshot(self.root.parent))

    def test_local_deletion_transient_failure_and_interruption(self):
        unused, d = self.pending_removal()
        before = snapshot(self.root)
        control = [self.folder / k for k in ("current.json", "managed.json", "draft.json")]
        old = [k.read_bytes() for k in control]
        plan = d.plan({unused}, False)

        def stop_on_pointer(path, data):
            atomic(path, data)
            if path.name == "current.json" and data["active"] != d.base:
                raise RuntimeError()

        with patch("publish.atomic", side_effect=stop_on_pointer):
            self.assertRaises(Refused, d.publish, plan, [], True)
        self.assertEqual(old, [k.read_bytes() for k in control])
        self.assertEqual(before, snapshot(self.root))

        class PowerCut(BaseException):
            pass

        def interrupt(path, data):
            atomic(path, data)
            if path.name == "draft.json":
                raise PowerCut()

        with patch("publish.atomic", side_effect=interrupt):
            self.assertRaises(PowerCut, d.publish, plan, [], True)
        self.assertTrue((self.folder / "pending.json").exists())
        publish.recover(self.folder, True)
        self.assertEqual(old, [k.read_bytes() for k in control])
        self.assertEqual(before, snapshot(self.root))
        self.edit(d, self.b, "draft.example.org", "block")
        self.assertRaises(Refused, d.publish, plan, [], True)

    def test_complete_removal_in_ui_without_reviewing_copies(self):
        unused, d = self.pending_removal()
        original = snapshot(self.root)
        root, app, idle = self.open_gui()
        app.primary.invoke()
        idle()
        win = root.grab_current()
        self.assertEqual(win.winfo_name(), "scope")
        group = win.nametowidget(
            next(
                str(w)
                for f in win.body.winfo_children()
                for w in f.winfo_children()
                if w.winfo_name() == "groups"
            )
        )
        self.assertIn("待完成删除", str(group.item(unused, "values")))
        group.focus_force()
        group.focus(unused)
        idle()
        group.event_generate("<space>")
        idle()
        self.assertEqual(win.chosen, {unused})
        win.accept.invoke()
        idle()
        self.assertEqual(root.grab_current().winfo_name(), "confirm")
        root.grab_current().accept.invoke()
        idle()
        self.assertNotIn(unused, app.draft.saved["rule_sets"])
        self.assertTrue(app.draft.dirty)
        self.assertIn("已完成本地删除", app.status.get())
        self.assertEqual(original, snapshot(self.root))

    def test_auto_recheck_preserves_the_local_deletion_receipt(self):
        unused, _ = self.pending_removal()
        self.activate(self.hy)
        root, app, idle = self.open_gui()
        snapshot_before = snapshot(self.root)
        with patch("verify_windows.listener", return_value=self.listener()):
            app.paint_home(self.hy)
            app.check.invoke()
            idle()
            self.assertEqual(app.codes[self.hy], "ready")
            app.preview_scope({unused}, False)
            idle()
            self.assertEqual(root.grab_current().winfo_name(), "confirm")
            root.grab_current().accept.invoke()
            idle()
            self.assertEqual(app.codes[self.hy], "ready")
            self.assertNotIn(unused, editor.Draft(self.folder).saved["rule_sets"])
            self.assertEqual(app.draft.pending(), (set(), True))
            self.assertIn("已完成本地删除", app.status.get())
            self.assertIn("其他未发布的草稿仍保留", app.status.get())
            self.assertEqual(snapshot_before, snapshot(self.root))
            app.check.invoke()
            idle()
            self.assertNotIn("已完成本地删除", app.status.get())

    def test_deletion_receipt_keeps_the_active_source_warning(self):
        unused, _ = self.pending_removal()
        self.activate(self.hy)
        self.source(3, Port=53111)
        root, app, idle = self.open_gui()
        before = snapshot(self.root)
        with patch("verify_windows.listener", return_value=self.listener()):
            app.paint_home(self.hy)
            app.check.invoke()
            idle()
            self.assertEqual(app.codes[self.hy], "source")
            app.preview_scope({unused}, False)
            idle()
            root.grab_current().accept.invoke()
            idle()
            self.assertEqual(app.codes[self.hy], "source")
            self.assertIn("已完成本地删除", app.status.get())
            self.assertIn("源节点有变化", app.status.get())
            self.assertNotIn(unused, app.draft.saved["rule_sets"])
            self.assertEqual(before, snapshot(self.root))

    def original_rules(self):
        data = [
            dict(test_workbench.site("news.example.org", "香港日常"), remarks="资讯"),
            dict(test_workbench.site("public.example.org", "proxy"), remarks="普通代理"),
            dict(test_workbench.site("docs.example.org", "香港日常"), remarks="文档"),
            test_workbench.site("local.example.org", "direct"),
            test_workbench.site("deny.example.org", "block"),
        ]
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            db.execute(
                "UPDATE RoutingItem SET Remarks=?,RuleSet=?,RuleNum=? WHERE Id='base'",
                ("示例业务", packed(data), len(data)),
            )
            db.commit()
        return data

    def test_grouped_import_default_suggestion_and_replace_confirmation(self):
        data = self.original_rules()
        root, app, idle = self.open_gui()
        app.book.choose(self.b, self.bv)
        old = deepcopy(app.p)
        old["default"] = "HOME"
        app.commit(old, "保留默认出口")
        idle()
        old = deepcopy(app.p)
        before = snapshot(self.root.parent)
        app.book.import_rules()
        idle()
        original = app.book.importer
        self.assertEqual(original.groups["香港日常"], [0, 2])
        self.assertEqual(len(original.tree.get_children()), 4)
        self.assertFalse(original.mapping)
        self.assertFalse(original.suggested("香港日常"))
        self.assertTrue(original.accept.instate(["disabled"]))
        self.assertIn("proxy", original.info.get())
        self.assertIn("社交 VLESS", original.info.get())
        original.target.set(original.exits["HOME"])
        original.map_button.invoke()
        idle()
        self.assertTrue(original.accept.instate(["!disabled"]), original.msg.get())
        self.assertEqual(original.tree.item("0", "values")[0:2], ("2 条", "第 1、3 条"))
        self.assertIn("样例 2", original.tree.item("0", "values")[4])
        self.assertIn("样例 1", original.tree.item("1", "values")[4])
        self.assertEqual(original.mapping, {"香港日常": "HOME"})
        original.show_rows.invoke()
        idle()
        self.assertEqual(root.grab_current().winfo_name(), "originals")
        root.grab_current().accept.invoke()
        original.accept.invoke()
        idle()
        self.assertEqual(root.grab_current().winfo_name(), "confirm")
        root.grab_current().destroy()
        idle()
        self.assertEqual(snapshot(self.root.parent), before)
        self.assertEqual(app.p, old)
        original.accept.invoke()
        root.grab_current().accept.invoke()
        idle()
        self.assertEqual(app.p["default"], "HOME")
        self.assertEqual(
            [r["outboundTag"] for r in app.p["rules"]], ["HOME", "LC", "HOME", "direct", "block"]
        )
        self.assertEqual(sources.routes(self.root, "base")[0], data)
        app.book.import_rules()
        idle()
        again = app.book.importer
        self.assertEqual(again.suggested("香港日常"), "HOME")
        self.assertFalse(again.mapping)
        self.assertTrue(again.accept.instate(["disabled"]))
        self.assertIn("需确认", again.map_hint.get())
        again.dialog.destroy()
        app.undo()
        idle()
        self.assertEqual(app.p, old)
        self.assertEqual(
            snapshot(self.root),
            {k.relative_to(self.root.name): v for k, v in before.items() if k.parts[0] == self.root.name},
        )

    def test_mapping_alias_or_conflicting_history_never_grants_a_destination(self):
        self.original_rules()
        root, app, idle = self.open_gui()
        app.book.choose(self.a, self.av)
        p = deepcopy(app.p)
        for i, tag in enumerate(("LC", "HOME")):
            rid = editor.edit_rule(p, test_workbench.site(f"old{i}.example.org", tag))
            p["origins"][rid].update(source_id="base", original="香港日常", mapped=tag)
        app.commit(p, "不同历史")
        idle()
        app.book.import_rules()
        idle()
        original = app.book.importer
        self.assertIsNone(original.suggested("香港日常"))
        self.assertFalse(original.target.get())
        self.assertFalse(original.mapping)
        original.target.set(original.exits["LC"])
        original.assign_tag()
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            db.execute(
                "UPDATE RoutingItem SET RuleSet=?, RuleNum=? WHERE Id='base'",
                (packed(self.rows), len(self.rows)),
            )
            db.commit()
        with self.assertRaisesRegex(Refused, "原规则已改变"):
            original.done()
        self.assertEqual(app.p["rules"], p["rules"])

    def add_fixture(self):
        item = dict(
            test_modes.profile(4),
            IndexId="7",
            Remarks="测试 · 固定 HY2",
            Port=13370,
            TransportExtra=packed(dict(GrpcMode="multi", XhttpMode="auto")),
        )
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            db.execute(
                "INSERT INTO ProfileItem VALUES (" + ",".join("?" * len(item)) + ")", tuple(item.values())
            )
            db.commit()

    def test_picker_keeps_explicit_empty_group_on_cancel_or_failure_then_imports_and_refreshes(self):
        self.add_fixture()
        root, app, idle = self.open_gui()
        count = len(app.p["nodes"])
        self.source(7, TransportExtra=packed(dict(GrpcMode="gun", Unsupported=False)))
        original = snapshot(self.root)
        app.node_picker()
        picker = app.extra_picker
        picker.tree.selection_set("7")
        idle()
        picker.new_exit()
        idle()
        win = root.grab_current()
        field = next(
            w
            for container in win.body.winfo_children()
            for w in container.winfo_children()
            if w.winfo_name() == "name"
        )
        field.insert(0, "新出口")
        win.accept.invoke()
        idle()
        tag = picker.groups["7"]
        self.assertIn(tag, picker.new_groups)
        self.assertEqual(len(app.p["nodes"]), count)
        self.assertIn("空出口", app.status.get())
        with self.assertRaisesRegex(Refused, "TransportExtra.*保留在草稿"):
            picker.done()
        picker.dialog.destroy()
        idle()
        self.assertEqual(len(app.p["nodes"]), count)
        self.assertEqual(editor.Draft(self.folder).p["exits"][tag], "新出口")
        self.assertEqual(snapshot(self.root), original)
        for invalid in ("{", "[]", '{"GrpcMode": false}', '{"Path":"hidden","Path":"other"}'):
            self.source(7, TransportExtra=invalid)
            app.node_picker()
            picker = app.extra_picker
            picker.tree.selection_set("7")
            picker.assign_group(tag)
            with self.assertRaisesRegex(Refused, "TransportExtra.*原草稿未改动") as err:
                picker.done()
            self.assertNotIn("hidden", str(err.exception))
            picker.dialog.destroy()
            idle()
            self.assertEqual(len(app.p["nodes"]), count)
        self.source(7, TransportExtra=packed(dict(GrpcMode="multi", XhttpMode="auto")))
        original = snapshot(self.root)
        app.node_picker()
        picker = app.extra_picker
        picker.tree.selection_set("7")
        picker.assign_group(tag)
        picker.accept.invoke()
        idle()
        self.assertEqual(len(app.p["nodes"]), count + 1)
        (nid,) = [k for k, n in app.p["nodes"].items() if n["source"] == "7"]
        self.assertEqual(app.p["nodes"][nid]["exit"], tag)
        self.assertFalse(nodes.audit(app.draft.project))
        app.refresh_nodes([(nid, "7")])
        self.assertIn("未改变", app.status.get())
        self.assertEqual(snapshot(self.root), original)
        self.source(7, TransportExtra=packed(dict(GrpcMode="multi", Host="hidden.example.org")))
        with self.assertRaisesRegex(Refused, "TransportExtra.Host"):
            app.refresh_nodes([(nid, "7")])
        self.assertEqual(len(app.p["nodes"]), count + 1)
