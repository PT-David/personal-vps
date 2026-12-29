"""P3D.3 invariants with fictitious profiles only. The event driver is in ../tests."""

import base64
import os
import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from copy import deepcopy
from http.client import HTTPS_PORT
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote, urlencode

import common
import compose
import editor
import history
import nodes
import policy
import publish
import sources
import test_modes
from common import Refused, atomic, file_json, packed


class Editing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "local"
        self.rows = [
            dict(id="dup", remarks="重复", enabled=True, network="udp", port="22340", outboundTag="block"),
            dict(id="dup", remarks="重复", enabled=True, ip=["192.0.2.0/24"], outboundTag="direct"),
            dict(remarks="媒体", enabled=True, domain=["domain:media.example"], outboundTag="原具名"),
            dict(
                remarks="办公",
                enabled=True,
                domain=["full:docs.example"],
                process=["editor.exe"],
                ruleType=1,
                outboundTag="proxy",
            ),
            dict(remarks="其余", enabled=True, network="udp,tcp", port="1-65535", outboundTag="proxy"),
        ]
        self.p, _ = editor.imported(
            policy.project(), self.rows, "原规则", "AsIs", {"原具名": "HOME"}, True, ident="base"
        )
        self.ids = self.p["rule_ids"][:]

    def test_probe_repair_preserves_unrelated_rows_and_sources(self):
        for extra, cause in (
            ({"enabled": False}, "停用"),
            ({"ruleType": 2}, "仅 DNS"),
            ({"outboundTag": "block"}, "阻断"),
            ({"outboundTag": "HOME"}, "家宽"),
            ({"network": "tcp,udp"}, "网络"),
            ({"port": "22340"}, "端口"),
            ({"protocol": ["tls"]}, "协议"),
            ({"inboundTag": ["mixed"]}, "入站"),
            ({"domain": ["full:" + policy.TARGETS["LC"], "full:shop.example"]}, "其他域名"),
            ({"ip": ["192.0.2.0/24"]}, "IP"),
            ({"process": ["editor.exe"]}, "进程"),
        ):
            with self.subTest(cause=cause):
                p = deepcopy(self.p)
                row = dict(enabled=True, domain=["full:" + policy.TARGETS["LC"]], outboundTag="LC")
                editor.edit_rule(p, {**row, **extra}, index=2)
                before = deepcopy(p)
                tags = {"mixed"}
                checks = editor.probe_checks(p, policy.target_positions(p, tags))
                self.assertIn(cause, checks["LC"]["reason"])
                self.assertEqual(checks["LC"]["matches"], [3])
                self.assertFalse(checks["HOME"]["matches"])
                draft, selected = editor.probe_draft(p, checks, tags)
                self.assertEqual(p, before)
                self.assertEqual(draft["rules"][2:], p["rules"])
                self.assertEqual(draft["rule_ids"][2:], p["rule_ids"])
                self.assertEqual(set(draft["rule_ids"][:2]), set(selected))
                self.assertTrue(all(draft["origins"][i] == o for i, o in p["origins"].items()))
                self.assertEqual(set(policy.target_positions(draft, tags)), set(policy.EXITS))
                self.assertTrue(
                    all(r["ruleType"] == 1 and len(r["domain"]) == 1 for r in draft["rules"][:2])
                )

    def test_probe_reuse_priority_comments_and_multiple_matches(self):
        p = self.p
        lc = dict(enabled=True, domain=["full:" + policy.TARGETS["LC"]], outboundTag="LC")
        home = dict(
            enabled=True, domain=["# test", "full:" + policy.TARGETS["HOME"]], outboundTag="HOME", ruleType=1
        )
        disabled = editor.edit_rule(p, dict(lc, enabled=False), index=0)
        first = editor.edit_rule(p, home, index=2)
        second = editor.edit_rule(p, lc, index=4)
        before = deepcopy(p)
        checks = editor.probe_checks(p, policy.target_positions(p, set()))
        self.assertEqual(checks["LC"]["matches"], [1, 5])
        draft, selected = editor.probe_draft(p, checks, set())
        self.assertEqual(before, p)
        # The existing HOME rule follows UDP-only traffic and is already safe for TCP/443.
        self.assertEqual(checks["HOME"]["action"], "keep")
        self.assertEqual(draft["rule_ids"], [second, disabled, self.ids[0], first, *self.ids[1:]])
        self.assertEqual(set(selected), {first, second})
        self.assertEqual(draft["origins"], p["origins"])
        self.assertEqual(policy.target_positions(draft, set()), {"LC": 1, "HOME": 3})
        # No new rows, even when the already valid pair is reversed or follows an inactive row.
        editor.batch(draft, [disabled], draft["rule_ids"], "top")
        self.assertEqual(policy.target_positions(draft, set()), {"LC": 1, "HOME": 3})
        checks = editor.probe_checks(draft, policy.target_positions(draft, set()))
        self.assertEqual(editor.probe_draft(draft, checks, set())[0], draft)

    def test_probe_preserves_default_dns(self):
        p = self.p
        end = editor.edit_rule(
            p, dict(enabled=True, network="tcp,udp", outboundTag="direct"), index=len(p["rules"])
        )
        for tag, d in policy.TARGETS.items():
            editor.edit_rule(
                p, dict(enabled=True, domain=["full:" + d], outboundTag=tag), index=len(p["rules"])
            )
        checks = editor.probe_checks(p, policy.target_positions(p, set()))
        self.assertIn("DNS", checks["HOME"]["reason"])
        draft, selected = editor.probe_draft(p, checks, set())
        self.assertEqual(draft["rule_ids"][-2:], [end, p["rule_ids"][-1]])
        self.assertEqual(len(draft["rules"]), len(p["rules"]) + 1)
        self.assertEqual(set(selected), set(draft["rule_ids"][:2]))
        self.assertEqual(set(policy.target_positions(draft, set())), set(policy.EXITS))

    def test_probe_never_moves_an_ip_branch_with_its_domain(self):
        p = self.p
        mixed = editor.edit_rule(
            p,
            dict(
                enabled=True, domain=["full:" + policy.TARGETS["LC"]], ip=["192.0.2.0/24"], outboundTag="LC"
            ),
            index=0,
        )
        home = editor.edit_rule(
            p, dict(enabled=True, domain=["full:" + policy.TARGETS["HOME"]], outboundTag="HOME"), index=1
        )
        # First GUI row emits two branches. HOME is third in the compiled policy.
        pos = policy.target_positions(p, set())
        self.assertEqual(pos, {"LC": 1})
        draft, selected = editor.probe_draft(p, editor.probe_checks(p, pos), set())
        self.assertEqual(draft["rule_ids"], [home, mixed, *self.ids])
        self.assertEqual(set(selected), {home, mixed})
        self.assertEqual(policy.target_positions(draft, set()), {"HOME": 1, "LC": 2})

    def test_remap_provenance_and_hidden_rows(self):
        p, ids = self.p, self.ids
        self.assertEqual(len(set(ids)), 5)
        self.assertRaises(Refused, editor.imported, policy.project(), self.rows, "原规则", "AsIs", {}, True)
        self.assertRaises(
            Refused,
            editor.imported,
            policy.project(),
            self.rows,
            "原规则",
            "AsIs",
            {"proxy": "HOME", "原具名": "HOME"},
            True,
        )
        previous = deepcopy(p)
        visible = ids[::2]
        self.assertRaises(Refused, editor.batch, p, [ids[1]], visible, "delete")
        self.assertRaises(Refused, editor.batch, p, ids, ids, "exit", "other")
        self.assertEqual(p, previous)
        editor.batch(p, [ids[4], ids[2]], visible, "up")
        self.assertEqual(p["rule_ids"], [ids[2], ids[1], ids[4], ids[3], ids[0]])
        editor.batch(p, [ids[2], ids[4]], visible, "down")
        self.assertEqual(p, previous)
        editor.batch(p, [ids[0], ids[2]], visible, "bottom")
        editor.batch(p, [ids[0], ids[2]], visible, "top")
        self.assertEqual(p, previous)
        editor.batch(p, [ids[2]], visible, "exit", "LC")
        src = p["origins"][ids[2]]
        self.assertEqual(
            (src["number"], src["original"], src["mapped"], src["source"], src["edited"]),
            (3, "原具名", "HOME", "原规则", True),
        )
        editor.batch(p, [ids[0], ids[2]], visible, "delete")
        self.assertEqual(p["rules"], [previous["rules"][i] for i in (1, 3, 4)])
        self.assertEqual(self.rows[2]["outboundTag"], "原具名")
        self.assertNotIn("origins", policy.export_rules(p))

    def test_draft_conflict_durable_undo(self):
        a, b = editor.Draft(self.folder), editor.Draft(self.folder)
        a.change(deepcopy(self.p))
        self.assertRaises(Refused, b.change, deepcopy(self.p))
        draft = deepcopy(self.p)
        editor.batch(draft, self.ids[:2], self.ids, "delete")
        a.change(draft)
        self.assertFalse(publish.state(self.folder)["active"])
        c = editor.Draft(self.folder)
        self.assertEqual(c.p, draft)
        c.undo()
        self.assertEqual(c.p, self.p)
        self.assertRaises(Refused, a.discard)
        self.assertEqual(editor.Draft(self.folder).p, self.p)
        c.discard()
        self.assertFalse(editor.Draft(self.folder).p["rules"])

    def test_draft_write_interruption(self):
        a = editor.Draft(self.folder)
        a.change(deepcopy(self.p))
        changed = deepcopy(self.p)
        editor.batch(changed, self.ids[:2], self.ids, "delete")
        with patch("common.os.replace", side_effect=OSError):
            self.assertRaises(OSError, a.change, changed)
        self.assertEqual(a.p, self.p)
        self.assertEqual(editor.Draft(self.folder).p, self.p)
        self.assertFalse(list(self.folder.glob("*.tmp")))
        with common.transaction(self.folder):
            self.assertRaises(Refused, a.change, changed)

    def test_new_priority_and_warnings(self):
        p = self.p
        rid = editor.edit_rule(
            p, dict(enabled=True, remarks="测试-代理", domain=["domain:media.example"], outboundTag="LC")
        )
        self.assertEqual(p["rule_ids"].index(rid), 4)
        self.assertEqual(p["rule_ids"][:4], self.ids[:4])
        self.assertNotIn("测试", editor.warnings(p)[5])
        self.assertIn("不同出口", editor.warnings(p)[5])
        editor.batch(p, [self.ids[-1]], p["rule_ids"], "top")
        issues = editor.warnings(p)
        self.assertIn("未放末尾", issues[1])
        self.assertIn("遮挡", issues[2])
        p["rules"][-1] = dict(enabled=True, outboundTag="block", port="1-65535")
        self.assertEqual(editor.insertion(p), len(p["rules"]))

    def test_rule_names_never_determine_risk_or_filter_count(self):
        p = deepcopy(self.p)
        for name in ("临时出口测试", "出口检测", "出口核对", "出口查询", "測試", "test"):
            with self.subTest(name=name):
                p["rules"][2]["remarks"] = name
                self.assertEqual(editor.warnings(p), {})

    def test_probe_messages_describe_comparison_without_changing_custom_rule(self):
        first, second = [
            dict(enabled=True, domain=["full:" + host], outboundTag=tag)
            for tag, host in policy.TARGETS.items()
        ]
        p = dict(self.p, rules=[first, second, *self.p["rules"]])
        self.assertFalse(editor.warnings(p))
        for change, cause in [
            (dict(port="20443"), "端口"),
            (dict(outboundTag="LC"), "莱卡云"),
            (dict(network="tcp"), "网络"),
            (dict(protocol=["tls"]), "协议"),
            (dict(inboundTag=["demo"]), "入站"),
        ]:
            with self.subTest(cause=cause):
                p["rules"][1] = dict(second, **change)
                original = deepcopy(p)
                warning = editor.warnings(p)[2]
                for label in ("内置", "对照", "家宽", cause, "可选出口验证"):
                    self.assertIn(label, warning)
                self.assertNotIn("不安全", warning)
                self.assertEqual(p, original)
        mixed = dict(second, ip=["geoip:private"])
        p["rules"] = [first, mixed, *self.p["rules"]]
        self.assertEqual(policy.target_positions(p, set()), {"LC": 1, "HOME": 2})
        self.assertFalse(editor.warnings(p))
        p["rules"] = [mixed, first, *self.p["rules"]]
        self.assertIn("IP", editor.warnings(p)[1])
        p["rules"] = [self.p["rules"][0], first, second]
        self.assertNotIn(3, editor.warnings(p))
        p["rules"][0] = dict(enabled=True, outboundTag="direct", domain=["domain:ipify.org"])
        self.assertIn("优先级", editor.warnings(p)[3])

    def test_shadow_hints_distinguish_shared_conditions_and_fallback(self):
        domain = dict(enabled=True, domain=["domain:media.example"], outboundTag="block")
        child = dict(enabled=True, domain=["full:www.media.example"], outboundTag="HOME")
        p = dict(self.p, rules=[domain, child])
        issue = editor.warnings(p)[2]
        for part in ["第 1 条", "遮挡", "阻断", "顺序"]:
            self.assertIn(part, issue)
        p["rules"] = [dict(domain, network="udp"), dict(child, network="tcp")]
        self.assertFalse(editor.warnings(p))
        p["rules"] = [dict(domain, port="53"), dict(child, port="80-100")]
        self.assertFalse(editor.warnings(p))
        p["rules"] = [dict(domain, protocol=["tls"]), child]
        self.assertIn("可能", editor.warnings(p)[2])
        p["rules"] = [dict(domain, enabled=False), child, dict(self.rows[-1], outboundTag="LC")]
        p["default"] = "HOME"
        self.assertEqual(set(editor.warnings(p)), {3})
        for part in ["默认", "家宽", "莱卡云", "端口"]:
            self.assertIn(part, editor.warnings(p)[3])
        p["rules"] = [dict(enabled=True, ip=["0.0.0.0/0", "::/0"], outboundTag="LC"), child]
        self.assertIn("可能", editor.warnings(p)[2])

    def test_rule_page_details_more_and_filtered_clear_confirmation(self):
        import gui

        name = "规则名" * 55
        row = self.p["rules"][3]
        row.update(remarks=name, protocol=["tls"], inboundTag=["demo"], port="8000-8010", network="tcp")
        root = gui.tk.Tk()
        app = gui.App(root, self.folder, auto=False)
        self.addCleanup(app.close)
        app.commit(deepcopy(self.p), "已保存草稿")
        app.tabs.select(2)
        root.geometry("910x590")
        root.update()
        book = app.book
        self.assertGreaterEqual(book.tree.winfo_height(), 90)
        for control in (book.generate, book.add_btn, book.delete_btn, book.more_btn):
            self.assertTrue(control.winfo_ismapped())
            self.assertGreaterEqual(control.winfo_width(), control.winfo_reqwidth())
        self.assertFalse(book.issues)
        self.assertIn("未匹配时走", book.msg.get())
        self.assertNotIn("AsIs", book.msg.get())
        self.assertNotIn("UTC", book.msg.get())
        book.query.set(name)
        book.tree.selection_set(self.ids[3])
        root.update()
        self.assertEqual(book.tree.get_children(), (self.ids[3],))
        self.assertEqual(book.delete_btn.cget("text"), "删除所选规则（1）")
        self.assertNotIn("→", book.detail.get())
        self.assertIn("预计", book.tree.heading("5")["text"])
        book.detail_btn.invoke()
        root.update()
        win = root.grab_current()
        content = win.contents.get("1.0", "end-1c")
        for label in (name, "full:docs.example", "editor.exe", "tls", "demo", "8000-8010", "tcp", "原规则"):
            self.assertIn(label, content)
        self.assertIn("disabled", win.contents.cget("state"))
        win.destroy()
        before = app.draft.token
        for confirm in (False, True):
            book.more_btn.invoke()
            root.update()
            win = root.grab_current()
            self.assertEqual(win.clear_btn.cget("text"), "清空可见规则（1）")
            win.clear_btn.invoke()
            root.update()
            prompt = root.grab_current()
            self.assertEqual(prompt.winfo_name(), "confirm")
            self.assertEqual(before, app.draft.token)
            if confirm:
                prompt.accept.invoke()
            else:
                prompt.destroy()
            root.update()
        self.assertEqual(app.p["rule_ids"], self.ids[:3] + self.ids[4:])
        book.undo()
        self.assertEqual(app.p["rule_ids"], self.ids)
        self.assertFalse(app.error)

    def test_offline_preview_is_conservative(self):
        p = self.p
        self.assertEqual(editor.preview_domain(p, "demo.example", 22340, "udp"), (1, "block"))
        self.assertEqual(editor.preview_domain(p, "media.example", 8080, "tcp"), (2, None))
        p["rules"][1]["enabled"] = False
        self.assertEqual(editor.preview_domain(p, "TV.MEDIA.EXAMPLE.", 8080, "tcp"), (3, "HOME"))
        self.assertEqual(editor.preview_domain(p, "other.example", 8080, "tcp"), (4, None))
        p["rules"][3]["domain"] = ["geosite:demo"]
        p["rules"][3].pop("process")
        self.assertEqual(editor.preview_domain(p, "other.example", 8080, "tcp"), (4, None))
        self.assertRaises(Refused, editor.preview_domain, p, "https://invalid.example/", 0, "tcp")


