"""A disposable app, real generated files, and no external requests."""

import json
import sqlite3
import time
import unittest
import weakref
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from ipaddress import IPv4Address
from unittest.mock import patch

import gui
import policy
import publish
import sources
import test_editor
import test_modes
import verify_windows as verify
from common import Refused, atomic, file_json


@unittest.skipUnless(test_modes.CORE, "requires verified core")
class Validation(unittest.TestCase):
    files = test_editor.Publication.files
    add_nodes = test_modes.Cases.add_nodes

    def setUp(self):
        test_editor.Publication.setUp(self)
        test_modes.idle_sampling(self)
        publish.enroll_many(self.folder, self.choices, True)
        self.p["rules"][:0] = [
            dict(domain=["full:" + d], outboundTag=k, enabled=True, remarks="existing " + k)
            for k, d in policy.TARGETS.items()
        ]
        self.update()
        self.other = next(k for k in self.paths if k != self.vl)
        self.addresses = {"LC": IPv4Address("192.0.2.10"), "HOME": IPv4Address("198.51.100.201")}
        self.calls = []
        self.activate(self.vl)

        def probe(host, port, domain):
            self.assertEqual(port, self.port)
            self.calls.append(domain)
            return self.addresses[next(k for k, d in policy.TARGETS.items() if d == domain)]

        for hook in (
            patch.object(
                verify, "listener", return_value=("127.0.0.1", 77, int((time.time() + 11644473610) * 1e7))
            ),
            patch.object(verify, "reference", side_effect=lambda loc, cfg, tag, **kw: self.addresses[tag]),
            patch.object(verify, "query", side_effect=probe),
        ):
            hook.start()
            self.addCleanup(hook.stop)

    def update(self, mids=None):
        diff = publish.plan(self.p, self.folder)
        publish.update(self.p, self.folder, diff, diff["eligible"] if mids is None else mids, True)

    def activate(self, mid, live=True):
        self.app["IndexId"] = self.choices[mid] if mid else "1"
        atomic(self.root / "guiConfigs/guiNConfig.json", self.app)
        if live:
            atomic(sources.live_path(self.root), file_json(self.paths[mid]) if mid else self.live)

    def test_wrong_mode_cannot_borrow_reference_in_same_project(self):
        ref = verify.establish(self.folder, self.vl)
        self.activate(self.other)
        with self.assertRaisesRegex(Refused, "组合"):
            verify.compare(self.folder, self.other, ref)
        self.assertFalse(self.calls)

    def test_mismatch_blocked_before_network_even_if_alias_spoofed(self):
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            db.execute("UPDATE ProfileItem SET Remarks=?", ("智能 VLESS",))
            db.commit()
        self.activate(None)
        ref = verify.establish(self.folder, self.vl)
        for mid, live, code in (
            (None, True, "ordinary"),
            (self.other, True, "other"),
            (self.vl, False, "reload"),
        ):
            self.activate(mid, live)
            self.assertEqual(verify.inspect_mode(self.folder, self.vl)["code"], code)
            self.assertRaises(Refused, verify.compare, self.folder, self.vl, ref)
            self.assertEqual(self.calls, [])
        self.activate(self.vl)
        with patch.object(verify, "listener", side_effect=PermissionError("private")):
            self.assertEqual(verify.inspect_mode(self.folder, self.vl)["code"], "process")
            self.assertRaises(Refused, verify.compare, self.folder, self.vl, ref)
        self.assertFalse(self.calls)
        self.p["rules"][-1]["domain"] = ["full:changed.example"]
        self.update([])
        self.assertEqual(verify.inspect_mode(self.folder, self.vl)["code"], "outdated")
        self.assertRaises(
            Refused, verify.compare, self.folder, self.vl, verify.establish(self.folder, self.vl)
        )
        self.assertFalse(self.calls)

    def test_expired_and_republished_identical_version_cannot_compare(self):
        ref = verify.establish(self.folder, self.vl)
        self.assertRaisesRegex(
            Refused,
            "30 分钟",
            verify.compare,
            self.folder,
            self.vl,
            replace(ref, created=ref.created - 1801),
        )
        self.assertFalse(self.calls)
        original = deepcopy(self.p)
        self.p["rules"][-1]["domain"] = ["full:next.example"]
        self.update()
        self.p = original
        self.update()
        self.activate(self.vl)
        self.assertEqual(publish.current(self.folder)[2]["project"], ref.project)
        self.assertRaisesRegex(Refused, "版本", verify.compare, self.folder, self.vl, ref)
        self.assertFalse(self.calls)

    def test_rule_priority_and_post_request_recheck(self):
        # An unrelated exact rule now passes. Test actual precedence against both stations.
        self.p["rules"].insert(
            0,
            dict(
                self.p["rules"].pop(),
                outboundTag="direct",
                domain=["domain:icanhazip.com", "domain:ipify.org"],
            ),
        )
        self.update()
        self.activate(self.vl)
        blocked = verify.inspect_mode(self.folder, self.vl)
        self.assertFalse(blocked["missing"])
        self.assertFalse(blocked["rules_ok"])
        ref = verify.establish(self.folder, self.vl)
        self.assertRaises(Refused, verify.compare, self.folder, self.vl, ref)
        self.assertFalse(self.calls)
        self.p["rules"].append(self.p["rules"].pop(0))
        self.update()
        self.activate(self.vl)
        ref = verify.establish(self.folder, self.vl)

        def switch(*args):
            self.calls.append(args[-1])
            self.activate(self.other)
            return "a"

        shown = {}
        with patch.object(verify, "query", side_effect=switch):
            self.assertRaises(Refused, verify.compare, self.folder, self.vl, ref, on_ip=shown.__setitem__)
        self.assertEqual(self.calls, [policy.TARGETS["LC"]])
        self.assertEqual(shown, {}, "results lost during a reload must not be shown")

    def test_no_tun_matches_or_mismatch_per_exit(self):
        self.assertFalse(self.app["TunModeItem"]["EnableTun"])
        ref = verify.establish(self.folder, self.vl)
        self.assertEqual(
            verify.compare(self.folder, self.vl, ref), {"LC": "与对照一致", "HOME": "与对照一致"}
        )
        self.addresses["HOME"] = IPv4Address("203.0.113.11")
        self.assertEqual(
            verify.compare(self.folder, self.vl, ref), {"LC": "与对照一致", "HOME": "不一致，需核实"}
        )
        self.assertEqual(self.calls, list(policy.TARGETS.values()) * 2)

    def open_gui(self):
        root = gui.tk.Tk()
        app = gui.App(root, self.folder, auto=False)
        self.addCleanup(app.close)

        def idle():
            end = time.monotonic() + 25
            while time.monotonic() < end:
                root.update()
                if not app.busy:
                    return
                time.sleep(0.02)
            self.fail("UI did not finish")

        app.tabs.select(3)
        app.pick.set("智能 VLESS")
        app.settings_state()
        idle()
        app.network()
        idle()
        win = root.grab_current()
        return root, app, idle, win

    def test_gui_probe_preview_then_reload_before_compare(self):
        rows = self.p["rules"]
        rows[:4] = rows[2:4] + rows[:2]
        self.update()
        self.activate(self.vl)
        copies = self.files()
        root, app, idle, win = self.open_gui()
        previous = deepcopy(app.p)
        ids = previous["rule_ids"][2:4]
        app.book.query.set("hidden-test")
        self.assertFalse(app.book.tree.get_children())
        win.start_btn.invoke()
        idle()
        ref = app.reference
        self.assertEqual(win.state_info["code"], "ready")
        self.assertIsNotNone(ref)
        self.assertTrue(win.accept.instate(["disabled"]))
        self.assertIn("第 3 条", win.rules.get())
        self.assertIn("第 4 条", win.rules.get())
        self.assertIn("预览修复", win.rule_btn.cget("text"))
        win.accept.invoke()
        win.rule_btn.invoke()
        idle()
        preview = root.grab_current()
        self.assertIsNot(preview, win)
        preview.actions.children["cancel"].invoke()
        idle()
        self.assertIs(root.grab_current(), win)
        self.assertIs(app.reference, ref)
        self.assertEqual(app.p, previous)
        self.assertFalse(app.draft.dirty)
        self.assertEqual(app.book.query.get(), "hidden-test")
        win.rule_btn.invoke()
        root.grab_current().actions.children["locate"].invoke()
        idle()
        self.assertEqual(app.tabs.index("current"), 2)
        self.assertEqual(app.book.query.get(), "")
        # Locating the conflict must include the earlier blocking row, too.
        conflicts = {previous["rule_ids"][n - 1] for n, _ in win.state_info["conflicts"].values()}
        self.assertTrue(conflicts)
        self.assertEqual(set(app.book.tree.selection()), set(ids) | conflicts)
        self.assertFalse(app.draft.dirty)
        self.assertIs(app.reference, ref)
        for undo in (True, False):
            app.book.query.set("hidden-test")
            app.network()
            idle()
            root.grab_current().rule_btn.invoke()
            root.grab_current().accept.invoke()
            idle()
            self.assertTrue(app.draft.dirty)
            self.assertIsNone(app.reference)
            self.assertFalse(app.validation)
            self.assertEqual(app.p["rule_ids"][:2], ids)
            self.assertEqual(set(app.book.tree.selection()), set(ids))
            self.assertEqual(app.p["origins"], previous["origins"])
            self.assertEqual(self.files(), copies)
            self.assertFalse(self.calls)
            if undo:
                app.book.undo()
                idle()
                self.assertEqual(app.p, previous)
        app.generate()
        idle()
        root.grab_current().accept.invoke()
        idle()
        self.assertFalse(app.draft.dirty)
        self.assertNotEqual(self.files(), copies)
        self.assertEqual(verify.inspect_mode(self.folder, self.vl)["code"], "reload")
        self.assertRaises(Refused, verify.compare, self.folder, self.vl, ref)
        self.assertFalse(self.calls)
        self.activate(self.vl)
        app.pick.set("智能 VLESS")
        app.network()
        idle()
        win = root.grab_current()
        self.assertTrue(win.state_info["rules_ok"])
        self.assertTrue(win.rule_btn.instate(["disabled"]))
        self.assertTrue(win.accept.instate(["disabled"]))
        win.start_btn.invoke()
        idle()
        self.assertFalse(win.accept.instate(["disabled"]))
        win.accept.invoke()
        idle()
        self.assertEqual(self.calls, list(policy.TARGETS.values()))
        self.assertEqual(win.summary.get(), "两个出口均符合各自预期")

    def test_export_tracks_latest_observation(self):
        self.activate(None)
        root, app, idle, win = self.open_gui()
        win.destroy()
        target = sorted(app.p["modes"]).index(self.vl) + 1

        def local():
            app.diagnose()
            idle()
            self.assertFalse(app.error)

        def exported(code, ok=False):
            before = len(self.calls)
            with (
                patch.object(verify, "reference", side_effect=AssertionError("No sampling on export")),
                patch.object(verify, "query", side_effect=AssertionError("No queries on export")),
            ):
                app.copy_report()
            raw = root.clipboard_get()
            if app.reference:
                for secret in (app.reference.project, app.reference.config, app.reference.version):
                    self.assertNotIn(secret, raw)
            if app.validation.get("runtime"):
                self.assertNotIn(app.validation["runtime"], raw)
            for secret in [
                "private",
                self.vl,
                self.other,
                str(self.folder),
                str(self.root),
                "智能 VLESS",
                "127.0.0.1",
                *map(str, self.addresses.values()),
            ]:
                self.assertNotIn(secret, raw)
            data = json.loads(raw)
            self.assertEqual(len(self.calls), before)
            row = next(r for r in data["modes"] if r["number"] == target)
            self.assertEqual((row["code"], row["loaded"]), (code, code == "ready"))
            self.assertEqual(row["egress"], "符合预期" if ok else "未验证")
            if data["network"] != "未执行":
                network = data["network"]
                self.assertEqual(network["target"], target)
                self.assertEqual(network["activity"], code)
                self.assertEqual(network["result"] == "通过", ok)
                if not ok:
                    self.assertNotIn("与对照一致", network["comparison"].values())
            else:
                self.assertFalse(ok)
            self.assertIn("checkedUTC", data)
            return data

        local()
        self.assertTrue(any(r["code"] == "ordinary" for r in app.report["modes"]))
        self.activate(self.vl)
        app.network()
        idle()
        win = root.grab_current()
        win.local_btn.invoke()
        idle()
        win.start_btn.invoke()
        idle()
        win.accept.invoke()
        idle()
        win.destroy()
        self.assertEqual(self.calls, list(policy.TARGETS.values()))
        self.assertFalse(
            exported("ready", True)["steps"],
            "A prior read-only report must not survive a new panel observation",
        )
        local()
        self.assertTrue(exported("ready", True)["steps"])
        self.activate(None)
        local()
        exported("ordinary")
        self.activate(self.vl, live=False)
        local()
        exported("reload")
        self.activate(self.vl)
        local()
        exported("ready")
        app.network()
        idle()
        win = root.grab_current()
        win.accept.invoke()
        idle()
        win.destroy()
        exported("ready", True)
        with patch.object(
            verify, "listener", return_value=("127.0.0.1", 78, int((time.time() + 11644473612) * 1e7))
        ):
            local()
            exported("ready")
        app.network()
        idle()
        win = root.grab_current()
        win.accept.invoke()
        idle()
        win.destroy()
        local()
        exported("ready", True)
        app.reference = replace(app.reference, created=app.reference.created - 1801)
        expired = exported("ready")
        self.assertEqual(expired["network"], "未执行")
        self.assertFalse(app.tests)
        self.assertEqual(self.calls, list(policy.TARGETS.values()) * 3)

    def test_reload_before_first_query(self):
        root, app, idle, win = self.open_gui()
        win.start_btn.invoke()
        idle()
        running = verify.running

        def shifted(folder, mid):
            seen = running(folder, mid)
            return dict(seen, pid=seen["pid"] + 1)

        with patch.object(verify, "running", side_effect=shifted):
            win.accept.invoke()
            idle()
        self.assertFalse(self.calls)
        self.assertEqual(app.validation["code"], "reload")
        self.assertFalse(app.validation["measured"])
        self.assertTrue(win.accept.instate(["disabled"]))
        win.destroy()
        app.copy_report()
        data = json.loads(root.clipboard_get())
        self.assertEqual(data["network"]["activity"], "reload")
        self.assertEqual(data["modes"][0]["loaded"], False)
        self.assertNotIn("符合预期", root.clipboard_get())

    def test_panel_recheck_clears_pass_after_reload(self):
        root, app, idle, win = self.open_gui()
        win.start_btn.invoke()
        idle()
        win.accept.invoke()
        idle()
        self.assertTrue(app.tests)
        with patch.object(
            verify, "listener", return_value=("127.0.0.1", 89, int((time.time() + 11644473613) * 1e7))
        ):
            win.local_btn.invoke()
            idle()
        self.assertEqual(win.state_info["code"], "ready")
        self.assertFalse(app.tests)
        self.assertEqual(app.validation["outcome"], "未比较")
        self.assertFalse(app.validation["measured"])
        self.assertTrue(all(not v.get() for v in win.ips["comparison"].values()))
        self.assertEqual(self.calls, list(policy.TARGETS.values()))
        win.destroy()
        app.copy_report()
        self.assertNotIn("符合预期", root.clipboard_get())

    def test_gui_keeps_results_visible_and_export_private(self):
        root, app, idle, win = self.open_gui()
        win.actions.children["baseline"].invoke()
        idle()
        self.assertTrue(win.winfo_exists(), "Result was lost when the dialog closed")
        self.assertFalse(self.calls)
        for tag, ip in self.addresses.items():
            self.assertEqual(win.ips["sample"][tag].get(), str(ip))
            self.assertEqual(win.ips["comparison"][tag].get(), "")
        win.accept.invoke()
        idle()
        self.assertTrue(win.winfo_viewable())
        self.assertIn("两个出口均符合各自预期", app.log.get("1.0", "end"))
        self.assertIn("两个出口均符合各自预期", win.summary.get())
        self.assertTrue(win.rule_btn.instate(["disabled"]))
        for tag, ip in self.addresses.items():
            self.assertEqual(win.ips["comparison"][tag].get(), str(ip))
            self.assertEqual(app.log.get("1.0", "end").count(str(ip)), 2)
        self.assertEqual(self.calls, list(policy.TARGETS.values()))

        def entries(parent):
            for child in parent.winfo_children():
                if isinstance(child, gui.ttk.Entry):
                    yield child
                yield from entries(child)

        field = next(e for e in entries(win) if e.get() == str(self.addresses["HOME"]))
        self.assertTrue(field.instate(["readonly"]))
        app.copy("unchanged")
        field.event_generate("<ButtonPress-1>", x=8, y=5)
        field.event_generate("<ButtonRelease-1>", x=8, y=5)
        idle()
        self.assertEqual(root.clipboard_get(), "unchanged")
        field.event_generate("<<Copy>>")
        idle()
        self.assertEqual(root.clipboard_get(), str(self.addresses["HOME"]))
        controls = [weakref.ref(v) for v in vars(win).values() if isinstance(v, gui.tk.Variable)]
        controls.extend(weakref.ref(v) for group in win.ips.values() for v in group.values())
        controls.extend(weakref.ref(v) for group in win.values.values() for v in group.values())
        win.destroy()
        idle()
        self.assertTrue(all(f() is None for f in controls), "closed panel retained Tk variables")
        app.error = "private data " + str(self.folder)
        app.report = verify.diagnose(self.folder)
        app.report["generatedUTC"] = "private untrusted manifest data"
        app.copy_report()
        data = root.clipboard_get()
        for ip in self.addresses.values():
            self.assertNotIn(str(ip), data)
        self.assertNotIn("private", data)
        self.assertNotIn("VLESS", data)
        self.assertNotIn("127.0.0.1", data)
        self.assertNotIn(self.vl, data)
        self.assertIn("network", json.loads(data))
        app.network()
        idle()
        win = root.grab_current()
        self.assertIn("两个出口均符合各自预期", win.summary.get())
        previous = str(self.addresses["HOME"])
        self.assertEqual(win.ips["comparison"]["HOME"].get(), previous)
        # A different measured address must not be replaced with the expected one.
        self.addresses["HOME"] = IPv4Address("203.0.113.123")
        win.accept.invoke()
        idle()
        measured = str(self.addresses["HOME"])
        self.assertEqual(win.ips["sample"]["HOME"].get(), previous)
        self.assertEqual(win.ips["comparison"]["HOME"].get(), measured)
        self.assertIn("不一致", win.values["comparison"]["HOME"].get())
        self.assertIn(measured, app.log.get("1.0", "end"))
        app.copy_report()
        self.assertNotIn(previous, root.clipboard_get())
        self.assertNotIn(measured, root.clipboard_get())
        with patch.object(verify, "identical", side_effect=Refused("节点或全局设置已变，请重新生成")):
            win.local_btn.invoke()
            idle()
        self.assertFalse(app.tests)
        self.assertIsNone(app.reference)
        self.assertTrue(win.accept.instate(["disabled"]))
        self.assertIn("重新生成", win.loading.get())
        self.assertNotIn("两个出口均符合各自预期", app.log.get("1.0", "end"))
        self.assertFalse(any(v.get() for group in win.ips.values() for v in group.values()))
        self.assertNotIn(measured, app.log.get("1.0", "end"))
        win.destroy()

    def test_same_bytes_under_different_record_are_not_proof_of_loading_bound_target(self):
        import uuid

        path = self.path.with_name(str(uuid.uuid4()) + ".json")
        path.write_bytes(self.path.read_bytes())
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            db.execute(
                "INSERT INTO ProfileItem(IndexId,Address,CoreType,ConfigType,Remarks) VALUES(?,?,2,2,?)",
                ("duplicate", path.name, "智能 VLESS"),
            )
            db.commit()
        atomic(self.root / "guiConfigs/guiNConfig.json", dict(self.app, IndexId="duplicate"))
        self.assertFalse(any(x["loaded"] for x in verify.diagnose(self.folder)["modes"]))
        self.assertEqual(verify.inspect_mode(self.folder, self.vl)["code"], "wrong_copy")
        ref = verify.establish(self.folder, self.vl)
        self.assertRaises(Refused, verify.compare, self.folder, self.vl, ref)
        self.assertEqual(self.calls, [])

    def test_failed_second_sample_and_comparison_show_separate_steps(self):
        root, app, idle, win = self.open_gui()
        with patch.object(
            verify, "reference", side_effect=[self.addresses["LC"], PermissionError("private failure")]
        ):
            win.actions.children["baseline"].invoke()
            idle()
        self.assertEqual(app.reference.values, {"LC": self.addresses["LC"]})
        self.assertEqual(app.validation["sample"], {"LC": "独立取样成功", "HOME": "独立取样失败"})
        self.assertFalse(win.accept.instate(["disabled"]))
        win.accept.invoke()
        idle()
        self.assertEqual(self.calls, [policy.TARGETS["LC"]])
        self.assertEqual(app.validation["comparison"], {"LC": verify.MATCH, "HOME": verify.NO_SAMPLE})
        self.assertEqual(app.validation["outcome"], "部分完成")
        self.assertNotIn("符合预期", win.summary.get())
        win.actions.children["baseline"].invoke()
        idle()
        win.accept.invoke()
        idle()
        with patch.object(
            verify, "query", side_effect=[self.addresses["LC"], PermissionError("private failure")]
        ):
            win.accept.invoke()
            idle()
        self.assertEqual(app.validation["comparison"], {"LC": "与对照一致", "HOME": "比较请求失败"})
        self.assertEqual(win.ips["comparison"]["LC"].get(), str(self.addresses["LC"]))
        self.assertEqual(win.ips["comparison"]["HOME"].get(), "")
        self.assertEqual(app.log.get("1.0", "end").count(str(self.addresses["HOME"])), 1)
        self.assertIn("家宽", win.detail.get())
        self.assertNotIn("private failure", win.detail.get())
        self.assertIn("比较未完成", win.summary.get())
        self.assertTrue(win.winfo_exists())
        # Let app.close() run with the countdown still open, as when exiting the main window.
