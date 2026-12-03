from contextlib import closing
from datetime import datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
import sys
import tempfile
import unittest
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backup import create_backup, restore_backup, validate_database
from diagnostics import read_analysis
from environment_ui import edit_environment
from profile_delete import clean_reports, compact_database, deletion_plan, remove_profile
from profile_ui import choose_profile, new_profile, prepare_variant
from run_context import effective_environment, parameter_id
from storage import Store
from terminal import Back, Terminal, columns


def scripted(commands, width=80):
    log = StringIO()
    return Terminal(StringIO(commands), log, width=width, height=25, plain=True), log


def setup_profiles(store):
    profiles = []
    for index in range(12):
        device = f"fixture-vps-{index // 4}"
        profile = store.save_profile({"name": f"演示线路 {index + 1:02}", "device_id": device,
                                      "device_name": f"测试 VPS {index // 4 + 1}", "line_id": f"line-{index}",
                                      "node_id": f"node-{index}", "hops": [f"node-{index}"],
                                      "port": 10808, "protocol": "hy2", "entry_allowed": False}, None)
        profiles.append(profile)
    return profiles


def record(store, original, environment, serial, *, variant=None, family=None, report=True):
    if variant:
        variant = {**variant, "revision": uuid4().hex}
    run_id, started = store.begin_run(original["revision"], environment=environment, variant=variant)
    sample = {"target": "https_download", "target_url": "https://speed.cloudflare.com/__down?bytes=4000000",
              "direction": "download", "method": "HTTPS / SOCKS5h / stdlib", "family": family,
              "status": "ok", "expected_bytes": 4_000_000, "actual_bytes": 4_000_000,
              "http": 200, "total_s": 4.0, "ttfb_s": 0.25, "mbps": 8}
    store.save_sample(run_id, sample)
    path = None
    if report:
        path = store.root / "reports" / "quick" / "2026-12-03" / f"101010-line0123abcd-{run_id}.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("合成报告", encoding="utf-8")
    store.finish_run(run_id, "complete", {"application_bytes": 4_000_000, "path_verification": "unknown"}, path)
    stamp = (datetime.now(timezone.utc) - timedelta(seconds=120 - serial)).isoformat()
    with closing(store.connect()) as conn, conn:
        conn.execute("UPDATE runs SET start_utc=? WHERE id=?", (stamp, run_id))
    return store.details(run_id), path