class Shares(unittest.TestCase):
    def setUp(self):
        self.app = dict(CoreBasicItem=dict(DefFingerprint="chrome"), HysteriaItem=dict(UpMbps=0, DownMbps=0))

    def test_default_port_percent_and_rejections(self):
        row = test_modes.profile(3)
        row["Port"] = HTTPS_PORT
        row["Password"] += "+%2F:!#&@?"
        base = "hy2" + "://" + quote(row["Password"], safe="") + "@" + row["Address"]
        params = dict(sni=row["Sni"], pinSHA256=row["CertSha"], fm=row["Finalmask"])
        name = "家宽 甲 +%2F"
        share = base + "/?" + urlencode(params) + "#" + quote(name, safe="")
        item = nodes.read_text(share, self.app)
        self.assertEqual(item["alias"], name)
        self.assertEqual(item["outbound"], nodes.from_profile(row, self.app))
        self.assertEqual(nodes.read_text(share.replace("hy2:", "hysteria2:"), self.app), item)
        for val in (
            "",
            "  ",
            share + "\r\n" + share,
            "https://example.org/sub",
            "invalid",
            base + ":0/?" + urlencode(params),
            base + "/?" + urlencode(params) + "&unknown=1",
            base + "/?" + urlencode(params) + "&sni=other",
            base + "/?" + urlencode(params) + "&insecure=1",
            base + "/?" + urlencode(dict(params, pcs="abc")),
            base + "/?" + urlencode(dict(params, pinSHA256="")),
            base + "/?" + urlencode(dict(params, security="none")),
            base + "/?" + urlencode(dict(params, fm="")),
            share + "%zz",
        ):
            with self.assertRaises(Refused) as caught:
                nodes.read_text(val, self.app)
            self.assertNotIn(row["Password"], str(caught.exception))
            self.assertNotIn(row["CertSha"], str(caught.exception))

    def test_inner_alias_no_secret_or_index(self):
        row = test_modes.profile(5)
        row["Remarks"] = row["Password"]
        row["ProtoExtraObj"] = common.decode(row.pop("ProtoExtra"))
        row["TransportExtraObj"] = common.decode(row.pop("TransportExtra"))

        def internal(p):
            return (
                "v2rayn"
                + "://hysteria2/"
                + base64.urlsafe_b64encode(packed(p).encode()).decode().rstrip("=")
            )

        item = nodes.read_text(internal(row), self.app)
        self.assertEqual(item["alias"], "")
        self.assertEqual(item["kind"], "HY2-hop")
        self.assertNotIn("IndexId", item["outbound"])
        stale = internal(dict(row, TransportExtraObj=dict(GrpcMode="multi", XhttpMode="auto")))
        self.assertRaisesRegex(Refused, "版本", nodes.read_text, stale, self.app)
        with patch("sources.check_version", side_effect=Refused("版本不匹配")):
            self.assertRaisesRegex(
                Refused, "版本不匹配", nodes.read_text, stale, self.app, location={"core": "fixture"}
            )
        with patch("sources.check_version") as check:
            self.assertEqual(nodes.read_text(stale, self.app, location={"core": "fixture"}), item)
            check.assert_called_once_with({"core": "fixture"})
        for bad in (
            dict(row, ConfigVersion=3),
            dict(row, Other=True),
            dict(row, AllowInsecure="true"),
            dict(row, CertSha=""),
            dict(row, Finalmask=packed(dict(udp=[{}]))),
        ):
            self.assertRaises(Refused, nodes.read_text, internal(bad), self.app)
        for name in (str(uuid.uuid4()), "https://invalid.example", row["Address"], "a\nb"):
            self.assertFalse(nodes.checked_alias(name, item["outbound"]))


