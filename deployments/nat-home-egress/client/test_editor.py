"""P3D.3 invariants with fictitious profiles only. The event driver is in ../tests."""

import base64
import tempfile
import unittest
import uuid
from copy import deepcopy
from http.client import HTTPS_PORT
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote, urlencode

import common
import editor
import nodes
import policy
import publish
import test_modes
from common import Refused, packed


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
        self.assertIn("测试", editor.warnings(p)[5])
        self.assertIn("不同出口", editor.warnings(p)[5])
        editor.batch(p, [self.ids[-1]], p["rule_ids"], "top")
        issues = editor.warnings(p)
        self.assertIn("未放末尾", issues[1])
        self.assertIn("遮挡", issues[2])
        p["rules"][-1] = dict(enabled=True, outboundTag="block", port="1-65535")
        self.assertEqual(editor.insertion(p), len(p["rules"]))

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
