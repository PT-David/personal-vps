"""End-to-end producer tests using real generated Custom files under TemporaryDirectory."""

import os
import shutil
import unittest
from copy import deepcopy
from unittest.mock import patch

import books
import editor
import nodes
import policy
import ppm_plan
import publish
import sources
import test_modes
from common import Refused, atomic, file_json
from test_plan33 import A, B, AH, SA, SB, SF, FOUR, catalog, key
from test_workbench import site, snapshot

NAMES = {A: "同名", B: "同名"}


def book(name, default, rules):
    item = policy.project()
    item.update(default=default, rules=rules)
    return dict(books.fields(books.prepare(item)), name=name, revision=1)


class Fixture:
    """Synthetic workbench IDs stay distinct from the two candidate PPM local-ID spaces."""

    def __init__(self):
        self.case = x = test_modes.Cases()
        try:
            x.setUp()
            self.folder = x.folder
            self.root = x.folder.parent
            self.listing = self.root / "线路清单.json"
            atomic(self.listing, catalog())
            x.add_nodes("3456")
            self.project = p = books.upgrade(x.p, x.folder)
            ids = {entry["source"]: nid for nid, entry in p["nodes"].items()}
            self.lc, self.home, self.h1, self.h2 = (ids[k] for k in "1256")
            self.refs = {ids[str(i)]: n for i, n in enumerate((1, 4, 8, 9, 5, 6), 1)}
            self.paths = dict(LC=self.lc, HOME=self.home)
            p.update(
                rule_sets={
                    SA: book("组b", "LC", [site("example.org", "HOME")]),
                    SB: book("组c", "HOME", [site("example.org", "LC")]),
                },
                modes={},
            )
            policy.put_mode(p, "日常 A", self.paths, A, rule_set=SA)
            policy.put_mode(p, "日常 B", self.paths, B, rule_set=SB)
            self.generate()
        except BaseException:
            x.doCleanups()
            raise

    def generate(self):
        publish.save(books.check(self.project), self.folder)
        self.draft = editor.Draft(self.folder)

    def new_line(self, tag, remote):
        row = dict(test_modes.profile(1), Port=30000 + remote, Remarks="样例 " + str(remote))
        item = nodes.candidate(nodes.from_profile(row, self.case.app), tag, row["Remarks"])
        nid = nodes.put(self.project, item, confirmed=True)
        self.refs[nid] = remote
        return nid

    def update(self):
        self.project["rule_sets"][SA] = book("组b", "HOME", [site("example.org", "LC")])
        self.project["rule_sets"][SA]["revision"] = 2
        self.generate()

    def binding(self):
        self.alt = self.new_line("LC", 7)
        self.project["modes"][A]["selected"]["LC"] = self.alt
        self.generate()

    def hop(self):
        policy.put_mode(self.project, "日常 A 跳跃", dict(LC=self.h1, HOME=self.h2), AH, rule_set=SA)
        self.generate()

    def four(self):
        p = self.project
        tags = ["x_" + key(800 + i) for i in range(4)]
        p["exits"] = {tag: "自定义线路 " + str(i + 1) for i, tag in enumerate(tags)}
        rows = [site("place" + str(i) + ".example", tag) for i, tag in enumerate(tags)]
        rows[:0] = [
            dict(site("place1.example", "block"), enabled=False),
            dict(site("private.example", "block"), domain=["domain:private.example"]),
        ]
        p["rule_sets"][SF] = book("四出口", tags[-1], rows)
        selected = {tag: self.new_line(tag, 10 + i) for i, tag in enumerate(tags)}
        policy.put_mode(p, "四地分流", selected, FOUR, rule_set=SF)
        self.generate()

    def daily(self):
        rows = [
            dict(enabled=True, network="udp", port="443", outboundTag="block"),
            dict(enabled=True, ruleType=1, ip=["192.168.0.0/16"], outboundTag="direct"),
            dict(enabled=True, ruleType=2, domain=["full:dns.example"], outboundTag="LC"),
            dict(enabled=True, ruleType=1, ip=["192.0.2.0/24", "2001:db8::/32"], outboundTag="HOME"),
            dict(enabled=True, ruleType=1, process=["sample.exe"], port="8080", outboundTag="LC"),
            site("example.org", "HOME"),
            dict(enabled=True, domain=["domain:mixed.example"], outboundTag="HOME"),
        ]
        self.project["rule_sets"][SA] = book("日常条件", "LC", rows)
        self.generate()

    def preview(self, mids=(A, B), *, new=True, names=None):
        import exchange

        self.session = session(self.folder)
        listing = exchange.read_catalog(self.listing)
        p = self.session.preview(mids, listing, aliases=names)
        choices = {k: key(self.refs[k]) for k in p.lines} if new else {}
        return self.session.preview(mids, listing, choices, aliases=names)

    def send(self, name, mids=(A, B), **kw):
        plan = self.preview(mids, **kw)
        path = self.root / name
        self.session.export(plan, path, confirmed=True)
        assert plan.blob == path.read_bytes()
        return ppm_plan.validate(plan.blob)


