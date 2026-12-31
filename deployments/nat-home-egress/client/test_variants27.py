"""Synthetic #27 regression. Never run a configuration containing a TUN device."""

import unittest
from copy import deepcopy
from unittest.mock import patch

import compose
import editor
import policy
import publish
import sources
import test_modes
import test_workbench
from common import Refused, atomic, file_json
from test_inbound23 import switch, Scenarios
from test_workbench import snapshot


class Synthetic:
    add_nodes = test_modes.Cases.add_nodes
    bind = test_workbench.Workbench.bind

    def three(self, native=False):
        test_modes.Cases.setUp(self)
        self.add_nodes("3456")
        self.hy, self.hop = policy.presets(self.p)
        self.app["IndexId"] = "1"
        self.live = switch(self, tun=native)
        publish.save(self.p, self.folder)
        self.copies = {}
        self.bind([self.vl, self.hy, self.hop])
        return editor.Draft(self.folder)

    def contents(self):
        directory, _, info = publish.current(self.folder)
        paths = {k: directory / "import" / (k + ".json") for k in info["files"]}
        return {k: (p.read_bytes(), p.stat().st_mtime_ns) for k, p in paths.items()}


@unittest.skipUnless(test_modes.CORE, "pinned core required")
class Baselines(Synthetic, unittest.TestCase):
    def flip(self, native):
        d = self.three(native)
        before = snapshot(self.folder.parent)
        live = switch(self, tun=not native)
        expect = snapshot(self.folder.parent)
        self.assertNotEqual(before, expect)
        with patch("publish.tempfile.mkdtemp", side_effect=AssertionError("no staging for no-op")):
            plan = d.plan()
        self.assertEqual(plan["changed"], [])
        self.assertEqual(plan["eligible"], [])
        self.assertFalse(plan["creates_version"])
        result = d.publish(plan, [], True)
        self.assertFalse(result["published"])
        self.assertEqual(snapshot(self.folder.parent), expect)
        live["inbounds"][0]["port"] += 1
        atomic(sources.live_path(self.root), live)
        with self.assertRaises(Refused):
            d.plan()

    def test_global_tun_does_not_promote_ordinary(self):
        self.flip(False)

    def test_global_off_does_not_demote_native(self):
        self.flip(True)

    def test_partial_ipv6_refused_with_and_without_gui_address(self):
        self.three(True)
        settings = self.live["inbounds"][-1]["settings"]
        settings["autoSystemRoutingTable"].append("2001:db8::/64")
        atomic(sources.live_path(self.root), self.live)
        for on in (True, False):
            with self.subTest(on=on):
                self.app["TunModeItem"]["EnableIPv6Address"] = on
                atomic(self.root / "guiConfigs/guiNConfig.json", self.app)
                with self.assertRaisesRegex(Refused, "IPv6"):
                    compose.generate(self.p)

    def test_narrowing_a_guard_never_creates_a_native_copy(self):
        self.three(True)
        for n in range(5):
            with self.subTest(n=n):
                cfg = deepcopy(self.live)
                cfg["routing"]["rules"][n]["domain"] = ["full:one.invalid"]
                atomic(sources.live_path(self.root), cfg)
                with self.assertRaises(Refused):
                    compose.generate(self.p)


