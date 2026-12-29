"""Regression for issue 22, using isolated synthetic v2rayN rows only."""

import base64
import sqlite3
import unittest
from contextlib import closing

from unittest.mock import patch
from urllib.parse import urlencode

import compose
import editor
import nodes
import publish
import sources
import test_modes
import test_sources19 as fx
import verification_ui
import verify_windows as verify
from common import Refused, atomic, decode, packed
from test_workbench import snapshot

MODES = packed(dict(GrpcMode="multi", XhttpMode="auto"))


def choice(core, kind=7):
    return dict(ConfigType=kind, CoreType=core)


@unittest.skipUnless(test_modes.CORE, "requires verified core")
class Library(unittest.TestCase):
    setUp = fx.Drift.setUp
    add_nodes = fx.Drift.add_nodes
    bind = fx.Drift.bind
    open_gui = fx.Drift.open_gui
    add_fixture = fx.Drift.add_fixture

    def set_core(self, index, value):
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            db.execute(
                "UPDATE ProfileItem SET CoreType=?, TransportExtra=? WHERE IndexId=?", (value, MODES, index)
            )
            db.commit()

    def settings(self, core):
        self.app["CoreTypeItem"] = [choice(core), choice(2, 2)]
        atomic(self.root / "guiConfigs/guiNConfig.json", self.app)

    def test_confirm_add_inherited_hy2_with_both_modes_to_existing_group(self):
        self.add_fixture()
        self.set_core("7", None)
        self.settings(2)
        before = snapshot(self.root)
        _, app, idle = self.open_gui()
        app.node_picker()
        picker = app.extra_picker
        picker.tree.selection_set("7")
        picker.assign_group("HOME")
        picker.done()
        idle()
        self.assertEqual(len(app.p["nodes"]), 7)
        self.assertEqual([n["exit"] for n in app.p["nodes"].values() if n["source"] == "7"], ["HOME"])
        self.assertFalse(nodes.audit(app.draft.project))
        self.assertEqual(snapshot(self.root), before)

    activate = fx.Drift.activate
    listener = fx.Drift.listener
    report = fx.Drift.report

    def test_global_change_blocks_only_the_dependent_mode_and_never_publishes(self):
        self.set_core("4", None)
        self.settings(2)
        self.activate(self.av)
        original = compose.generate(self.d.saved)
        self.assertFalse(nodes.audit(self.d.saved))
        self.settings(24)
        before = snapshot(self.root.parent)
        (change,) = nodes.audit(self.d.saved)
        self.assertEqual(change["modes"], [self.hy])
        self.assertIn("sing-box", packed(change["categories"]))
        self.assertIn("继承", packed(change["categories"]))
        self.assertEqual(compose.generate(self.d.saved, mid=self.av)[self.av], original[self.av])
        self.assertEqual(compose.generate(self.d.saved, mid=self.hop)[self.hop], original[self.hop])
        with self.assertRaisesRegex(Refused, "sing-box"):
            compose.generate(self.d.saved, mid=self.hy)
        with self.assertRaisesRegex(Refused, "sing-box"):
            self.d.plan()
        self.assertEqual(self.report()[0][self.av]["code"], "ready")
        self.assertEqual(snapshot(self.root.parent), before)
        self.activate(self.hy)
        rows, _ = self.report()
        self.assertEqual(rows[self.hy]["code"], "source")
        with patch("verify_windows.listener", return_value=self.listener()):
            self.assertRaises(Refused, verify.running, self.folder, self.hy)
        self.settings(2)
        self.assertEqual(self.report()[0][self.hy]["code"], "ready")
        self.assertEqual(compose.generate(self.d.saved), original)

    def test_batch_picker_keeps_existing_draft_on_second_failure_and_exports_only_states(self):
        self.add_fixture()
        extra = dict(
            test_modes.profile(3),
            IndexId="8",
            CoreType=None,
            Remarks="private-alias",
            TransportExtra=packed(dict(GrpcMode="private-mode", XhttpMode="auto")),
        )
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            db.execute(
                "INSERT INTO ProfileItem VALUES (" + ",".join("?" * len(extra)) + ")", tuple(extra.values())
            )
            db.commit()
        self.settings(24)
        root, app, idle = self.open_gui()
        app.draft.rename_set("草稿保留")
        before = snapshot(self.root.parent)
        app.node_picker()
        picker = app.extra_picker
        for i in ("7", "8"):
            picker.tree.selection_set(i)
            picker.assign_group("HOME")
        picker.accept.invoke()
        root.update()
        self.assertIn("第 2 个", app.error)
        self.assertIn("sing-box", app.error)
        self.assertEqual(root.grab_current().winfo_name(), "error")
        self.assertEqual(picker.tree.selection(), ("8",))
        self.assertEqual(len(app.p["nodes"]), 6)
        self.assertEqual(editor.Draft(self.folder).project, app.draft.project)
        self.assertEqual(snapshot(self.root.parent), before)
        report = packed(verification_ui.redacted(app))
        self.assertIn("继承", report)
        self.assertIn("sing-box", report)
        self.assertIn("GrpcMode", report)
        for secret in (
            extra["Address"],
            extra["Sni"],
            extra["Password"],
            extra["CertSha"],
            "private-alias",
            "private-mode",
            "auto",
        ):
            self.assertNotIn(secret, report)
        root.grab_current().destroy()
        picker.dialog.destroy()
        app.error = ""
        idle()
        self.settings(2)
        app.node_picker()
        picker = app.extra_picker
        picker.tree.selection_set(("7", "8"))
        picker.assign_group("HOME")
        picker.accept.invoke()
        idle()
        self.assertEqual(len(app.p["nodes"]), 8)
        self.assertEqual(set(publish.managed(self.folder)), self.first)

    def test_replacement_rechecks_on_confirmation_and_refresh_cannot_bypass_inheritance(self):
        self.add_fixture()
        self.set_core("7", None)
        self.settings(2)
        root, app, idle = self.open_gui()
        key = next(k for k, n in app.p["nodes"].items() if n["source"] == "4")
        before = snapshot(self.root.parent)
        app.refresh_nodes([(key, "7")])
        idle()
        prompt = root.grab_current()
        self.assertEqual(prompt.winfo_name(), "confirm")
        self.assertEqual(snapshot(self.root.parent), before)
        self.settings(24)
        before = snapshot(self.root.parent)
        prompt.accept.invoke()
        root.update()
        self.assertIn("来源改变", app.error)
        self.assertEqual(snapshot(self.root.parent), before)
        root.grab_current().destroy()
        prompt.destroy()
        app.error = ""
        self.assertRaisesRegex(Refused, "sing-box", app.refresh_nodes, [(key, "7")])
        self.settings(2)
        original = snapshot(self.root)
        app.refresh_nodes([(key, "7")])
        idle()
        root.grab_current().accept.invoke()
        idle()
        self.assertEqual(app.p["nodes"][key]["source"], "7")
        self.assertIn(key, app.p["modes"][self.hy]["selected"].values())
        self.assertEqual(snapshot(self.root), original)
        self.settings(24)
        self.assertRaisesRegex(Refused, "sing-box", app.refresh_nodes, [(key, "7")])

    def test_add_cannot_commit_a_stale_candidate_during_the_version_probe(self):
        self.during_probe("server")

    def test_add_cannot_commit_a_malformed_setting_during_the_version_probe(self):
        self.during_probe("settings")

    def during_probe(self, changed):
        self.add_fixture()
        _, app, _ = self.open_gui()
        original_check = sources.check_version

        self.set_core("7", None)
        self.settings(2)
        before = snapshot(self.folder)
        app.node_picker()
        picker = app.extra_picker
        picker.tree.selection_set("7")
        picker.assign_group("HOME")

        def change_during_check(location):
            original_check(location)
            if changed == "server":
                self.set_core("7", 24)
            else:
                # JSON 2.0 == 2 in Python but cannot populate a .NET enum.
                self.settings(2.0)

        with patch("sources.check_version", side_effect=change_during_check):
            with self.assertRaisesRegex(Refused, "期间.*已变"):
                picker.done()
            self.assertEqual(snapshot(self.folder), before)

    def test_invalid_json_cannot_be_treated_as_an_absent_core_selection(self):
        path = self.root / "guiConfigs/guiNConfig.json"
        for damaged in ("{", "[]", "null", '{"CoreTypeItem":[],"CoreTypeItem":null}', "{}"):
            path.write_text(damaged, encoding="utf8")
            self.assertRaisesRegex(Refused, "全局设置", sources.app_settings, self.root)

    def test_missing_database_column_is_not_a_nullable_core(self):
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            db.execute("ALTER TABLE ProfileItem RENAME COLUMN CoreType TO Missing")
            db.commit()
        row = sources.profiles(self.root, ["4"])["4"]
        self.assertRaisesRegex(Refused, "缺.*CoreType", nodes.from_profile, row, self.app)

    def test_standard_share_with_local_lookup_uses_the_candidate_not_the_active_custom(self):
        self.set_core("4", None)
        row = sources.profiles(self.root, ["4"])["4"]
        share = "hy2" + "://" + row["Password"] + "@" + row["Address"] + ":" + str(row["Port"])
        share += "/?" + urlencode(dict(sni=row["Sni"], pinSHA256=row["CertSha"]))

        def read():
            return nodes.from_text(share, self.app, self.root, location=self.p["location"])

        self.settings(24)
        self.assertRaisesRegex(Refused, "sing-box", read)
        self.set_core("4", 2)
        self.assertEqual(read(), nodes.from_profile(dict(row, CoreType=2), self.app))
        self.set_core("4", None)
        self.settings(2)
        self.assertEqual(read(), nodes.from_profile(row, self.app))