class Beta3Workflow(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = Store(Path(self.directory.name) / "便携测试目录")
        self.profiles = setup_profiles(self.store)

    def test_environment_overrides_and_reference_isolation(self):
        store, profiles = self.store, self.profiles
        self.assertEqual(len({p["settings"]["device_id"] for p in profiles}), 3)
        home = store.save_environment({"network_id": "home", "network_name": "家里 Wi-Fi", "tun": "off"})
        for index in range(5):
            record(store, profiles[0], home, index)
        original = record(store, profiles[1], home, 5)[0]
        override = edit_environment(store, scripted("1\ns\n")[0], once=True)
        self.assertEqual(override["tun"], "on")
        self.assertEqual(store.environment(), home)
        for index, profile in enumerate(profiles[:2], 6):
            run, _ = record(store, profile, override, index)
            self.assertEqual(effective_environment(run)["tun"], "on")
            self.assertEqual(run["details"]["mode"], "explicit_socks")
        self.assertEqual(effective_environment(store.details(original["id"]))["tun"], "off")
        record(store, profiles[0], home, 8, family="IPv4")
        renamed = store.save_profile({**profiles[0]["settings"], "name": "改标签", "nominal_down_mbps": 300},
                                     profiles[0])
        current, _ = record(store, renamed, home, 9)
        data = read_analysis(store, current, store.samples(current["id"]))
        self.assertEqual(data["mode"], "declared")
        self.assertEqual(data["historical"]["count"], 5)
        self.assertEqual(data["retention_percent"], 100)
        self.assertIsNone(data["grade"])
        self.assertNotIn("family", effective_environment(current))

    def test_profile_search_copy_variant_and_vps_are_independent(self):
        store, profiles = self.store, self.profiles
        ui, log = scripted("f\n01\n1\n", 46)
        source = choose_profile(store, ui)
        self.assertEqual(source["id"], profiles[0]["id"])
        self.assertTrue(all(columns(line) <= 46 for line in log.getvalue().splitlines()))
        current = store.latest_profile()
        ui, _ = scripted("CS 变体\n1\n1\n3\n25\n4\nauto\n0\n2\n")
        variant = prepare_variant(store, ui, source)
        self.assertEqual(variant["settings"]["hy2_up_mbps"], 25)
        self.assertEqual(variant["settings"]["hy2_down_mbps"], "auto")
        self.assertEqual(variant["settings"]["device_id"], source["settings"]["device_id"])
        self.assertEqual(variant["settings"]["node_id"], source["settings"]["node_id"])
        self.assertEqual(store.latest_profile()["id"], current["id"])
        self.assertNotEqual(parameter_id(variant["settings"]), parameter_id(source["settings"]))
        ui, _ = scripted("1\n3\n0\n4\n-\n0\n2\n")
        temporary = prepare_variant(store, ui, source, temporary=True)
        run, _ = record(store, source, store.environment(), 0, variant=temporary)
        self.assertEqual(run["settings"]["hy2_up_mbps"], 0)
        self.assertIsNone(run["settings"]["hy2_down_mbps"])
        self.assertTrue(run["details"]["temporary_variant"])
        self.assertNotIn(temporary["revision"], [item["revision"] for item in store.profiles()])
        self.assertEqual(store.latest_profile()["id"], current["id"])
        ui, _ = scripted("新 VPS 档案\n2\n1\n新测试 VPS\n2\n")
        separate = prepare_variant(store, ui, source)
        self.assertNotEqual(separate["settings"]["device_id"], source["settings"]["device_id"])
        self.assertNotEqual(separate["settings"]["line_id"], source["settings"]["line_id"])
        ui, _ = scripted("取消用副本\n0\n")
        with self.assertRaises(Back):
            prepare_variant(store, ui, source)
        self.assertEqual(len(store.profiles()), 14)
        ui, _ = scripted("新建\n2\n10808\n1\n")
        fresh = new_profile(store, ui)
        self.assertNotEqual(fresh["settings"]["device_id"], current["settings"]["device_id"])

    def test_delete_scopes_backup_retry_and_space(self):
        store, profiles = self.store, self.profiles
        environment = store.environment()
        subject = profiles[0]
        run, file = record(store, subject, environment, 0)
        shared_run, shared_file = record(store, subject, environment, 1)
        keep_run, _ = record(store, profiles[1], environment, 2, report=False)
        with closing(store.connect()) as conn, conn:
            conn.execute("UPDATE runs SET report=? WHERE id=?", (shared_run["report"], keep_run["id"]))
        saved = create_backup(store.root, store.db)
        store.select_profile(subject)
        store.set_active(subject["id"], False)
        self.assertIsNone(store.latest_profile())
        self.assertIsNotNone(store.details(run["id"]))
        store.set_active(subject["id"], True)
        store.select_profile(subject)
        with closing(store.connect()) as conn:
            plan = deletion_plan(store, conn, subject["id"])
        from unittest.mock import patch
        with patch.object(Path, "unlink", side_effect=PermissionError("locked")):
            self.assertEqual(remove_profile(store, subject["id"], plan, permanent=True), 1)
        self.assertTrue(file.is_file())
        self.assertIsNone(store.latest_profile())
        self.assertIsNone(store.details(run["id"]))
        self.assertEqual(clean_reports(store), 0)
        self.assertFalse(file.exists())
        self.assertTrue(shared_file.is_file())
        self.assertIsNotNone(store.details(keep_run["id"]))
        normal = profiles[1]
        with closing(store.connect()) as conn:
            plan = deletion_plan(store, conn, normal["id"])
        remove_profile(store, normal["id"], plan)
        self.assertIsNotNone(store.details(keep_run["id"]))
        self.assertGreaterEqual(compact_database(store), 0)
        with closing(store.connect()) as conn:
            validate_database(conn)
        recovery = restore_backup(saved, store.root.with_name("独立恢复 目录"))
        self.assertIsNotNone(Store(recovery).details(run["id"]))