@unittest.skipUnless(test_modes.CORE, "pinned core required")
class Options(Synthetic, unittest.TestCase):
    activate = test_workbench.Workbench.activate
    listener = test_workbench.Workbench.listener

    def setUp(self):
        import native_tun
        import inbound_check
        import verify_windows

        self.d = self.three()
        self.activate(self.hy)
        self.verify = verify_windows
        self.build = self.enter_patch(native_tun, "verify_build", "")
        self.family = self.enter_patch(native_tun, "families", native_tun.Families(True, True, False, False))
        self.seen = self.enter_patch(verify_windows, "listener", self.listener())
        self.front = self.enter_patch(inbound_check, "frontend", "未见同源前置进程")

    def enter_patch(self, obj, name, value):
        p = patch.object(obj, name, return_value=value)
        self.addCleanup(p.stop)
        return p.start()

    def add(self, parent=None, *, bind=True):
        import variants

        d, plan = variants.prepare(self.d, parent or self.hy)
        addition = plan["addition"]
        result = d.publish(plan, [], True)
        self.assertEqual(result["updated"], [])
        self.d = d
        if bind:
            self.bind([addition])
        return addition

    def test_create_one_keep_old_sources_versions_times_and_grants(self):
        import variants
        from native_tun import guard_rules

        old = snapshot(self.root)
        records = publish.managed(self.folder)
        directory, _, info = publish.current(self.folder)
        before = self.contents()
        original = deepcopy(self.d.project)
        work, plan = variants.prepare(self.d, self.hy)
        self.assertEqual(self.d.project, original)
        self.assertFalse(self.d.dirty)
        child = plan["addition"]
        self.assertEqual(plan["eligible"], [])
        self.assertEqual(plan["changed"], [child])
        self.assertEqual(plan["removed"], [])
        self.assertEqual(snapshot(self.root), old)
        self.assertEqual(publish.state(self.folder)["active"], directory.name)
        self.assertEqual(publish.managed(self.folder), records)
        self.assertRaises(Refused, work.publish, plan, [self.vl], True)
        result = work.publish(plan, [], True)
        self.assertEqual(result["updated"], [])
        self.assertEqual(snapshot(self.root), old)
        self.assertEqual(publish.managed(self.folder), records)
        after = self.contents()
        self.assertEqual({k: after[k] for k in before}, before)
        self.assertEqual(len(after), 4)
        self.assertEqual(set(work.saved["modes"]) - {child}, set(records))
        self.assertEqual(len(work.saved["rule_sets"]), 1)
        for key in before:
            self.assertEqual(
                work.info["artifacts"][key],
                dict(utc=info["utc"], version=directory.name, revision=1, native=False),
            )
        cfg = publish.anchors(*publish.current(self.folder)[::2])[child]
        self.assertEqual(cfg["routing"]["rules"][:5], guard_rules())
        self.assertEqual([i["sniffing"]["routeOnly"] for i in cfg["inbounds"]], [True, False, True])
        self.assertEqual(cfg["inbounds"][-1]["settings"]["dns"], ["1.1.1.1", "8.8.8.8"])
        self.assertEqual(cfg["dns"], file_json(self.copies[self.hy])["dns"])
        self.assertTrue(work.info["artifacts"][child]["native"])
        self.assertEqual(work.info["artifacts"][child]["version"], work.base)
        self.assertTrue(work.saved["modes"][child]["name"].startswith("TUN · "))
        self.assertEqual(variants.related(work.saved, self.hy), child)
        with self.assertRaises(Refused):
            variants.prepare(work, self.hy)
        self.assertEqual(editor.Draft(self.folder).saved, work.saved)
        self.assertEqual(work.plan()["changed"], [])

    def test_permission_failure_at_first_commit_leaves_no_importable_copy(self):
        import variants

        work, plan = variants.prepare(self.d, self.hy)
        before = snapshot(self.folder / "versions")
        outside = snapshot(self.root)
        replace = publish.atomic

        def fail(path, doc):
            if path == self.folder / "current.json":
                raise PermissionError("denied")
            return replace(path, doc)

        with patch.object(publish, "atomic", side_effect=fail), self.assertRaises(PermissionError):
            work.publish(plan, [], True)
        self.assertEqual(set(snapshot(self.folder / "versions")), set(before))
        self.assertEqual(before, snapshot(self.folder / "versions"))
        self.assertEqual(outside, snapshot(self.root))
        self.assertEqual(editor.Draft(self.folder).project, self.d.project)

    def test_active_ordinary_and_tun_side_by_side_then_selective_restore(self):
        import native_tun
        from test_workbench import site

        child = self.add()
        d = self.d
        self.assertEqual(self.verify.inspect_mode(self.folder, self.hy)["code"], "ready")
        self.assertEqual(self.verify.inspect_mode(self.folder, child)["code"], "other")
        self.app["TunModeItem"]["EnableTun"] = True
        self.activate(child)
        self.assertEqual(self.verify.inspect_mode(self.folder, child)["code"], "ready")
        before = {k: path.read_bytes() for k, path in self.copies.items()}
        self.assertFalse(d.plan()["creates_version"])
        p = deepcopy(d.p)
        editor.edit_rule(p, site("test.invalid", "HOME"), index=0)
        d.change(p)
        plan = d.plan()
        self.assertEqual(set(plan["changed"]), set(before))
        self.assertEqual(set(plan["eligible"]), set(before))
        self.assertFalse(any(row["entry"] for row in plan["entries"].values()))
        result = d.publish(plan, [self.hy], True)
        self.assertEqual(result["updated"], [self.hy])
        self.assertTrue(
            all(path.read_bytes() == before[mid] for mid, path in self.copies.items() if mid != self.hy)
        )
        scanned = publish.scan(self.folder)
        self.assertEqual(scanned[child]["status"], "outdated")
        self.assertTrue(publish.apply(self.folder, self.hy, True, restore=True))
        self.assertEqual(self.copies[self.hy].read_bytes(), before[self.hy])
        self.app["TunModeItem"]["EnableTun"] = False
        self.activate(self.hy)
        self.assertTrue(publish.apply(self.folder, child, True))
        self.assertTrue(native_tun.kind(file_json(self.copies[child])))
        self.assertTrue(publish.apply(self.folder, child, True, restore=True))
        self.assertEqual(self.copies[child].read_bytes(), before[child])
        self.assertFalse(native_tun.kind(file_json(self.copies[self.hy])))
        publish.rollback(self.folder)
        self.assertTrue(all(p.read_bytes() == before[mid] for mid, p in self.copies.items()))
        self.assertEqual(len(editor.Draft(self.folder).saved["modes"]), 4)

    def test_unknown_permission_precore_and_switched_owner_never_create(self):
        import variants

        original = snapshot(self.folder.parent)
        self.build.side_effect = PermissionError()
        with self.assertRaises(PermissionError):
            variants.prepare(self.d, self.hy)
        self.build.side_effect = None
        for status in ("未核实", "已见前置进程"):
            self.front.return_value = status
            with self.assertRaisesRegex(Refused, "前置"):
                variants.prepare(self.d, self.hy)
        self.front.return_value = "未见同源前置进程"
        self.assertEqual(original, snapshot(self.folder.parent))
        work, plan = variants.prepare(self.d, self.hy)
        self.assertEqual(original, snapshot(self.folder.parent))
        self.seen.return_value = ("127.0.0.1", 89, self.listener()[2])
        with self.assertRaisesRegex(Refused, "预览"):
            work.publish(plan, [], True)
        self.assertEqual(original, snapshot(self.folder.parent))

    def test_incompatible_settings_build_failures_and_no_write_on_cancel(self):
        import native_tun
        import variants

        for key, value in (
            ("EnableLegacyProtect", True),
            ("AutoRoute", False),
            ("Mtu", 0),
            ("StrictRoute", False),
            ("RouteExcludeAddress", ["192.0.2.0/24"]),
            ("IPv4Address", "127.0.0.1/30"),
            ("IPv6Address", "2001:db8::a/128"),
        ):
            with self.subTest(key=key):
                cfg = deepcopy(self.app)
                cfg["TunModeItem"][key] = value
                atomic(self.root / "guiConfigs/guiNConfig.json", cfg)
                before = snapshot(self.root.parent)
                self.assertRaises(Refused, variants.prepare, self.d, self.hy)
                self.assertEqual(before, snapshot(self.root.parent))
        self.activate(self.hy)
        before = snapshot(self.folder.parent)
        for status in (native_tun.Families(), native_tun.Families(True, True, True, True)):
            self.family.return_value = status
            self.assertRaises(Refused, variants.prepare, self.d, self.hy)
            self.assertEqual(before, snapshot(self.root.parent))
        self.family.return_value = native_tun.Families(True, True, True, False)
        work, plan = variants.prepare(self.d, self.hy)
        self.assertRaises(Refused, work.publish, plan, [], False)
        with patch.object(publish, "syntax", side_effect=Refused("拒绝语法")):
            self.assertRaisesRegex(Refused, "拒绝语法", work.publish, plan, [], True)
        self.assertEqual(before, snapshot(self.folder.parent))
        child = self.add()
        entry = file_json(self.copies[child])["inbounds"][-1]["settings"]
        self.assertEqual(len(entry["gateway"]), 1)
        self.assertEqual(entry["autoSystemRoutingTable"], ["0.0.0.0/0", "::/0"])

    def test_source_binding_is_required_and_unrelated_import_cannot_be_claimed(self):
        import variants

        publish.unbind(self.folder, [self.hy], True)
        before = snapshot(self.folder.parent)
        self.assertRaises(Refused, variants.prepare, self.d, self.hy)
        self.assertEqual(before, snapshot(self.folder.parent))

    def test_unrelated_draft_survives_and_editing_the_parent_updates_the_reference(self):
        import books

        d = self.d
        original_sid = d.sid
        other = d.add_set("写到一半", copy=True)
        p = deepcopy(d.p)
        editor.edit_rule(p, test_workbench.site("other.invalid", "LC"))
        d.change(p)
        keep = deepcopy(d.project["rule_sets"][other])
        child = self.add()
        d = editor.Draft(self.folder)
        self.assertTrue(d.dirty)
        self.assertEqual(d.project["rule_sets"][other], keep)
        self.assertNotIn(other, d.saved["rule_sets"])
        d.select(original_sid)
        p = deepcopy(d.p)
        selection = dict(p["modes"][self.hy]["selected"], HOME=p["modes"][self.vl]["selected"]["HOME"])
        policy.put_mode(p, "混合方式", selection, self.hy)
        self.assertEqual(p["modes"][child]["selected"], selection)
        d.change(p)
        self.assertEqual(set(d.plan()["changed"]), {self.hy, child})
        d.undo()
        self.assertEqual(d.project["modes"], d.saved["modes"])
        for key, value in (("tun_of", child), ("rule_set", other), ("selected", selection)):
            bad = deepcopy(d.project)
            bad["modes"][child][key] = value
            self.assertRaises(Refused, books.check, bad)

    def test_second_variant_then_unload_and_protect_history(self):
        import history
        import removal

        child = self.add()
        self.activate(self.vl)
        other = self.add(self.vl)
        self.assertNotEqual(child, other)
        self.assertEqual(len(self.d.saved["modes"]), 5)
        self.assertRaises(Refused, removal.preview, self.d, self.hy)
        self.assertFalse(removal.preview(self.d, child)["can_remove"])
        publish.unbind(self.folder, [child], True)
        old = {mid: p.read_bytes() for mid, p in self.copies.items()}
        kept = self.contents()
        plan = removal.preview(self.d, child)
        self.assertTrue(plan["can_remove"], plan["blocked"])
        removal.apply(self.d, plan, confirm=True)
        d = editor.Draft(self.folder)
        self.assertNotIn(child, d.project["modes"])
        self.assertIn(other, d.project["modes"])
        self.assertTrue(history.preview(self.folder, 1)["protected"])
        self.assertEqual(self.contents(), {m: v for m, v in kept.items() if m != child})
        self.assertEqual(old, {m: p.read_bytes() for m, p in self.copies.items()})
        publish.rollback(self.folder)
        self.assertIn(child, editor.Draft(self.folder).saved["modes"])
        self.assertNotIn(child, publish.managed(self.folder))
        self.assertEqual(old, {m: p.read_bytes() for m, p in self.copies.items()})

    def test_interrupt_shared_publication_then_recover_without_other_writes(self):
        child = self.add()
        d = self.d
        originals = {k: p.read_bytes() for k, p in self.copies.items()}
        version = publish.state(self.folder)
        p = deepcopy(d.p)
        editor.edit_rule(p, test_workbench.site("interrupt.invalid", "HOME"))
        d.change(p)
        plan = d.plan()
        draft = d.path.read_bytes()
        replace = publish.atomic

        def stop(path, doc):
            if path == self.copies[self.hy]:
                raise KeyboardInterrupt
            return replace(path, doc)

        with patch.object(publish, "atomic", side_effect=stop), self.assertRaises(KeyboardInterrupt):
            d.publish(plan, [child, self.hy], True)
        self.assertNotEqual(self.copies[child].read_bytes(), originals[child])
        self.assertRaises(Refused, d.plan)
        publish.recover(self.folder, True)
        self.assertEqual(version, publish.state(self.folder))
        self.assertEqual(draft, d.path.read_bytes())
        self.assertEqual(originals, {k: p.read_bytes() for k, p in self.copies.items()})
        self.assertTrue(editor.Draft(self.folder).dirty)

    def test_protected_companion_must_be_present_and_checked_in_both_rows(self):
        import native_tun

        companion = self.root / "bin/sing_box/sing-box.exe"
        companion.parent.mkdir(parents=True, exist_ok=True)
        companion.write_bytes(b"fixture")
        with self.assertRaisesRegex(Refused, "保护|防护"):
            native_tun.validate_guards(native_tun.guard_rules(), self.root)
        rules = native_tun.guard_rules(str(companion))
        self.assertRaises(Refused, native_tun.validate_guards, rules, self.root)
        with patch.object(native_tun, "checked_file") as verify:
            native_tun.validate_guards(rules, self.root)
            verify.assert_called_once_with(companion, native_tun.SING, "sing-box")
            rules[3]["process"].remove(str(companion))
            self.assertRaises(Refused, native_tun.validate_guards, rules, self.root)

    def test_closed_or_retained_import_file_cannot_move_between_grants(self):
        import variants

        d, plan = variants.prepare(self.d, self.hy)
        hy_record = publish.managed(self.folder)[self.hy]
        child = plan["addition"]
        d.publish(plan, [], True)
        before = snapshot(self.folder.parent)
        with self.assertRaises(Refused):
            publish.enroll(self.folder, child, hy_record["id"], True)
        self.assertEqual(before, snapshot(self.folder.parent))
        self.bind([child])
        rec = publish.managed(self.folder)[child]
        old = self.copies[child].read_bytes()
        self.copies[child].write_bytes(self.copies[self.hy].read_bytes())
        outside = snapshot(self.folder.parent)
        self.assertRaises(Refused, publish.apply, self.folder, child, True)
        self.assertRaises(Refused, d.plan)
        self.assertEqual(outside, snapshot(self.folder.parent))
        row = publish.scan(self.folder)[child]
        self.assertEqual(row["status"], "drift")
        self.assertIsNone(row["copy_stamp"])
        self.assertEqual(publish.managed(self.folder)[child], rec)
        self.copies[child].write_bytes(old)
        self.assertEqual(publish.scan(self.folder)[child]["status"], "bound")

    def test_history_cleanup_keeps_independent_native_backup_and_binding(self):
        import history

        child = self.add()
        baseline = self.copies[child].read_bytes()
        d = self.d
        for i in range(6):
            p = deepcopy(d.p)
            editor.edit_rule(p, test_workbench.site(f"example-{i}.test", "HOME"), index=0)
            d.change(p)
            d.publish(d.plan(), [self.hy, child] if i == 0 else [self.hy], True)
        outside = snapshot(self.root)
        grant = publish.managed(self.folder)[child]
        plan = history.preview(self.folder, 1)
        self.assertGreater(plan["drop_versions"], 0)
        self.assertEqual(history.cleanup(self.folder, plan, True)["freed"], plan["free"])
        self.assertEqual(snapshot(self.root), outside)
        self.assertEqual(grant, publish.managed(self.folder)[child])
        for field in ("version", "old_version"):
            directory, _, info = publish.revision(self.folder, grant[field])
            self.assertTrue(info["artifacts"][child]["native"])
        self.assertTrue(publish.apply(self.folder, child, True, restore=True))
        self.assertEqual(self.copies[child].read_bytes(), baseline)
        self.assertEqual(len(editor.Draft(self.folder).saved["modes"]), 4)

    def test_routing_only_position_is_not_reported_as_dns_change(self):
        import artifacts

        child = self.add()
        p = deepcopy(self.d.p)
        editor.edit_rule(p, test_workbench.site("routing-only.test", "HOME"), index=0)
        self.d.change(p)
        self.assertFalse(any(row["dns"] for row in self.d.plan()["entries"].values()))
        p = deepcopy(self.d.p)
        editor.edit_rule(p, dict(enabled=True, domain=["full:resolver.test"], outboundTag="direct"), index=0)
        self.d.change(p)
        self.assertTrue(all(row["dns"] for row in self.d.plan()["entries"].values()))
        cfg = file_json(self.copies[child])
        changed = deepcopy(cfg)
        rules = changed["routing"]["rules"]
        rules.append(rules.pop(5))
        self.assertTrue(artifacts.changes({child: cfg}, {child: changed})[child]["dns"])

    def test_shared_preview_defers_a_native_copy_and_describes_every_file(self):
        import workbench_ui

        child = self.add()
        p = deepcopy(self.d.p)
        editor.edit_rule(p, test_workbench.site("changed.example", "HOME"), index=0)
        self.d.change(p)
        root, app, idle = test_workbench.Workbench.open_gui(self)
        plan = app.draft.plan()
        self.assertEqual(set(plan["changed"]), set(self.copies))
        old = snapshot(self.folder.parent)
        review = workbench_ui.Review(app, plan)
        idle()
        self.assertNotIn(child, review.included)
        self.assertIn("本地", review.summary)
        self.assertIn("DNS", review.summary)
        for item in ("规则 v1", "入口", "DNS", "TUN 版", "普通版", "暂不写入"):
            self.assertIn(item, review.details())
        review.toggle(child)
        self.assertIn(child, review.included)
        self.assertIn("本次写入", review.details())
        review.destroy()
        idle()
        self.assertEqual(old, snapshot(self.folder.parent))

    def test_address_evidence_distinguishes_devices_from_routes_and_traffic(self):
        import inbound_check
        import native_tun

        child = self.add()
        self.app["TunModeItem"]["EnableTun"] = True
        self.activate(child)
        with patch.object(self.verify, "owner", return_value=self.listener()):
            data = self.verify.inspect_all(self.folder, self.d.saved["location"])[0]["inboundCheck"]
        import json

        self.assertEqual(json.loads(json.dumps(data)), data)
        self.assertEqual(data["families"]["device"], "未见在用")
        self.assertEqual(data["families"]["runtime"], [native_tun.FULL, native_tun.NONE])
        self.assertIn("重载", data["action"])
        self.assertEqual(data["traffic"], "未核实")
        cfg = file_json(self.copies[child])
        cfg["inbounds"][-1]["settings"]["autoSystemRoutingTable"].append("2001:db8::/64")
        self.family.return_value = native_tun.Families(True, True, True, True)
        proof = inbound_check.families(cfg, None)
        self.assertEqual(proof["runtime"], [native_tun.FULL, native_tun.PARTIAL])
        self.assertEqual(proof["custom"], [native_tun.UNKNOWN, native_tun.UNKNOWN])
        self.assertEqual(proof["device"], "见在用")
        self.assertNotIn("2001:", str(proof))
        self.family.return_value = native_tun.Families()
        proof = inbound_check.families(cfg, None)
        self.assertEqual(proof["device"], native_tun.UNKNOWN)

    def test_invalid_gateway_guard_and_link_do_not_create_a_copy(self):
        import native_tun
        import variants

        before = snapshot(self.folder)
        for gateway in ("192.0.2.1/30", "172.30.4.1/0", "192.168.1.2/8", "169.254.0.1/30"):
            with self.subTest(gateway=gateway):
                cfg = deepcopy(self.app)
                cfg["TunModeItem"]["IPv4Address"] = gateway
                atomic(self.root / "guiConfigs/guiNConfig.json", cfg)
                self.assertRaises(Refused, variants.prepare, self.d, self.hy)
        self.activate(self.hy)
        self.assertEqual(before, snapshot(self.folder))
        guards = native_tun.guard_rules()
        for text in (None, [1], "not a verified file"):
            with self.subTest(value=text):
                for i in (2, 3):
                    guards[i]["process"] = ["self/", text, "xray/"]
                self.assertRaises(Refused, native_tun.validate_guards, guards, self.root)
        _, plan = variants.prepare(self.d, self.hy)
        d, plan2 = variants.prepare(self.d, self.hy)
        self.assertRaises(Refused, publish.save, d.project, self.folder)
        self.assertRaises(Refused, d.publish, plan, [], True)
        self.assertEqual(before, snapshot(self.folder))
        self.assertNotEqual(plan["addition"], plan2["addition"])

    def test_details_close_preview_publish_and_copy_version_receipt(self):
        import variants

        before = self.contents()
        records = publish.managed(self.folder)
        root, app, idle = test_workbench.Workbench.open_gui(self)
        for proceed in (False, True):
            app.paint_home(self.hy)
            idle()
            app.mode_details()
            idle()
            details = root.grab_current()
            self.assertIn("增加 TUN 版", str(details.actions.children["add_tun"]["text"]))
            self.assertIn("普通版", details.contents.get("1.0", "end"))
            details.actions.children["add_tun"].invoke()
            idle()
            preview = root.grab_current()
            self.assertEqual(preview.winfo_name(), "add_tun")
            self.assertEqual(self.contents(), before)
            self.assertFalse(app.draft.dirty)
            if not proceed:
                preview.event_generate("<Escape>")
                idle()
                self.assertIsNone(root.grab_current())
                self.assertEqual(app.draft.project, self.d.project)
                self.assertEqual(self.contents(), before)
            else:
                preview.accept.invoke()
                idle()
        receipt = root.grab_current()
        self.assertEqual(receipt.winfo_name(), "tun_import")
        receipt.accept.invoke()
        idle()
        self.assertEqual(publish.managed(self.folder), records)
        child = variants.related(app.draft.project, self.hy)
        self.assertTrue(child)
        self.assertEqual(app.mode_id(), child)
        self.assertFalse(app.draft.dirty)
        app.mode_details()
        idle()
        details = root.grab_current()
        self.assertNotIn("add_tun", details.actions.children)
        self.assertIn("TUN 版", details.contents.get("1.0", "end"))
        self.assertIn("未绑定", details.contents.get("1.0", "end"))
        details.accept.invoke()
        idle()
        self.bind([child])
        d = editor.Draft(self.folder)
        p = deepcopy(d.p)
        editor.edit_rule(p, test_workbench.site("other.example", "HOME"), index=0)
        d.change(p)
        d.publish(d.plan(), [self.hy], True)
        row = publish.scan(self.folder)[child]
        self.assertEqual(row["status"], "outdated")
        self.assertEqual(row["copy_stamp"]["revision"], 1)
        self.assertEqual(row["local_stamp"]["revision"], 2)
        self.assertTrue(row["copy_stamp"]["native"])