@unittest.skipUnless(test_modes.CORE, "requires verified core")
class Publication(unittest.TestCase):
    add_nodes = test_modes.Cases.add_nodes

    def setUp(self):
        test_modes.Cases.setUp(self)
        self.add_nodes("3456")
        extras = policy.presets(self.p)
        refs = {self.vl: ("custom", self.path)}
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            for pos, mid in enumerate(extras):
                file = self.path.with_name(str(uuid.uuid4()) + ".json")
                key = "bound" + str(pos)
                db.execute(
                    "INSERT INTO ProfileItem(IndexId,Address,CoreType,ConfigType,Remarks) VALUES(?,?,2,2,?)",
                    (key, file.name, "example" + str(pos)),
                )
                refs[mid] = (key, file)
            db.commit()
        publish.save(self.p, self.folder)
        # Start with the original schema 3, before editing metadata was added.
        self.assertNotIn("rule_ids", publish.current(self.folder)[1])
        self.paths = {k: path for k, (ident, path) in refs.items()}
        self.choices = {k: ident for k, (ident, path) in refs.items()}
        for k, ob in compose.generate(self.p).items():
            atomic(self.paths[k], ob)
        self.original = self.files()
        self.state = publish.state(self.folder)
        self.new = deepcopy(self.p)
        self.new["rules"][2]["outboundTag"] = "HOME"

    def files(self):
        return {k: v.read_bytes() for k, v in self.paths.items()}

    def setup_plan(self):
        publish.enroll_many(self.folder, self.choices, True)
        diff = publish.plan(self.new, self.folder)
        self.assertEqual(set(diff["eligible"]), set(self.paths))
        self.assertEqual(publish.state(self.folder), self.state)
        return diff

    def test_upgrade_and_failed_build(self):
        a = editor.Draft(self.folder)
        self.assertFalse(a.dirty)
        self.assertEqual(a.p["nodes"], self.p["nodes"])
        self.assertEqual(a.p["modes"], {k: dict(v, rule_set=a.sid) for k, v in self.p["modes"].items()})
        self.assertEqual(a.p["rule_ids"], editor.Draft(self.folder).p["rule_ids"])
        changed = deepcopy(a.p)
        changed["rules"][0]["port"] = "invalid"
        a.change(changed)
        self.assertRaises(Refused, publish.plan, changed, self.folder)
        self.assertEqual(publish.state(self.folder), self.state)
        b = editor.Draft(self.folder)
        self.assertEqual(b.p, changed)
        b.undo()
        self.assertFalse(b.dirty)
        self.assertEqual(self.files(), self.original)
        self.assertNotIn("rule_ids", publish.current(self.folder)[1])

    def test_only_confirmed_subset_replaced(self):
        unauthorized = publish.plan(self.new, self.folder)
        self.assertFalse(unauthorized["eligible"])
        self.assertRaises(
            Refused, publish.update, self.new, self.folder, unauthorized, list(self.paths), True
        )
        self.assertEqual(self.files(), self.original)
        self.assertRaises(Refused, publish.enroll_many, self.folder, self.choices)
        self.assertRaises(
            Refused, publish.enroll_many, self.folder, dict(self.choices, wrong="unexpected"), True
        )
        self.assertEqual(publish.managed(self.folder), {})
        diff = self.setup_plan()
        self.assertRaises(Refused, publish.update, self.new, self.folder, diff, [self.vl])
        publish.update(self.new, self.folder, diff, [self.vl], True)
        self.assertNotEqual(self.files()[self.vl], self.original[self.vl])
        self.assertEqual(publish.scan(self.folder)[self.vl]["status"], "bound")
        for mid in self.paths.keys() - {self.vl}:
            self.assertEqual(self.files()[mid], self.original[mid])
            self.assertEqual(publish.scan(self.folder)[mid]["status"], "outdated")
        self.assertRaises(Refused, publish.update, self.new, self.folder, diff, [self.vl], True)
        retry = publish.plan(self.new, self.folder)
        self.assertEqual(set(retry["eligible"]), self.paths.keys() - {self.vl})
        publish.update(self.new, self.folder, retry, retry["eligible"], True)
        self.assertTrue(all(r["status"] == "bound" for r in publish.scan(self.folder).values()))
        final = self.files()
        publish.unbind(self.folder, [self.vl], True)
        self.assertNotIn(self.vl, publish.managed(self.folder))
        self.assertEqual(final, self.files())
        self.assertEqual(publish.scan(self.folder)[self.vl]["status"], "found")

    def test_failure_second_write_restores_all(self):
        diff = self.setup_plan()
        record = publish.managed(self.folder)
        attempts = []

        def fail_second(path, obj):
            if path in self.paths.values():
                attempts.append(path)
                self.assertEqual(len(list((self.folder / "backups").glob("*.json"))), 3)
                if len(attempts) == 2:
                    raise OSError("test write failure")
            atomic(path, obj)

        with patch("publish.atomic", side_effect=fail_second):
            self.assertRaisesRegex(
                Refused, "已恢复", publish.update, self.new, self.folder, diff, diff["eligible"], True
            )
        self.assertEqual(len(attempts), 2)
        self.assertEqual(self.files(), self.original)
        self.assertEqual(publish.state(self.folder), self.state)
        self.assertEqual(publish.managed(self.folder), record)
        self.assertFalse((self.folder / "pending.json").exists())

    def test_journal_and_external_change(self):
        diff = self.setup_plan()

        def stop_after_one(path, obj):
            atomic(path, obj)
            if path in self.paths.values():
                raise InterruptedWrite()

        class InterruptedWrite(BaseException):
            pass

        with patch("publish.atomic", side_effect=stop_after_one):
            self.assertRaises(
                InterruptedWrite, publish.update, self.new, self.folder, diff, diff["eligible"], True
            )
        self.assertTrue((self.folder / "pending.json").exists())
        self.assertRaisesRegex(Refused, "中断", history.preview, self.folder)
        self.assertEqual(len(list((self.folder / "backups").iterdir())), len(self.paths))
        self.assertRaises(Refused, publish.plan, self.new, self.folder)
        self.assertRaises(Refused, publish.recover, self.folder)
        changed = [k for k, data in self.files().items() if data != self.original[k]]
        self.assertEqual(len(changed), 1)
        path = self.paths[changed[0]]
        content = path.read_bytes()
        atomic(path, dict(external=True))
        self.assertRaises(Refused, publish.recover, self.folder, True)
        self.assertEqual(file_json(path), dict(external=True))
        self.assertRaisesRegex(Refused, "中断", history.preview, self.folder)
        path.write_bytes(content)
        publish.recover(self.folder, True)
        self.assertFalse((self.folder / "pending.json").exists())
        self.assertEqual(self.files(), self.original)
        self.assertEqual(publish.state(self.folder), self.state)
        plan = history.preview(self.folder)
        self.assertEqual(plan["drop_backups"], len(self.paths))
        history.cleanup(self.folder, plan, True)
        self.assertEqual(history.preview(self.folder)["backups"], 0)
        self.assertEqual(self.files(), self.original)
        self.assertTrue(all(row["status"] == "bound" for row in publish.scan(self.folder).values()))

    def test_drift_and_unshared_files(self):
        diff = self.setup_plan()
        alias = self.path.with_name(str(uuid.uuid4()) + ".json")
        os.link(self.path, alias)
        try:
            self.assertRaises(Refused, publish.update, self.new, self.folder, diff, diff["eligible"], True)
            self.assertEqual(self.files(), self.original)
            self.assertEqual(publish.scan(self.folder)[self.vl]["status"], "drift")
        finally:
            alias.unlink()
        publish.unbind(self.folder, [self.vl], True)
        self.assertRaises(Refused, publish.update, self.new, self.folder, diff, diff["eligible"], True)
        self.assertEqual(self.files(), self.original)

    def test_ambiguous_standard_hy2(self):
        original = sources.profiles(self.root, ["5"])["5"]
        params = urlencode(dict(sni=original["Sni"], pinSHA256=original["CertSha"]))
        value = (
            "hy2"
            + "://"
            + original["Password"]
            + "@"
            + original["Address"]
            + ":"
            + str(original["Port"])
            + "/?"
            + params
        )
        data = nodes.read_text(value, self.app, self.root)
        self.assertEqual(data["kind"], "HY2-hop")
        self.assertRaises(Refused, nodes.read_text, value, self.app)
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            duplicate = dict(original, IndexId="clone", Finalmask="")
            db.execute(
                "INSERT INTO ProfileItem VALUES (" + ",".join("?" * len(duplicate)) + ")",
                tuple(duplicate.values()),
            )
            db.commit()
        self.assertRaisesRegex(Refused, "多个原节点", nodes.read_text, value, self.app, self.root)