def session(folder):
    import exchange

    return exchange.Session(editor.Draft(folder))


@unittest.skipUnless(test_modes.CORE, "pinned core required")
class Export(unittest.TestCase):
    def setUp(self):
        self.x = x = Fixture()
        self.addCleanup(x.case.doCleanups)
        import exchange

        self.s = exchange.Session(x.draft)
        self.catalog = exchange.read_catalog(x.listing)
        self.choices = {x.lc: key(1), x.home: key(4)}

    def valid(self):
        return self.s.preview([A, B], self.catalog, self.choices, NAMES)

    def test_same_name_ab_confirm_fresh_exact_original_no_draft_or_external_calls(self):
        x = self.x
        before = snapshot(x.root)
        plan = self.s.preview([A, B])
        self.assertFalse(plan.blob)
        self.assertEqual(set(plan.missing), {x.lc, x.home})
        output = x.root / "文件.json"
        with (
            patch("subprocess.Popen", side_effect=AssertionError("no processes")),
            patch("socket.socket", side_effect=AssertionError("no sockets")),
            patch.object(sources, "reader", side_effect=AssertionError("no database")),
        ):
            plan = self.valid()
            self.assertTrue(plan.blob, plan.issues)
            self.assertRaises(Refused, self.s.export, plan, output, confirmed=False)
            self.assertEqual(snapshot(x.root), before)
            self.s.export(plan, output, confirmed=True)
            self.assertEqual(output.read_bytes(), plan.blob)
            again = x.preview([B, A], new=False)
        self.assertEqual(again.blob, plan.blob)
        doc = ppm_plan.validate(plan.blob)
        self.assertEqual([i["id"] for i in doc["ruleSets"]], [SA, SB])
        self.assertEqual([i["id"] for i in doc["combinations"]], [A, B])
        self.assertEqual([i["name"] for i in doc["combinations"]], ["同名"] * 2)
        for m in doc["combinations"]:
            self.assertEqual(m["revision"], 1)
            self.assertEqual(
                m["bindings"],
                dict(LC=dict(nodeId=key(1), kind="VLESS"), HOME=dict(nodeId=key(4), kind="VLESS")),
            )
        for nid, entry in x.project["nodes"].items():
            for item in (
                nid,
                entry["identity"],
                entry["alias"],
                entry["outbound"]["settings"]["address"],
            ):
                self.assertNotIn(item.encode(), plan.blob)
        self.assertTrue(all(snapshot(x.root)[k] == v for k, v in before.items()))

    def test_monotone_revisions_rollback_binding_only_rename_and_new_identity(self):
        x = self.x
        original = x.send("p1.json")
        x.update()
        second = x.send("p2.json", new=False)
        self.assertEqual(second["ruleSets"][1], original["ruleSets"][1])
        self.assertEqual(second["combinations"][1], original["combinations"][1])
        self.assertEqual(second["combinations"][0]["revision"], 2)
        self.assertEqual(second["combinations"][0]["ruleSetRevision"], 2)
        x.binding()
        third = x.send("p3.json")
        self.assertEqual(third["ruleSets"], second["ruleSets"])
        self.assertEqual(third["combinations"][1], second["combinations"][1])
        self.assertEqual(third["combinations"][0]["revision"], 3)
        self.assertEqual(third["combinations"][0]["bindings"]["LC"]["nodeId"], key(7))
        publish.rollback(x.folder)
        restored = x.send("p4.json", new=False)
        self.assertEqual(restored["combinations"][0], dict(second["combinations"][0], revision=4))
        x.project = deepcopy(publish.current(x.folder)[1])
        x.project["modes"][A]["name"] = "新名称"
        x.generate()
        renamed = x.send("p5.json", new=False)
        self.assertEqual(
            renamed["combinations"][0], dict(restored["combinations"][0], revision=5, name="新名称")
        )
        del x.project["modes"][A]
        replacement = policy.put_mode(x.project, "新名称", x.paths, rule_set=SA)
        x.generate()
        recreated = x.send("p6.json", [replacement], new=False)
        self.assertNotEqual(replacement, A)
        self.assertEqual(recreated["combinations"][0]["revision"], 1)
        self.assertEqual(
            len({d["projectId"] for d in (original, second, third, restored, renamed, recreated)}), 1
        )

    def test_shared_dependency_closure_and_cannot_reassign_existing_combo(self):
        x = self.x
        x.hop()
        initial = x.send("p1.json", [A, B, AH])
        x.update()
        partial = x.preview([A])
        self.assertFalse(partial.blob)
        self.assertIn("共享", str(partial.issues))
        updated = x.send("p2.json", [A, AH], new=False)
        self.assertEqual([i["revision"] for i in updated["combinations"]], [2, 2])
        by_id = {m["id"]: m for m in updated["combinations"]}
        self.assertEqual(by_id[AH]["bindings"]["HOME"]["kind"], "HY2-hop")
        original_b = next(m for m in initial["combinations"] if m["id"] == B)
        self.assertEqual(x.send("p3.json", [B], new=False)["combinations"][0], original_b)
        x.project["modes"][A]["rule_set"] = SB
        x.generate()
        moved = x.preview([A])
        self.assertFalse(moved.blob)
        self.assertIn("复制", str(moved.issues))

    def test_four_pure_custom_tags_suffix_block_and_disabled(self):
        x = self.x
        x.four()
        wire = x.send("four.json", [FOUR])
        labels = wire["ruleSets"][0]["policy"]["exits"]
        bindings = wire["combinations"][0]["bindings"]
        self.assertEqual(len(bindings), 4)
        self.assertEqual(set(labels), set(bindings))
        self.assertFalse(set(bindings) & {"LC", "HOME"})
        rules = wire["ruleSets"][0]["policy"]["rules"]
        self.assertFalse(rules[0]["enabled"])
        self.assertEqual(rules[1]["domain"], ["domain:private.example"])
        self.assertEqual(rules[1]["outboundTag"], "block")

    def test_unsupported_daily_and_draft_never_fill_in_from_a_different_version(self):
        x = self.x
        x.daily()
        blocked = x.preview()
        self.assertFalse(blocked.blob)
        self.assertEqual(len(blocked.issues), 6, blocked.issues)
        self.assertTrue(all("日常 A" in i for i in blocked.issues))
        d = x.draft
        d.select(SB)
        view = deepcopy(d.p)
        editor.edit_rule(view, site("draft-only.example", "HOME"))
        d.change(view)
        result = x.preview([B])
        self.assertFalse(result.blob)
        self.assertIn("草稿", str(result.issues))

    def test_catalog_replacement_host_replacement_protocol_duplicate_and_missing(self):
        import exchange

        x = self.x
        x.send("p1.json")
        original = catalog()
        for change in ("catalogId", "nodeId", "identityId", "kind", "name", "missing"):
            update = deepcopy(original)
            update["revision"] = 2
            if change == "catalogId":
                update["catalogId"] = key(555)
            elif change == "missing":
                update["nodes"].pop(0)
            else:
                update["nodes"][0][change] = dict(kind="HY2", name="另一条线路").get(change, key(999))
            atomic(x.listing, update)
            result = x.preview(new=False)
            self.assertFalse(result.blob)
            self.assertIn(x.lc, result.missing)
        original["nodes"][0]["name"] = "清单已变"
        atomic(x.listing, original)
        self.assertRaises(Refused, x.preview)
        atomic(x.listing, catalog())
        for wrong in (key(4), key(5), key(999), x.lc):
            p = session(x.folder).preview(
                [A, B], exchange.read_catalog(x.listing), {x.lc: wrong, x.home: key(4)}
            )
            self.assertFalse(p.blob)
        self.assertRaises(Refused, self.s.export, self.valid(), x.root / "changed.json", confirmed=True)

    def test_files_replaced_even_by_identical_bytes_during_preview_abort_without_overwrite(self):
        x = self.x
        plan = self.valid()
        for f in (
            x.listing,
            x.folder / "current.json",
            publish.current(x.folder)[0] / "import" / (A + ".json"),
        ):
            prior = f.read_bytes()
            other = f.with_suffix(".copy")
            other.write_bytes(prior)
            os.replace(other, f)
            before = snapshot(x.root)
            self.assertRaises(Refused, self.s.export, plan, x.root / "never.json", confirmed=True)
            self.assertEqual(snapshot(x.root), before)
            self.set_again()
            plan = self.valid()
        self.assertRaises(Refused, self.s.export, plan, x.listing, confirmed=True)
        self.assertRaises(Refused, self.s.export, plan, x.folder / "tools.json", confirmed=True)

    def set_again(self):
        import exchange

        self.s = session(self.x.folder)
        self.catalog = exchange.read_catalog(self.x.listing)

    def test_copy_requires_a_new_source_and_a_new_confirmation(self):
        import exchange

        x = self.x
        first = x.send("p1.json")
        other = x.root / "其他目录"
        shutil.copytree(x.folder, other)
        self.assertRaises(Refused, session, other)
        s = exchange.Session(editor.Draft(other), fork=True)
        self.assertFalse(s.preview([A], self.catalog).blob)
        plan = s.preview([A], self.catalog, self.choices)
        s.export(plan, x.root / "copy.json", confirmed=True)
        doc = file_json(x.root / "copy.json")
        self.assertNotEqual(doc["projectId"], first["projectId"])
        self.assertEqual(doc["combinations"][0]["revision"], 1)
        self.assertEqual(x.send("again.json"), first)