@unittest.skipUnless(test_modes.CORE, "pinned core required")
class Multi(Scenarios, unittest.TestCase):
    def test_four_custom_lines_and_two_sharing_a_base_cover_optional_checks(self):
        import inbound_check
        import native_tun
        import variants
        import verify_windows as verify

        self.entry_options = dict(tun=False, route=False)
        d = self.build(dual=True)
        self.simulate()
        with (
            patch.object(native_tun, "verify_build", return_value=""),
            patch.object(native_tun, "families", return_value=native_tun.Families(True, True, False, False)),
            patch.object(inbound_check, "frontend", return_value="未见同源前置进程"),
        ):
            existing = publish.managed(self.folder)
            for parent, total in ((self.ah, 4), (self.bv, 2)):
                with self.subTest(total=total):
                    self.app["TunModeItem"]["EnableTun"] = False
                    self.activate(parent)
                    d, plan = variants.prepare(d, parent)
                    child = plan["addition"]
                    self.assertEqual(plan["changed"], [child])
                    d.publish(plan, [], True)
                    self.bind([child])
                    self.app["TunModeItem"]["EnableTun"] = True
                    self.activate(child)
                    cfg = file_json(self.copies[child])
                    plain = file_json(self.copies[parent])
                    self.assertEqual(cfg["dns"], plain["dns"])
                    self.assertEqual([o for o in cfg["outbounds"] if o["tag"] != "dns"], plain["outbounds"])
                    self.assertEqual(
                        d.saved["modes"][child]["selected"], d.saved["modes"][parent]["selected"]
                    )
                    info = verify.inspect_mode(self.folder, child)
                    self.assertEqual(info["code"], "ready", info["detail"])
                    self.assertEqual(len(info["protected"]), total)
                    # A paired project samples only after a confirmed ordinary return and client exit.
                    self.app["TunModeItem"]["EnableTun"] = False
                    self.activate(parent)
                    with patch("single_core.stopped", return_value=True), patch.object(
                        verify, "listener", side_effect=Refused("synthetic client stopped")
                    ):
                        ref = verify.establish(self.folder, child)
                    self.app["TunModeItem"]["EnableTun"] = True
                    self.activate(child)
                    self.assertEqual(len(ref.values), total)
                    with self.assertRaisesRegex(Refused, "此模式无法确认去向"):
                        verify.compare(self.folder, child, ref)
                    self.assertFalse(self.asked)
                    self.assertEqual(file_json(sources.live_path(self.root)), cfg)
                    for tag in ref.values:
                        self.assertEqual(info["guardRows"][tag], (2, 4))
                        self.assertEqual(verify.unavailable(tag, info, ref), verify.UNPROVEN)
            self.assertEqual({m: publish.managed(self.folder)[m] for m in existing}, existing)


