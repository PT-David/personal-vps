"""Local profile snapshots and per-request history."""
from contextlib import closing
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from uuid import uuid4

from probes import utc_now
from profiles import normalize_settings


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
CREATE TABLE IF NOT EXISTS app_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS runs_revision ON runs(revision, start_utc);
"""


class Store:
    def __init__(self, directory):
        self.root = Path(directory).resolve()
        (self.root / "data").mkdir(parents=True, exist_ok=True)
        self.db = self.root / "data" / "netlab.sqlite3"
        with closing(self.connect()) as conn, conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version in (0, 1):
                conn.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + "PRAGMA user_version = 2;\nCOMMIT;")
            elif version != 2:
                raise ValueError(f"数据库版本 {version} 需要新版 NetLab")

    def connect(self):
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def profiles(self):
        with closing(self.connect()) as conn:
            rows = conn.execute(
                "SELECT c.id, c.profile_id, c.settings FROM profiles p "
                "JOIN config_versions c ON p.current_revision = c.id "
                "LEFT JOIN app_state s ON s.key = 'selected_profile' AND s.value = p.id "
                "ORDER BY s.value IS NOT NULL DESC, c.created_utc DESC, c.rowid DESC"
            )
            return [{"id": row["profile_id"], "revision": row["id"],
                     "settings": normalize_settings(json.loads(row["settings"]))} for row in rows]

    def latest_profile(self):
        return next(iter(self.profiles()), None)

    def select_profile(self, profile):
        with closing(self.connect()) as conn, conn:
            self._select(conn, profile["id"])

    @staticmethod
    def _select(conn, profile_id):
        conn.execute("INSERT INTO app_state VALUES ('selected_profile', ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (profile_id,))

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
            self._select(conn, profile_id)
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


def import_alpha1(source, store):
    """Copy the legacy database snapshot and its referenced reports into an unused destination."""
    source = Path(source).resolve()
    old_db = source / "netlab.sqlite3"
    if not old_db.is_file():
        raise ValueError("找不到 alpha.1 数据库。")
    reports = store.root / "reports"
    migrated_reports = False
    with TemporaryDirectory(prefix=".netlab-import-", dir=store.root) as directory:
        staging = Path(directory)
        backup = staging / "snapshot.sqlite3"
        with closing(sqlite3.connect(old_db.as_uri() + "?mode=ro", uri=True)) as original, \
                closing(sqlite3.connect(backup)) as snapshot:
            original.backup(snapshot)
            if snapshot.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise ValueError("来源不是 alpha.1 数据库。")
            if snapshot.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("旧数据库完整性校验失败。")
            paths = snapshot.execute("SELECT DISTINCT report FROM runs WHERE report IS NOT NULL")
            for (report,) in paths:
                relative = PurePosixPath(report)
                if (relative.parts[:2] != ("reports", "quick") or relative.suffix != ".html"
                        or ".." in relative.parts or "\\" in report or PureWindowsPath(report).drive):
                    raise ValueError("旧报告路径无效。")
                old_report = (source / relative).resolve()
                if not old_report.is_relative_to(source / "reports") or not old_report.is_file():
                    raise ValueError("旧数据库中的报告缺失或报告路径无效，导入未写入任何数据。")
                copied = staging / relative
                copied.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(old_report, copied)
                if old_report.read_bytes() != copied.read_bytes():
                    raise ValueError("旧报告复制校验失败。")

        with closing(store.connect()) as conn:
            conn.execute("ATTACH DATABASE ? AS legacy", (str(backup),))
            conn.execute("BEGIN IMMEDIATE")
            try:
                if (reports.exists() or conn.execute(
                        "SELECT EXISTS(SELECT 1 FROM config_versions) OR EXISTS(SELECT 1 FROM runs)"
                ).fetchone()[0]):
                    raise ValueError("目标目录已有档案、历史或报告。请选择一个新的便携目录导入。")
                for table in ("config_versions", "profiles", "runs", "samples"):
                    conn.execute(f"INSERT INTO main.{table} SELECT * FROM legacy.{table}")
                if conn.execute("PRAGMA main.foreign_key_check").fetchone() is not None:
                    raise ValueError("旧档案和历史的关联校验失败。")
                if (staging / "reports").exists():
                    (staging / "reports").rename(reports)
                    migrated_reports = True
                conn.commit()
            except BaseException:
                conn.rollback()
                if migrated_reports:
                    reports.rename(staging / "reports")
                raise
