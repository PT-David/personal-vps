"""Local profile snapshots and per-request history."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from probes import utc_now


SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles (
    id TEXT PRIMARY KEY,
    current_revision TEXT NOT NULL REFERENCES config_versions(id)
);
CREATE TABLE IF NOT EXISTS config_versions (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL,
    created_utc TEXT NOT NULL,
    settings TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    revision TEXT NOT NULL REFERENCES config_versions(id),
    mode TEXT NOT NULL,
    start_utc TEXT NOT NULL,
    end_utc TEXT,
    status TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '{}',
    application_bytes INTEGER,
    report TEXT
);
CREATE TABLE IF NOT EXISTS samples (
    run_id TEXT NOT NULL REFERENCES runs(id),
    target TEXT NOT NULL,
    status TEXT NOT NULL,
    details TEXT NOT NULL,
    PRIMARY KEY (run_id, target)
);
CREATE INDEX IF NOT EXISTS runs_revision ON runs(revision, start_utc);
"""


class Store:
    def __init__(self, directory):
        self.root = Path(directory).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = self.root / "netlab.sqlite3"
        with closing(self.connect()) as conn, conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                conn.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + "PRAGMA user_version = 1;\nCOMMIT;")
            elif version != 1:
                raise ValueError(f"数据库版本 {version} 需要新版 NetLab")

    def connect(self):
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def latest_profile(self):
        with closing(self.connect()) as conn:
            row = conn.execute(
                "SELECT c.id, c.profile_id, c.settings FROM profiles p "
                "JOIN config_versions c ON p.current_revision = c.id ORDER BY c.created_utc DESC, c.rowid DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        return {"id": row["profile_id"], "revision": row["id"], "settings": json.loads(row["settings"])}

    def save_profile(self, settings, previous):
        if previous and settings == previous["settings"]:
            return previous
        profile_id = previous["id"] if previous else uuid4().hex
        revision = uuid4().hex
        with closing(self.connect()) as conn, conn:
            conn.execute("INSERT INTO config_versions VALUES (?, ?, ?, ?)",
                         (revision, profile_id, utc_now(), json.dumps(settings, ensure_ascii=False)))
            conn.execute("INSERT INTO profiles VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET current_revision=excluded.current_revision",
                         (profile_id, revision))
        return {"id": profile_id, "revision": revision, "settings": settings}

    def begin_run(self, revision):
        run_id = uuid4().hex
        start = utc_now()
        with closing(self.connect()) as conn, conn:
            conn.execute("INSERT INTO runs(id, revision, mode, start_utc, status) VALUES (?, ?, 'quick', ?, 'running')",
                         (run_id, revision, start))
        return run_id, start

    def save_sample(self, run_id, sample):
        with closing(self.connect()) as conn, conn:
            conn.execute("INSERT INTO samples VALUES (?, ?, ?, ?)",
                         (run_id, sample["target"], sample["status"], json.dumps(sample, ensure_ascii=False)))

    def samples(self, run_id):
        with closing(self.connect()) as conn:
            return [json.loads(row[0]) for row in conn.execute(
                "SELECT details FROM samples WHERE run_id = ? ORDER BY rowid", (run_id,)
            )]

    def finish_run(self, run_id, status, details, report):
        with closing(self.connect()) as conn, conn:
            conn.execute("UPDATE runs SET end_utc = ?, status = ?, details = ?, application_bytes = ?, report = ? WHERE id = ?",
                         (utc_now(), status, json.dumps(details, ensure_ascii=False), details["application_bytes"],
                          report.relative_to(self.root).as_posix() if report else None, run_id))

    def previous_run(self, revision, run_id):
        with closing(self.connect()) as conn:
            return conn.execute(
                "SELECT start_utc, status, report FROM runs WHERE revision = ? AND id != ? AND report IS NOT NULL"
                " ORDER BY start_utc DESC, rowid DESC LIMIT 1",
                (revision, run_id),
            ).fetchone()

    def latest_report(self):
        with closing(self.connect()) as conn:
            for row in conn.execute("SELECT report FROM runs WHERE report IS NOT NULL ORDER BY start_utc DESC, rowid DESC"):
                path = self.root / row["report"]
                if path.is_file():
                    return path
        return None