class EffectiveCore(unittest.TestCase):
    def setUp(self):
        self.app = dict(CoreBasicItem={}, HysteriaItem=dict(UpMbps=0, DownMbps=0))
        self.row = dict(test_modes.profile(3), CoreType=None, TransportExtra=MODES)
        self.explicit = dict(self.row, CoreType=2)

    def test_xray_precedence_default_and_case_insensitive_settings_match_native(self):
        expected = nodes.from_profile(dict(self.explicit, TransportExtra="{}"), self.app)
        for extra in ("{}", MODES, packed(dict(GrpcMode="mode")), packed(dict(xhttpMode="mode"))):
            for data in (
                {},
                dict(CoreTypeItem=None),
                dict(CoreTypeItem=[]),
                dict(CoreTypeItem=[choice(24, 2)]),
                dict(CoreTypeItem=[choice(24, 5), choice(2)]),
                dict(coretypeitem=[dict(configtype=7, coretype=2)]),
            ):
                with self.subTest(extra=extra, settings=data):
                    self.assertEqual(
                        nodes.from_profile(dict(self.row, TransportExtra=extra), dict(self.app, **data)),
                        expected,
                    )
            self.assertEqual(
                nodes.from_profile(
                    dict(self.explicit, TransportExtra=extra), dict(self.app, CoreTypeItem=[choice(24)])
                ),
                expected,
            )

    def test_unsupported_core_blocks_even_without_inactive_fields(self):
        for residual in ("{}", MODES):
            row = dict(self.row, TransportExtra=residual)
            for option, name in ((24, "sing-box"), (13, "mihomo"), (26, "Hysteria2")):
                for explicit in (True, False):
                    with self.subTest(core=name, explicit=explicit, residual=residual):
                        app = dict(self.app, CoreTypeItem=[choice(2, 2), choice(2 if explicit else option)])
                        with self.assertRaisesRegex(Refused, name) as error:
                            nodes.from_profile(dict(row, CoreType=option if explicit else None), app)
                        self.assertIn("节点指定" if explicit else "继承", str(error.exception))

    def test_unknown_or_ambiguous_settings_and_invalid_profile_never_fall_back(self):
        for value in ("", True, False, 2.0, "2", 0, 998, {}, []):
            self.assertRaisesRegex(
                Refused, "CoreType", nodes.from_profile, dict(self.row, CoreType=value), self.app
            )
        for value in (None, True, 4.0, "4", 3, 5):
            self.assertRaisesRegex(
                Refused, "ConfigVersion", nodes.from_profile, dict(self.row, ConfigVersion=value), self.app
            )
        for key in ("ConfigVersion", "CoreType"):
            row = self.row.copy()
            del row[key]
            self.assertRaisesRegex(Refused, "缺.*" + key, nodes.from_profile, row, self.app)
        for setting in (
            False,
            {},
            "broken",
            [None],
            [7],
            [{}],
            [dict(CoreType=2)],
            [dict(ConfigType=7)],
            [choice(None)],
            [choice(True)],
            [choice(2.0)],
            [choice("2")],
            [choice(0)],
            [choice(2, True)],
            [choice(2, "7")],
            [choice(2, 7.0)],
            [choice(2, 2**31)],
            [dict(choice(2), coreType=24)],
            [choice(24), choice(2)],
            [choice(2), choice(2)],
            [dict(choice(24), configType=5)],
        ):
            with self.subTest(setting=setting):
                self.assertRaisesRegex(
                    Refused,
                    "CoreTypeItem",
                    nodes.from_profile,
                    self.row,
                    dict(self.app, CoreTypeItem=setting),
                )
        self.assertRaisesRegex(
            Refused,
            "CoreTypeItem",
            nodes.from_profile,
            self.row,
            dict(self.app, CoreTypeItem=[], coreTypeItem=[choice(24)]),
        )

    def test_inheritance_does_not_relax_other_validations(self):
        app = dict(self.app, CoreTypeItem=[choice(2)])
        for field, value in (
            ("AllowInsecure", "true"),
            ("CertSha", ""),
            ("Password", ""),
            ("Network", "grpc"),
        ):
            self.assertRaises(Refused, nodes.from_profile, dict(self.row, **{field: value}), app)
        for option in ("GrpcMode", "XhttpMode"):
            for value in (0, False, [], {}, 1.2):
                self.assertRaisesRegex(
                    Refused,
                    "TransportExtra",
                    nodes.from_profile,
                    dict(self.row, TransportExtra=packed({option: value})),
                    app,
                )
        for extra in (
            dict(UnknownActive=False),
            dict(Host="private-mode"),
            dict(GrpcMode="ok", grpcmode="other"),
        ):
            with self.assertRaisesRegex(Refused, "TransportExtra") as error:
                nodes.from_profile(dict(self.row, TransportExtra=packed(extra)), app)
            self.assertNotIn("private-mode", str(error.exception))

    def test_nullable_core_omitted_by_inner_serializer_is_not_a_missing_sqlite_column(self):
        item = self.row.copy()
        item.pop("CoreType")
        for k in ("TransportExtra", "ProtoExtra"):
            item[k + "Obj"] = decode(item.pop(k))
        link = (
            "v2rayn" + "://hysteria2/" + base64.urlsafe_b64encode(packed(item).encode()).decode().rstrip("=")
        )
        with patch("sources.check_version") as check:
            self.assertEqual(
                nodes.from_text(link, self.app, location={"core": "fixture"}),
                nodes.from_profile(self.row, self.app),
            )
            self.assertTrue(check.called)
            self.assertRaisesRegex(
                Refused,
                "sing-box",
                nodes.from_text,
                link,
                dict(self.app, CoreTypeItem=[choice(24)]),
                location={"core": "fixture"},
            )

    def test_saved_hy2_editor_defaults_never_admit_an_active_or_unknown_option(self):
        # AddServerViewModel initializes these hidden controls when editing an existing HY2.
        proto = dict(VmessSecurity="auto", VlessEncryption="none", WgMtu=1280)
        transport = dict(GrpcMode="gun", XhttpMode="auto", RawHeaderType="none", KcpHeaderType="none")
        saved = dict(self.row, ProtoExtra=packed(proto), TransportExtra=packed(transport))
        expected = nodes.from_profile(self.row, self.app)
        self.assertEqual(nodes.from_profile(saved, self.app), expected)
        for bad in (
            dict(VmessSecurity="other"),
            dict(VlessEncryption="other"),
            dict(WgMtu=1280.0),
            dict(WgMtu=1480),
            dict(WgPublicKey="unknown"),
            dict(wgMtu=1280),
            dict(SalamanderPass="unknown"),
        ):
            self.assertRaises(
                Refused, nodes.from_profile, dict(saved, ProtoExtra=packed(dict(proto, **bad))), self.app
            )
        for bad in (
            dict(KcpHeaderType="other"),
            dict(KcpHeaderType=0),
            dict(KcpMtu=1280),
            dict(Host="unknown"),
        ):
            self.assertRaises(
                Refused,
                nodes.from_profile,
                dict(saved, TransportExtra=packed(dict(transport, **bad))),
                self.app,
            )
