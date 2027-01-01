"""Issue #6, stage 1. Only disposable client fixtures. No external requests."""

import sqlite3
import unittest
import uuid
from contextlib import closing
from copy import deepcopy
from ipaddress import IPv4Address
from pathlib import Path
from unittest.mock import patch

import books
import compose
import editor
import history
import policy
import publish
import sources
import test_modes
import verify_windows as verify
from common import Refused, atomic, file_json, packed


def site(domain, tag):
    return dict(enabled=True, ruleType=1, domain=["full:" + domain], outboundTag=tag)


def snapshot(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


class BookEditing(unittest.TestCase):
    def setUp(self):
        import tempfile

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve() / "书架"
        self.d = editor.Draft(self.folder)

    def test_duplicate_prefixes_remain_visible_even_with_similar_ids_and_literal_names(self):
        a, b, c = "a" * 32, "a" * 31 + "b", "c" * 32
        name = "甲｜乙·1.2"
        literal = "[aaaaaa] " + name
        project = {"rule_sets": {k: {"name": v} for k, v in ((a, name), (b, name), (c, literal))}}
        labels = books.labels(project)
        self.assertEqual(labels[c], literal)
        self.assertNotEqual(labels[a][:8], labels[b][:8])
        self.assertEqual(len(set(labels.values())), 3)
        self.assertTrue(all(labels[k].endswith(name) for k in (a, b)))
        self.assertEqual(labels, books.labels({"rule_sets": dict(reversed(project["rule_sets"].items()))}))

    def test_proposed_names_fit_before_saving_and_preserve_manual_names(self):
        p = policy.project()
        sid = "a" * 32
        rule_name = "测试规则" * 12
        self.assertEqual(len(rule_name), 48)
        for tag in policy.EXITS:
            for kind in ("VLESS", "HY2", "HY2-hop"):
                p["nodes"][tag + kind] = dict(exit=tag, kind=kind)
        original = deepcopy(p)
        options = editor.templates(p, sid, rule_name)
        self.assertEqual(len(options), 3)
        self.assertEqual(p, original)
        for option in options:
            self.assertNotIn("｜", option["name"])
            self.assertIn(rule_name, option["name"])
            policy.put_mode(p, option["name"], option["selected"], rule_set=sid)
        self.assertFalse(editor.templates(p, sid, rule_name))
        for kind in ("VLESS", "HY2"):
            chosen = {"LC": "LC" + kind, "HOME": "HOMEHY2-hop"}
            title = policy.suggest_mode_name(p, rule_name, chosen)
            self.assertIn(rule_name, title)
            self.assertIn(kind, title)
            self.assertIn("跳跃 HY2", title)
            self.assertNotIn("｜", title)
            policy.put_mode(p, title.swapcase(), chosen, rule_set=sid)
            other = policy.suggest_mode_name(p, rule_name, chosen)
            self.assertNotEqual(title[:8], other[:8])
            self.assertIn("跳跃 HY2", other)
            policy.put_mode(p, other, chosen, rule_set=sid)
        manual = "原名｜1.2·A" * 8
        self.assertEqual(len(manual), 64)
        mid = policy.put_mode(p, manual, chosen, rule_set=sid)
        for _ in range(2):
            copied = policy.copy_name(p["modes"], manual)
            policy.put_mode(p, copied, chosen, rule_set=sid)
        self.assertEqual(p["modes"][mid]["name"], manual)
        self.assertRaises(Refused, policy.put_mode, p, manual + "字", chosen)
        self.assertRaises(Refused, policy.put_mode, p, manual, chosen)

    def test_copy_reopen_undo_and_rename_are_local_to_the_chosen_set(self):
        d = self.d
        self.assertTrue(hasattr(d, "project"), "need a collection separate from the rule editor")
        a = d.sid
        p = deepcopy(d.p)
        editor.edit_rule(p, site("example.org", "HOME"))
        d.change(p)
        d.rename_set("日常")
        b = d.add_set("日常", copy=True)
        self.assertNotEqual(a, b)
        self.assertEqual(len(set(d.labels().values())), 2)
        p = deepcopy(d.p)
        editor.edit_rule(p, site("b.example.org", "block"))
        d.change(p)
        d.select(a)
        self.assertEqual(len(d.p["rules"]), 1)
        p = deepcopy(d.p)
        editor.edit_rule(p, site("a.example.org", "direct"))
        d.change(p)
        d = editor.Draft(self.folder)
        d.select(b)
        d.undo()
        self.assertEqual(d.p["rules"], [site("example.org", "HOME")])
        d.rename_set("社交")
        d.select(a)
        self.assertEqual(d.p["rules"][-1], site("a.example.org", "direct"))
        d.undo()
        self.assertEqual(d.p["rules"], [site("example.org", "HOME")])
        d.select(b)
        self.assertEqual(d.project["rule_sets"][b]["name"], "社交")
        self.assertEqual(set(policy.export_rules(d.p)), {"schema", "rules", "domainStrategy", "default"})
        self.assertEqual(policy.import_plan(policy.export_rules(d.p))[0], [site("example.org", "HOME")])
        c = d.add_set("新建")
        self.assertFalse(d.p["rules"])
        d.drop_set()
        self.assertNotIn(c, editor.Draft(self.folder).project["rule_sets"])


@unittest.skipUnless(test_modes.CORE, "requires verified core")
class Workbench(unittest.TestCase):
    add_nodes = test_modes.Cases.add_nodes

    def setUp(self, *, initial_entries=None):
        test_modes.Cases.setUp(self)
        self.add_nodes("56")
        self.p["rules"] = [site("example.org", "HOME")]
        (self.ah,) = policy.presets(self.p)
        self.av = self.vl
        # The original two modes were already bound under P3D.4.3.
        if initial_entries:
            initial_entries()
        self.old = publish.save(self.p, self.folder)["version"]
        self.copies = {}
        self.bind([self.av, self.ah])

    def bind(self, mids):
        root, _, _ = publish.current(self.folder)
        mapping = {}
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            for mid in mids:
                key = "i" + str(len(self.copies))
                path = self.path.with_name(str(uuid.uuid4()) + ".json")
                path.write_bytes((root / "import" / (mid + ".json")).read_bytes())
                db.execute(
                    "INSERT INTO ProfileItem(IndexId,Address,CoreType,ConfigType,Remarks) VALUES(?,?,2,2,?)",
                    (key, path.name, "same alias"),
                )
                mapping[mid] = key
                self.copies[mid] = path
            db.commit()
        publish.enroll_many(self.folder, mapping, True)

    def fresh(self):
        d = editor.Draft(self.folder)
        self.assertTrue(hasattr(d, "project"), "old projects must project to a stable first set")
        self.a = d.sid
        return d

    def pair(self):
        d = self.fresh()
        d.rename_set("日常")
        p = deepcopy(d.p)
        for mid, name in [(self.av, "智能｜日常｜VLESS"), (self.ah, "智能｜日常｜HY2 跳跃")]:
            policy.put_mode(p, name, p["modes"][mid]["selected"], mid)
        d.change(p)
        self.b = d.add_set("社交", copy=True)
        p = deepcopy(d.p)
        p["default"] = "HOME"
        editor.edit_rule(p, site("example.org", "LC"), p["rule_ids"][0])
        self.bv = policy.put_mode(p, "智能｜社交｜VLESS", p["modes"][self.av]["selected"])
        d.change(p)
        plan = d.plan({self.a, self.b})
        self.assertEqual(set(plan["changed"]), {self.bv})
        self.assertFalse(plan["eligible"])
        d.publish(plan, [], True)
        self.bind([self.bv])
        return d

    def test_legacy_read_is_non_mutating_and_migration_keeps_a_verified_original(self):
        original = snapshot(self.folder)
        old_files = snapshot(self.root)
        d = self.fresh()
        self.assertFalse(d.dirty)
        self.assertEqual(snapshot(self.folder), original)
        self.assertEqual({m["rule_set"] for m in d.project["modes"].values()}, {self.a})
        self.assertEqual(d.sid, editor.Draft(self.folder).sid)
        plan = d.plan()
        self.assertFalse(plan["changed"])
        self.assertFalse(d.publish(plan, [], True)["published"])
        self.assertEqual(publish.state(self.folder)["active"], self.old)
        d.rename_set("日常")
        backup = snapshot(self.folder / "original-v3")
        for file, data in original.items():
            self.assertEqual(backup[file], data)
        plan = d.plan()
        self.assertFalse(plan["eligible"])
        d.publish(plan, [], True)
        self.assertEqual(snapshot(self.root), old_files)
        self.assertEqual(publish.revision(self.folder, self.old)[1], self.p)
        self.assertEqual(publish.current(self.folder)[1]["schema"], 4)
        self.assertEqual(publish.rollback(self.folder), self.p)
        self.assertEqual(editor.Draft(self.folder).sid, self.a)
        self.assertEqual(snapshot(self.root), old_files)

    def test_three_requested_pairs_have_independent_outputs_and_no_secret_copies(self):
        d = self.pair()
        root, project, info = publish.current(self.folder)
        self.assertEqual(len(project["nodes"]), 4)
        self.assertEqual(set(info["files"]), {self.av, self.ah, self.bv})
        self.assertEqual(set(project["rule_sets"]), {self.a, self.b})
        self.assertNotIn('outbound"', packed(project["rule_sets"]))
        self.assertEqual(project["modes"][self.av]["selected"], project["modes"][self.bv]["selected"])
        for mid in (self.av, self.bv, self.ah):
            output = file_json(root / "import" / (mid + ".json"))
            self.assertEqual("udphop" in packed(output), mid == self.ah)
            expected = ("LC", "HOME") if mid == self.bv else ("HOME", "LC")
            self.assertEqual(output["outbounds"][0]["tag"], expected[1])
            self.assertEqual(
                output["routing"]["rules"][0],
                dict(type="field", domain=["full:example.org"], outboundTag=expected[0]),
            )
            d.select(project["modes"][mid]["rule_set"])
            for target, want in zip(
                ["example.org", "example.net", "www.example.org"], [expected[0], expected[1], expected[1]]
            ):
                self.assertEqual(editor.preview_domain(d.p, target, 80, "tcp")[1], want)
            self.assertRaises(Refused, d.drop_set)
        self.assertFalse(d.dirty)
        self.assertFalse(d.publish(d.plan(), [], True)["published"])
        self.assertEqual(publish.state(self.folder)["active"], root.name)

    def edit(self, d, sid, domain, tag):
        d.select(sid)
        p = deepcopy(d.p)
        editor.edit_rule(p, site(domain, tag))
        d.change(p)

    def test_only_a_is_published_while_b_has_an_unconfirmed_edit(self):
        d = self.pair()
        before = self.copies[self.bv].read_bytes()
        binding = publish.managed(self.folder)[self.bv]
        b = deepcopy(d.project["rule_sets"][self.b])
        self.edit(d, self.b, "pending.example.org", "block")
        self.edit(d, self.a, "news.example.org", "HOME")
        plan = d.plan()
        self.assertEqual(set(plan["changed"]), {self.av, self.ah})
        self.assertEqual(set(plan["eligible"]), {self.av, self.ah})
        self.assertFalse(plan["backlog"])
        d.publish(plan, [self.av], True)
        root, project, info = publish.current(self.folder)
        self.assertEqual(project["rule_sets"][self.b], b)
        self.assertEqual(project["rule_sets"][self.a]["revision"], 2)
        self.assertNotIn("pending.example.org", packed(project))
        self.assertEqual(publish.managed(self.folder)[self.bv], binding)
        self.assertEqual(self.copies[self.bv].read_bytes(), before)
        self.assertEqual((root / "import" / (self.bv + ".json")).read_bytes(), before)
        self.assertEqual(publish.scan(self.folder)[self.ah]["status"], "outdated")
        d = editor.Draft(self.folder)
        d.select(self.a)
        plan = d.plan()
        self.assertEqual(plan["backlog"], [self.ah])
        self.assertFalse(plan["changed"])
        self.assertFalse(d.publish(plan, [self.ah], True)["published"])
        self.assertEqual(publish.state(self.folder)["active"], root.name)
        self.assertTrue(all(rec["status"] == "bound" for rec in publish.scan(self.folder).values()))
        d.select(self.b)
        self.assertEqual(d.p["rules"][-1], site("pending.example.org", "block"))
        d.undo()
        self.assertFalse(d.dirty)
        self.edit(d, self.b, "reverse.example.org", "LC")
        plan = d.plan()
        self.assertEqual(plan["changed"], [self.bv])
        a = self.copies[self.av].read_bytes()
        d.publish(plan, [self.bv], True)
        self.assertEqual(self.copies[self.av].read_bytes(), a)
        self.assertNotEqual(self.copies[self.bv].read_bytes(), before)
        self.assertGreater(history.preview(self.folder, 1)["protected"], 1)

    def test_same_config_never_steals_an_existing_binding(self):
        d = self.fresh()
        p = deepcopy(d.p)
        third = policy.put_mode(p, "副本", p["modes"][self.av]["selected"])
        d.change(p)
        d.publish(d.plan(), [], True)
        self.assertEqual(publish.scan(self.folder)[third]["status"], "new")
        self.assertRaises(
            Refused, publish.enroll, self.folder, third, publish.managed(self.folder)[self.av]["id"], True
        )
        self.bind([third])
        self.assertNotEqual(
            publish.managed(self.folder)[third]["id"], publish.managed(self.folder)[self.av]["id"]
        )
        publish.unbind(self.folder, [self.av, third], True)
        options = publish.scan(self.folder)
        for mid in [self.av, third]:
            self.assertEqual(len(options[mid]["available"]), 2)
            self.assertTrue(options[mid]["ambiguous"])
        self.assertRaises(Refused, publish.enroll_many, self.folder, {self.av: "i0", third: "i0"}, True)
        self.assertNotIn(self.av, publish.managed(self.folder))

    def test_legacy_draft_undo_and_backups_survive_the_first_write(self):
        p = deepcopy(self.p)
        p["rules"].append(site("update.example.org", "direct"))
        publish.update(p, self.folder, publish.plan(p, self.folder), [self.av], True)
        p = editor.prepare(p)
        edited = deepcopy(p)
        editor.edit_rule(edited, site("draft.example.org", "block"))
        doc = dict(project=edited, base=publish.state(self.folder)["active"], utc=publish.now(), undo=p)
        atomic(self.folder / "draft.json", doc)
        before, original = snapshot(self.folder), snapshot(self.root)
        d = self.fresh()
        self.assertEqual(d.p["rules"], edited["rules"])
        self.assertEqual(before, snapshot(self.folder))
        with patch("migration.write_new", side_effect=PermissionError):
            self.assertRaises(PermissionError, d.undo)
        self.assertEqual(before, snapshot(self.folder))
        self.assertEqual(d.p["rules"], edited["rules"])
        d.undo()
        self.assertEqual(d.p["rules"], p["rules"])
        self.assertFalse(d.dirty)
        self.assertEqual(snapshot(self.root), original)
        saved = snapshot(self.folder / "original-v3")
        for file, data in before.items():
            self.assertEqual(saved[file], data)
        self.assertTrue(publish.apply(self.folder, self.av, True, True))
        self.assertTrue(publish.apply(self.folder, self.av, True))
        self.assertEqual(snapshot(self.root), original)

    def test_interruption_after_rebasing_restores_both_drafts_and_exact_copies(self):
        d = self.pair()
        self.edit(d, self.b, "never-published.example.org", "block")
        self.edit(d, self.a, "news.example.org", "HOME")
        previous, records = publish.state(self.folder), publish.managed(self.folder)
        doc = (self.folder / "draft.json").read_bytes()
        before = snapshot(self.root)
        plan = d.plan()

        class Stop(BaseException):
            pass

        def interrupt(path, data):
            if path.name == "current.json":
                raise Stop
            atomic(path, data)

        with patch("publish.atomic", side_effect=interrupt):
            self.assertRaises(Stop, d.publish, plan, [self.av, self.ah], True)
        self.assertRaises(Refused, history.preview, self.folder, 1)
        self.assertRaises(Refused, editor.Draft(self.folder).plan)
        publish.recover(self.folder, True)
        self.assertEqual(publish.managed(self.folder), records)
        self.assertEqual(publish.state(self.folder), previous)
        self.assertEqual(doc, (self.folder / "draft.json").read_bytes())
        self.assertEqual(before, snapshot(self.root))
        reopened = editor.Draft(self.folder)
        reopened.publish(reopened.plan({self.a}), [self.av, self.ah], True)
        self.assertEqual(reopened.pending(), ({self.b}, False))
        self.assertNotIn("never-published", packed(publish.current(self.folder)[1]))

    def test_preview_expires_on_any_concurrent_draft_edit(self):
        d = self.pair()
        self.edit(d, self.a, "news.example.org", "HOME")
        plan = d.plan()
        other = editor.Draft(self.folder)
        self.edit(other, self.b, "concurrent.example.org", "block")
        before = snapshot(self.folder), snapshot(self.root)
        self.assertRaises(Refused, d.publish, plan, [self.av], True)
        self.assertEqual(before, (snapshot(self.folder), snapshot(self.root)))
        self.assertRaises(Refused, d.undo)
        stale = other.plan()
        self.edit(other, self.a, "another.example.org", "direct")
        self.assertRaises(Refused, other.publish, stale, [], True)

    def test_layout_dns_defaults_protection_and_shared_node_scope(self):
        d = self.pair()
        before = compose.generate(d.project)
        d.select(self.b)
        p = deepcopy(d.p)
        p["domainStrategy"] = "IPIfNonMatch"
        editor.edit_rule(
            p, dict(enabled=True, ruleType=2, domain=["full:dns.example.org"], outboundTag="direct")
        )
        editor.edit_rule(p, dict(enabled=True, ruleType=1, network="tcp", port="80", outboundTag="block"))
        d.change(p)
        plan = d.plan()
        d.publish(plan, [self.bv], True)
        outputs = compose.generate(d.project)
        self.assertEqual(outputs[self.av], before[self.av])
        self.assertEqual(outputs[self.ah], before[self.ah])
        self.assertIn("dns.example.org", packed(outputs[self.bv]["dns"]))
        self.assertNotIn("dns.example.org", packed(outputs[self.av]["dns"]))
        self.assertEqual(outputs[self.bv]["routing"]["domainStrategy"], "IPIfNonMatch")
        self.assertEqual(outputs[self.bv]["inbounds"], before[self.bv]["inbounds"])
        self.assertEqual(outputs[self.bv]["routing"]["rules"][1]["outboundTag"], "block")
        p = deepcopy(d.p)
        nid = p["modes"][self.bv]["selected"]["LC"]
        p["nodes"][nid]["alias"] = "新名称"
        d.change(p)
        plan = d.plan(set(), shared=True)
        self.assertFalse(plan["changed"])
        self.assertEqual(set(plan["node_refs"][nid]), {self.av, self.bv})
        d.publish(plan, [], True)
        self.assertEqual(d.project["rule_sets"][self.b]["revision"], 2)
        self.assertEqual(d.project["rule_sets"][self.a]["revision"], 1)

    def test_long_lag_across_v3_v4_history_retry_restore_and_rollback(self):
        d = self.pair()
        held = publish.managed(self.folder)[self.ah]
        initial = self.copies[self.ah].read_bytes()
        for i in range(5):
            self.edit(d, self.a, f"news{i}.example.org", "HOME")
            d.publish(d.plan(), [self.av], True)
        current = publish.state(self.folder)
        before = snapshot(self.root)
        actual = Path.unlink

        def hold(path, *a, **kw):
            if path.parent.name == "cleanup" and path.name == "project.json":
                raise PermissionError
            return actual(path, *a, **kw)

        with patch.object(Path, "unlink", hold):
            self.assertRaises(Refused, history.cleanup, self.folder, history.preview(self.folder, 1), True)
        retry = history.preview(self.folder, 1)
        self.assertTrue(retry["pending_cleanup"])
        history.cleanup(self.folder, retry, True)
        self.assertEqual(history.preview(self.folder, 1)["free"], 0)
        self.assertEqual(before, snapshot(self.root))
        self.assertEqual(current, publish.state(self.folder))
        self.assertEqual(publish.managed(self.folder)[self.ah], held)
        self.assertEqual(publish.revision(self.folder, held["version"])[1]["schema"], 3)
        d = editor.Draft(self.folder)
        plan = d.plan()
        self.assertEqual(plan["backlog"], [self.ah])
        d.publish(plan, [self.ah], True)
        self.assertTrue(publish.apply(self.folder, self.ah, True, True))
        self.assertEqual(self.copies[self.ah].read_bytes(), initial)
        self.assertTrue(publish.apply(self.folder, self.ah, True))
        copies = snapshot(self.root)
        publish.rollback(self.folder)
        self.assertEqual(publish.state(self.folder)["active"], current["previous"])
        self.assertEqual(snapshot(self.root), copies)
        self.assertTrue(history.preview(self.folder, 1)["protected"])

    def open_gui(self):
        import time

        import gui

        root = gui.tk.Tk()
        app = gui.App(root, self.folder, auto=False)
        self.addCleanup(app.close)

        def idle():
            end = time.monotonic() + 20
            while time.monotonic() < end:
                root.update()
                if not app.busy:
                    self.assertFalse(app.error, app.error)
                    return
                time.sleep(0.03)
            self.fail("GUI did not return from local task")

        idle()
        return root, app, idle

    def test_rule_editor_previews_only_bound_modes_and_repair_targets_the_verified_set(self):
        self.pair()
        root, app, idle = self.open_gui()
        self.assertTrue(hasattr(app.book, "sets"), "select a rule set without changing the active Custom")
        app.book.choose(self.a)
        self.assertEqual(set(app.book.options.values()), {self.av, self.ah})
        before = snapshot(self.root), snapshot(self.folder)
        app.book.choose(self.b)
        self.assertEqual(set(app.book.options.values()), {self.bv})
        self.assertEqual(app.p["default"], "HOME")
        app.book.choose(self.a)
        self.assertEqual((snapshot(self.root), snapshot(self.folder)), before)
        self.activate(self.bv)
        app.pick.set(app.p["modes"][self.bv]["name"])
        with patch("verify_windows.listener", return_value=self.listener()):
            app.network()
            idle()
            win = root.grab_current()
            win.rule_btn.invoke()
            root.grab_current().accept.invoke()
            idle()
            self.assertEqual(app.draft.sid, self.b)
            self.assertEqual(len(app.p["rules"]), 3)
            self.assertEqual(len(app.draft.project["rule_sets"][self.a]["rules"]), 1)
            self.assertEqual(app.draft.plan()["changed"], [self.bv])
            app.book.undo()
            idle()
            self.assertFalse(app.draft.dirty)

    def listener(self):
        import time

        return ("127.0.0.1", 77, int((time.time() + 11644473640) * 1e7))

    def activate(self, mid):
        self.app["IndexId"] = publish.managed(self.folder)[mid]["id"]
        atomic(self.root / "guiConfigs/guiNConfig.json", self.app)
        atomic(sources.live_path(self.root), file_json(self.copies[mid]))

    def test_gui_publishes_a_without_suppressing_loaded_b_even_with_draft_b(self):
        d = self.pair()
        self.activate(self.bv)
        self.edit(d, self.b, "pending.example.org", "block")
        self.edit(d, self.a, "news.example.org", "HOME")
        root, app, idle = self.open_gui()
        with patch("verify_windows.listener", return_value=self.listener()):
            app.diagnose(False)
            idle()
            self.assertEqual(app.loaded.get(self.bv), "已匹配")
            app.generate()
            idle()
            scope = root.grab_current()
            self.assertEqual(scope.winfo_name(), "scope")
            scope.accept.invoke()
            idle()
            review = root.grab_current()
            self.assertEqual(review.winfo_name(), "publish")
            self.assertEqual(review.included, {self.ah, self.av})
            self.assertIn("本次", review.changes.item(self.av, "values")[2])
            self.assertNotIn("本次", review.changes.item(self.bv, "values")[2])
            review.toggle(self.ah)
            review.accept.invoke()
            idle()
            self.assertEqual(app.draft.pending(), ({self.b}, False))
            self.assertEqual(app.loaded.get(self.bv), "已匹配")
            self.assertEqual(app.scanned[self.bv]["status"], "bound")
            self.assertEqual(app.scanned[self.ah]["status"], "outdated")
            self.assertNotIn("pending.example", packed(publish.current(self.folder)[1]))
            self.assertEqual(verify.inspect_mode(self.folder, self.bv)["code"], "ready")
            app.copy_report()
            text = root.clipboard_get()
            self.assertNotIn("符合预期", text)
            self.assertNotIn(self.bv, text)
            self.assertNotIn("社交", text)

    def test_multiple_equal_files_are_never_preselected_by_the_ui(self):
        d = self.fresh()
        p = deepcopy(d.p)
        other = policy.put_mode(p, "相同的第二个组合", p["modes"][self.av]["selected"])
        d.change(p)
        d.publish(d.plan(), [], True)
        self.bind([other])
        publish.unbind(self.folder, [self.av, other], True)
        root, app, idle = self.open_gui()
        app.enroll()
        idle()

        def collect(w):
            if w.winfo_name() == "bindings":
                return w
            for child in w.winfo_children():
                found = collect(child)
                if found is not None:
                    return found

        table = collect(root.grab_current())
        self.assertEqual(len(table.get_children()), 4)
        self.assertFalse(table.selection())

    def test_first_generation_starts_at_one_and_noop_keeps_exact_draft_bytes(self):
        empty = self.folder.parent / "new"
        d = editor.Draft(empty)
        d.change(deepcopy(self.p))
        initial = d.publish(d.plan(), [], True)
        self.assertTrue(initial["published"])
        self.assertEqual(d.project["rule_sets"][d.sid]["revision"], 1)
        b = d.add_set("待定", copy=True)
        self.edit(d, b, "pending.example.org", "block")
        d.select(next(k for k in d.labels() if k != b))
        before = snapshot(empty)
        self.assertFalse(d.publish(d.plan(), [], True)["published"])
        self.assertEqual(snapshot(empty), before)
        self.assertEqual(editor.Draft(empty).pending(), ({b}, False))

    def test_edit_to_other_sets_combination_undo_does_not_cross_sets(self):
        d = self.pair()
        self.edit(d, self.a, "pending.example.org", "HOME")
        p = deepcopy(d.p)
        p["modes"][self.bv]["name"] = "改名"
        d.change(p)
        d = editor.Draft(self.folder)
        d.select(self.a)
        d.undo()
        self.assertEqual(d.project["modes"][self.bv]["name"], "改名")
        self.assertEqual(d.pending(), ({self.b}, False))
        d.select(self.b)
        d.undo()
        self.assertFalse(d.dirty)

    def test_corrupt_preexisting_migration_copy_blocks_first_conversion(self):
        d = self.fresh()
        backup = self.folder / "original-v3"
        backup.mkdir()
        atomic(backup / "index.json", {})
        before = snapshot(self.folder), snapshot(self.root)
        self.assertRaises(Refused, d.rename_set, "日常")
        self.assertEqual(before, (snapshot(self.folder), snapshot(self.root)))
        self.assertFalse(d.dirty)

    def test_shared_line_change_lists_only_actual_consumers_while_drafts_remain(self):
        import nodes

        d = self.pair()
        self.edit(d, self.b, "pending.example.org", "block")
        p = deepcopy(d.p)
        nid = p["modes"][self.av]["selected"]["LC"]
        ob = p["nodes"][nid]["outbound"]
        ob["settings"]["port"] = 20443
        nodes.put(p, nodes.candidate(ob, "LC", "备用"), nid, confirmed=True)
        d.change(p)
        d = editor.Draft(self.folder)
        plan = d.plan(set(), shared=True)
        self.assertEqual(set(plan["changed"]), {self.av, self.bv})
        self.assertEqual(set(plan["node_refs"][nid]), {self.av, self.bv})
        d.publish(plan, [self.av], True)
        self.assertEqual(d.pending(), ({self.b}, False))
        self.assertNotIn("pending.example", packed(publish.current(self.folder)[1]))
        d = editor.Draft(self.folder)
        d.select(self.b)
        d.undo()
        self.assertFalse(d.dirty)
        self.assertEqual(d.plan()["backlog"], [self.bv])
        self.assertEqual(d.p["nodes"][nid]["outbound"]["settings"]["port"], 20443)

    def test_pending_b_does_not_block_first_import_and_binding_of_a(self):
        d = self.pair()
        publish.unbind(self.folder, [self.av], True)
        self.edit(d, self.b, "pending.example.org", "block")
        root, app, idle = self.open_gui()
        app.rescan()
        app.paint_home(self.av)
        idle()
        self.assertTrue(app.quick_bind.winfo_manager())
        app.enroll()
        idle()
        root.grab_current().accept.invoke()
        idle()
        self.assertEqual(app.scanned[self.av]["status"], "bound")
        self.assertEqual(app.draft.pending(), ({self.b}, False))
        self.assertEqual(app.draft.token, d.token)

    def test_recheck_marker_separate_from_ready_b_and_redacted_result_after_publishing_a(self):
        test_modes.ordinary_process(self)
        self.pair()
        self.activate(self.bv)
        root, app, idle = self.open_gui()
        with patch("verify_windows.listener", return_value=self.listener()):
            app.diagnose(False)
            idle()
            app.tests[self.bv] = "符合预期"
            self.edit(app.draft, self.a, "news.example.org", "HOME")
            app.edited("已保存草稿")
            app.generate()
            idle()
            win = root.grab_current()
            if win.winfo_name() == "scope":
                win.accept.invoke()
                idle()
            root.grab_current().accept.invoke()
            idle()
            self.assertEqual(
                app.modes.item(self.bv, "values")[-3:], ("已写入", "正在使用，配置一致", "需重验")
            )
            app.copy_report()
            self.assertNotIn("符合预期", root.clipboard_get())
            self.assertIsNone(app.reference)

    def test_rebind_and_safe_delete_do_not_orphan_copies(self):
        d = self.pair()
        d.select(self.b)
        self.assertRaises(Refused, d.drop_set)
        p = deepcopy(d.p)
        p["modes"][self.bv]["rule_set"] = self.a
        d.change(p)
        d.select(self.b)
        d.drop_set()
        self.assertRaises(Refused, d.plan, {self.b})
        plan = d.plan({self.a, self.b})
        self.assertEqual(plan["changed"], [self.bv])
        original = publish.managed(self.folder)
        d.publish(plan, [self.bv], True)
        self.assertEqual(set(d.labels()), {self.a})
        self.assertEqual(original[self.bv]["id"], publish.managed(self.folder)[self.bv]["id"])
        self.assertEqual(publish.scan(self.folder)[self.bv]["status"], "bound")

    def test_auto_cleanup_accepts_only_exact_remaining_workspace(self):
        d = self.pair()
        history.configure(self.folder, history.preview(self.folder, 2), True, True)
        self.edit(d, self.b, "pending.example.org", "block")
        self.edit(d, self.a, "news.example.org", "HOME")
        result = d.publish(d.plan(), [self.av], True)
        before = snapshot(self.folder)[Path("draft.json")]
        cleaned = history.after_publish(self.folder, result)
        self.assertNotIn("warning", cleaned)
        self.assertEqual(before, snapshot(self.folder)[Path("draft.json")])
        self.edit(d, self.b, "other.example.org", "LC")
        self.assertIn("warning", history.after_publish(self.folder, result))
        self.assertEqual(d.token, editor.Draft(self.folder).token)

    def test_migrated_rollback_and_return_keep_newer_binding_and_its_version(self):
        self.pair()
        records = publish.managed(self.folder)
        files = snapshot(self.root)
        current = publish.state(self.folder)["active"]
        restored = publish.rollback(self.folder)
        self.assertEqual(restored["schema"], 3)
        self.assertNotIn(self.bv, restored["modes"])
        self.assertEqual(publish.managed(self.folder), records)
        history.cleanup(self.folder, history.preview(self.folder, 1), True)
        self.assertEqual(publish.revision(self.folder, current)[1]["schema"], 4)
        publish.rollback(self.folder)
        self.assertEqual(current, publish.state(self.folder)["active"])
        self.assertEqual(publish.managed(self.folder), records)
        self.assertTrue(all(m["status"] == "bound" for m in publish.scan(self.folder).values()))
        self.assertEqual(snapshot(self.root), files)

    def test_stale_discard_and_rollback_must_not_erase_another_sets_work(self):
        d = self.pair()
        self.edit(d, self.a, "one.example.org", "HOME")
        stale = editor.Draft(self.folder)
        self.edit(d, self.b, "two.example.org", "LC")
        before, files = snapshot(self.folder), snapshot(self.root)
        self.assertRaises(Refused, stale.reload, ignore_draft=True)
        self.assertRaises(Refused, publish.rollback, self.folder, workspace=stale)
        self.assertRaises(Refused, publish.rollback, self.folder, workspace=d)
        self.assertEqual(before, snapshot(self.folder))
        self.assertEqual(files, snapshot(self.root))

    def test_same_output_in_new_project_version_requires_new_reference(self):
        test_modes.idle_sampling(self)
        d = self.pair()
        with patch.object(verify, "reference", side_effect=[IPv4Address("192.0.2.12"), IPv4Address("198.51.100.1")]):
            ref = verify.establish(self.folder, self.bv)
        old, _, info = publish.current(self.folder)
        verify.check_baseline(ref, self.bv, old, info)
        with patch.object(verify, "query", side_effect=AssertionError("must fail before network")) as query:
            self.assertRaisesRegex(Refused, "其他组合", verify.compare, self.folder, self.av, ref)
            self.edit(d, self.a, "news.example.org", "HOME")
            d.publish(d.plan(), [self.av, self.ah], True)
            self.assertEqual(ref.config, publish.current(self.folder)[2]["files"][self.bv])
            self.assertRaisesRegex(Refused, "版本已改变", verify.compare, self.folder, self.bv, ref)
            query.assert_not_called()

    def test_unchanged_target_can_be_checked_while_another_set_is_pending(self):
        d = self.pair()
        self.edit(d, self.a, "news.example.org", "HOME")
        self.activate(self.bv)
        root, app, idle = self.open_gui()
        app.pick.set(app.p["modes"][self.bv]["name"])
        app.change_target()
        self.assertNotIn("disabled", app.advanced_test.state())
        before = snapshot(self.folder)
        with patch("verify_windows.listener", return_value=self.listener()):
            app.network()
            idle()
            win = root.grab_current()
            self.assertEqual(tuple(win.picker["values"]), (app.pick.get(),))
            self.assertEqual(app.validation["code"], "ready")
            self.assertEqual(before, snapshot(self.folder))

    def test_replaced_only_set_still_requires_explicit_removal_selection(self):
        import workbench_ui

        d = self.fresh()
        b = d.add_set("替代", copy=True)
        p = deepcopy(d.p)
        for m in p["modes"].values():
            m["rule_set"] = b
        d.change(p)
        d.select(self.a)
        d.drop_set()
        self.assertEqual(d.pending(), ({self.a, b}, False))
        root, app, idle = self.open_gui()
        workbench_ui.scope(app)
        idle()
        self.assertEqual(root.grab_current().winfo_name(), "scope")
        self.assertEqual(set(d.candidate({b}, False)["rule_sets"]), {self.a, b})
        self.assertEqual(set(d.candidate({self.a, b}, False)["rule_sets"]), {b})

    def test_posted_native_dropdown_does_not_break_timer_or_error_reporting(self):
        self.pair()
        root, app, idle = self.open_gui()
        app.tabs.select(2)
        idle()
        c = app.book.sets
        with patch("verification_ui.expire") as expire:
            root.tk.call("ttk::combobox::Post", c._w)
            root.update()
            try:
                self.assertTrue(app._grab_path().endswith(".popdown"))
                app.watch()
                expire.assert_not_called()
                app.failed(Refused("模拟菜单内错误"))
                self.assertIn("模拟菜单内错误", app.status.get())
                self.assertTrue(app._grab_path().endswith(".popdown"))
            finally:
                root.tk.call("ttk::combobox::Unpost", c._w)
                root.update()
            app.watch()
            expire.assert_called_once_with(app)

    def test_labels_only_disambiguate_duplicates_including_removed_sets(self):
        d = self.pair()
        self.assertEqual(d.labels()[self.a], "日常")
        saved = deepcopy(d.project)
        d.select(self.b)
        d.rename_set("日常")
        self.assertEqual(len(set(d.labels().values())), 2)
        self.assertTrue(
            all(v.startswith("[") and v.endswith(k[:6] + "] 日常") for k, v in d.labels().items())
        )
        del saved["rule_sets"][self.b]
        current = deepcopy(d.project)
        del current["rule_sets"][self.a]
        self.assertEqual(len(set(books.labels(current, saved).values())), 2)
        d.rename_set("社交")
        self.assertEqual(editor.Draft(self.folder).labels(), {self.a: "日常", self.b: "社交"})

    def test_long_duplicate_set_selection_and_mixed_mode_suggestions_in_the_ui(self):
        import workbench_ui
        from test_positions import find

        d = self.pair()
        title = "家用规则" * 12
        for sid in self.a, self.b:
            d.select(sid)
            d.rename_set(title)
        names = d.labels()
        old = deepcopy(d.project)
        before = snapshot(self.root), publish.managed(self.folder), publish.state(self.folder)
        root, app, idle = self.open_gui()
        root.geometry("940x630")
        app.tabs.select(2)
        idle()
        picker = app.book.sets
        self.assertNotEqual(names[self.a][:8], names[self.b][:8])
        for sid in self.a, self.b:
            picker.current(tuple(picker["values"]).index(names[sid]))
            picker.event_generate("<<ComboboxSelected>>")
            idle()
            self.assertEqual(app.draft.sid, sid)
            self.assertEqual(picker.get(), names[sid])
            self.assertEqual(picker.index("@1"), 0)
        self.assertEqual(app.draft.project, old)
        app.tabs.select(0)
        idle()
        for sid in self.a, self.b:
            app.mode("new")
            idle()
            win = root.grab_current()
            picker = find(win, "rule_set")
            picker.set(names[sid])
            self.assertFalse(find(win, "name").get())
            for key, kind in (("lc", "VLESS"), ("home", "HY2-hop")):
                combo = find(win, key)
                combo.set(next(label for label in combo["values"] if label.endswith(editor.KINDS[kind])))
            win.accept.invoke()
            idle()
            mid = app.mode_id()
            mode = app.p["modes"][mid]
            self.assertEqual(mode["rule_set"], sid)
            self.assertLessEqual(len(mode["name"]), 64)
            self.assertNotIn("｜", mode["name"])
            self.assertIn("VLESS", mode["name"])
            self.assertIn("跳跃 HY2", mode["name"])
            self.assertEqual(app.draft.project["rule_sets"][sid]["name"], title)
        app.mode("copy")
        idle()
        win = root.grab_current()
        suggested = find(win, "name").get()
        self.assertLessEqual(len(suggested), 64)
        self.assertIn("副本", suggested)
        win.accept.invoke()
        idle()
        self.assertEqual(app.p["modes"][app.mode_id()]["name"], suggested)
        app.mode("edit")
        idle()
        win = root.grab_current()
        manual = "原名｜1.2·A" * 8
        field = find(win, "name")
        field.delete(0, "end")
        field.insert(0, manual)
        win.accept.invoke()
        idle()
        self.assertEqual(app.p["modes"][app.mode_id()]["name"], manual)
        workbench_ui.edit_set(app, "copy")
        idle()
        win = root.grab_current()
        proposed = find(win, "name").get()
        self.assertLessEqual(len(proposed), 48)
        self.assertIn("副本", proposed)
        win.accept.invoke()
        idle()
        self.assertEqual(app.draft.labels()[app.draft.sid], proposed)
        self.assertEqual(
            (snapshot(self.root), publish.managed(self.folder), publish.state(self.folder)), before
        )

    def test_exit_checks_and_uncertain_preview_keep_actual_route_unchanged(self):
        p = policy.project()
        p["rules"] = [dict(site(host, tag), remarks="出口检测") for tag, host in policy.TARGETS.items()] + [
            dict(enabled=True, network="udp", port="443", outboundTag="block"),
            dict(enabled=True, ip=["geoip:private"], outboundTag="direct"),
            dict(enabled=True, domain=["geosite:private"], outboundTag="direct"),
            dict(enabled=True, port="0-65535", outboundTag="LC"),
        ]
        original = deepcopy(p)
        self.assertFalse(editor.warnings(p))
        text = editor.preview_message(p, None, "www.example.com", 443, "tcp")
        for part in ("离线无法确定", "第 4 条", "第 5 条", "若", "第 6 条", "莱卡云"):
            self.assertIn(part, text)
        self.assertIn("阻断", editor.preview_message(p, None, "www.example.com", 443, "udp"))
        self.assertEqual(p, original)
        p["rules"][0]["outboundTag"] = "direct"
        self.assertIn(1, editor.warnings(p))
        p["rules"][1]["process"] = ["sample.exe"]
        self.assertIn(2, editor.warnings(p))