class FamilyChecks(unittest.TestCase):
    def test_real_default_both_families_and_unverified_state(self):
        from native_tun import check_routes, coverage, Families, NONE, PARTIAL, UNKNOWN, FULL

        self.assertEqual(coverage(["0.0.0.0/0", "2001:db8::/64"]), (FULL, PARTIAL))
        self.assertEqual(coverage(["::/1", "8000::/1"]), (NONE, FULL))
        self.assertEqual(coverage(["192.0.2.0/24", "::/0"]), (PARTIAL, FULL))
        for routes in (["2001::1/64"], ["0.0.0.0/0", "?"], ["::"], None, "0.0.0.0/0"):
            self.assertEqual(coverage(routes), (UNKNOWN, UNKNOWN))
        for v4, v6, global6, explicit, net6, ok in (
            (True, True, True, False, "", False),
            (True, True, True, False, "::/0", True),
            (True, False, False, False, "", True),
            (True, True, False, True, "2001:db8::/64", False),
            (True, True, False, True, "::/0", True),
            (True, True, False, False, "", True),
        ):
            args = (
                dict(EnableIPv6Address=explicit),
                dict(autoSystemRoutingTable=["0.0.0.0/0"] + ([net6] if net6 else [])),
                Families(v4, v6, global6, False),
            )
            if ok:
                check_routes(*args)
            else:
                self.assertRaisesRegex(Refused, "IPv6", check_routes, *args)
