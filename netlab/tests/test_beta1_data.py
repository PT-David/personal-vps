from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

LEGACY = """
CREATE TABLE profiles(id TEXT PRIMARY KEY, current_revision TEXT NOT NULL REFERENCES config_versions(id));
CREATE TABLE config_versions(id TEXT PRIMARY KEY, profile_id TEXT NOT NULL, created_utc TEXT NOT NULL, settings TEXT NOT NULL);
CREATE TABLE runs(id TEXT PRIMARY KEY, revision TEXT NOT NULL REFERENCES config_versions(id), mode TEXT NOT NULL,
    start_utc TEXT NOT NULL, end_utc TEXT, status TEXT NOT NULL, details TEXT NOT NULL DEFAULT '{}',
    application_bytes INTEGER, report TEXT);
CREATE TABLE samples(run_id TEXT NOT NULL REFERENCES runs(id), target TEXT NOT NULL,
    status TEXT NOT NULL, details TEXT NOT NULL, PRIMARY KEY(run_id,target));
"""


def old_database(root, version=2, *, broken=False):
    db = root / "data/netlab.sqlite3"
    db.parent.mkdir(parents=True, exist_ok=True)
    report = root / "reports/quick/2026-12-03/old.html"
    report.parent.mkdir(parents=True)
    report.write_text("<p>旧报告</p>", encoding="utf-8")
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.executescript(LEGACY)
        if version == 2:
            conn.executescript("CREATE TABLE app_state(key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                               "INSERT INTO app_state VALUES ('selected_profile','p1');")
        conn.execute(f"PRAGMA user_version={version}")
        stamp = "2026-12-03T00:00:00.000+00:00"
        for profile, device, line, node, protocol in (
            ("p1", "device1", "line1", "node1", " HY2 "),
            ("p2", "device1", "line2", "node2", "vless"),
            ("p3", "device2", "line3", "node3", " HY2 "),
        ):
            settings = {"name": line, "device_id": device, "line_id": line, "node_id": node,
                        "network_id": "wifi", "protocol": protocol, "tun": "off", "port": 10808}
            conn.execute("INSERT INTO config_versions VALUES(?,?,?,?)",
                         (profile + "-v1", profile, stamp, json.dumps(settings)))
            conn.execute("INSERT INTO profiles VALUES(?,?)", (profile, profile + "-v1"))
        for i, (profile, status, size) in enumerate((
            ("p1", "complete", 4_000_000), ("p2", "partial", 140), ("p3", "not_measured", None),
            ("p1", "cancelled", 19), ("p1", "running", None),
        )):
            revision = "missing" if broken and i == 0 else profile + "-v1"
            conn.execute(
                "INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?)",
                (f"r{i}", revision, "quick", stamp, stamp if i < 4 else None, status, "{}", size,
                 report.relative_to(root).as_posix() if i == 0 else None),
            )
            sample = {"target": "https_download", "actual_bytes": size, "status": status}
            if i == 0:
                sample.update(total_s=4.25, ttfb_s=0.4)
            conn.execute("INSERT INTO samples VALUES(?,?,?,?)",
                         (f"r{i}", "https_download", status, json.dumps(sample)))
    return db, report


class DataTests(unittest.TestCase):
    def test_upgrade_preserves_v2_and_indexes_existing_history(self):
        from storage import Store

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            old, html = old_database(root)
            store = Store(root)
            self.assertEqual(store.latest_profile()["id"], "p1")
            self.assertEqual(store.history({"device": "device1", "protocol": "hysteria2"})[0]["status"], "interrupted")
            self.assertEqual(len(store.history({"device": "device1", "protocol": "hysteria2"})), 3)
            self.assertEqual(store.history({"line": "line2", "status": "partial"})[0]["id"], "r1")
            self.assertEqual(store.history({"node": "node3", "revision": "p3-v1"})[0]["id"], "r2")
            self.assertEqual(store.history({"on_or_after": "2026-12-04T00:00:00+00:00"}), [])
            self.assertEqual(store.latest_report(), html.resolve())
            self.assertEqual(store.samples("r0")[0]["total_s"], 4.25)
            self.assertNotIn("total_s", store.samples("r2")[0])
            with closing(sqlite3.connect(old)) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 3)
                self.assertEqual(conn.execute("SELECT count(*) FROM runs").fetchone()[0], 5)
                self.assertEqual(conn.execute("SELECT count(*) FROM samples").fetchone()[0], 5)
            store.save_sample("r0", {"target": "https_download", "status": "ok", "actual_bytes": 12})
            self.assertEqual([s["actual_bytes"] for s in store.samples("r0")], [4_000_000, 12])
            self.assertEqual(len(list((root / "backups").glob("pre-v2-*.zip"))), 1)
            self.assertEqual(Store(root).latest_profile()["id"], "p1")
            self.assertEqual(len(list((root / "backups").glob("pre-v2-*.zip"))), 1)

    def test_bad_migration_leaves_original_database_untouched(self):
        from storage import Store

        with tempfile.TemporaryDirectory() as folder:
            db, html = old_database(Path(folder), broken=True)
            before = db.read_bytes()
            with self.assertRaises((ValueError, sqlite3.Error)):
                Store(folder)
            self.assertEqual(db.read_bytes(), before)
            self.assertEqual(html.read_text(encoding="utf-8"), "<p>旧报告</p>")

    def test_backup_restore_keeps_data_and_rejects_unsafe_or_damaged_files(self):
        from backup import create_backup, restore_backup
        from storage import Store

        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            old_database(base / "便携 数据")
            store = Store(base / "便携 数据")
            archive = create_backup(store.root, store.db)
            dest = base / "恢复 数据"
            restore_backup(archive, dest)
            restored = Store(dest)
            self.assertEqual(restored.history(), store.history())
            self.assertEqual(restored.latest_report().read_bytes(), store.latest_report().read_bytes())
            with self.assertRaises(ValueError):
                restore_backup(archive, dest)
            unsafe = base / "unsafe.zip"
            with ZipFile(archive) as original, ZipFile(unsafe, "w") as output:
                for name in original.namelist():
                    output.writestr(name, original.read(name))
                output.writestr("reports/quick/../../outside.html", "outside")
            damaged = base / "damaged.zip"
            with ZipFile(archive) as original, ZipFile(damaged, "w") as output:
                for name in original.namelist():
                    output.writestr(name, b"bad html" if name.endswith(".html") else original.read(name))
            for bad in (unsafe, damaged):
                with self.assertRaises(ValueError):
                    restore_backup(bad, base / "should-not-exist")
                self.assertFalse((base / "should-not-exist").exists())
            self.assertTrue(store.latest_report().is_file())

    def test_disabled_selection_and_replacement_keep_old_snapshot(self):
        from storage import Store

        with tempfile.TemporaryDirectory() as folder:
            old_database(Path(folder))
            store = Store(folder)
            old = store.latest_profile()
            store.set_active(old["id"], False)
            self.assertIsNone(store.latest_profile())
            self.assertEqual(len(store.profiles(active_only=True)), 2)
            store.set_active(old["id"], True)
            self.assertIsNone(store.latest_profile())
            store.select_profile(old)
            advanced = dict(old["settings"], node_id="new-node", device_id="replacement", nominal_down_mbps=100)
            new = store.save_profile(advanced, old)
            self.assertNotEqual(old["revision"], new["revision"])
            self.assertEqual(store.latest_profile()["settings"]["device_id"], "replacement")
            self.assertEqual(store.details("r0")["settings"]["device_id"], "device1")
            self.assertEqual(store.details("r0")["settings"]["node_id"], "node1")

    def test_migration_ddl_rolls_back_and_old_version_backup_restores(self):
        from unittest.mock import patch
        from backup import restore_backup
        from storage import Store

        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            root = base / "old"
            path, _ = old_database(root)

            def interrupted(conn, version):
                conn.execute("ALTER TABLE profiles ADD COLUMN interrupted INTEGER")
                raise sqlite3.OperationalError("interrupted migration")

            with patch("storage.upgrade", side_effect=interrupted), self.assertRaises(sqlite3.Error):
                Store(root)
            with closing(sqlite3.connect(path)) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 2)
                self.assertEqual([row[1] for row in conn.execute("PRAGMA table_info(profiles)")],
                                 ["id", "current_revision"])
            restored = restore_backup(next((root / "backups").glob("pre-v2-*.zip")), base / "rollback")
            with closing(sqlite3.connect(restored / "data/netlab.sqlite3")) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 2)
                self.assertEqual(conn.execute("SELECT application_bytes FROM runs WHERE id='r0'").fetchone()[0],
                                 4_000_000)

    def test_missing_report_is_preserved_as_missing_in_history_and_backups(self):
        from backup import create_backup, restore_backup
        from storage import Store

        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            _, report = old_database(base / "source")
            report.unlink()
            store = Store(base / "source")
            self.assertIsNone(store.latest_report())
            archive = create_backup(store.root, store.db)
            restored = Store(restore_backup(archive, base / "restored"))
            self.assertEqual(len(restored.history()), 5)
            self.assertIsNotNone(restored.details("r0")["report"])
            self.assertIsNone(restored.latest_report())
