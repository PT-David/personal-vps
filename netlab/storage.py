"""SQLite snapshots, stable sample IDs, and local history."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from uuid import uuid4

from backup import create_backup, copy_database, report_path, validate_database
from probes import utc_now
from profiles import normalize_settings
from run_context import INGRESS_PREFERENCES, TUN, ingress_mode, parameter_id, recorded_ingress, replay_environment, replay_profile


VERSION = 4
BASE = """
CREATE TABLE profiles (
    id TEXT PRIMARY KEY,
    current_revision TEXT NOT NULL REFERENCES config_versions(id),
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1))
);
CREATE TABLE config_versions (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL,
    created_utc TEXT NOT NULL,
    settings TEXT NOT NULL
);
CREATE TABLE runs (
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
"""
SAMPLES = """
CREATE TABLE samples (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id),
    target TEXT NOT NULL,
    status TEXT NOT NULL,
    details TEXT NOT NULL
);
CREATE INDEX samples_run ON samples(run_id, id);
"""
HISTORY = """
CREATE TABLE IF NOT EXISTS app_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE revision_index (
    revision TEXT PRIMARY KEY REFERENCES config_versions(id),
    device TEXT, network TEXT, line TEXT, node TEXT, protocol TEXT
);
CREATE INDEX IF NOT EXISTS runs_revision ON runs(revision, start_utc);
CREATE INDEX runs_started ON runs(start_utc);
"""
MONITOR = """
CREATE TABLE monitor_sessions (
    id TEXT PRIMARY KEY,
    started_utc TEXT NOT NULL,
    ended_utc TEXT,
    status TEXT NOT NULL,
    context TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE monitor_samples (
    id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES monitor_sessions(id) ON DELETE CASCADE,
    utc TEXT NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX monitor_samples_time ON monitor_samples(session_id, utc, id);
CREATE INDEX monitor_sessions_time ON monitor_sessions(started_utc);
"""
DIMENSIONS = {"device": "device_id", "network": "network_id", "line": "line_id", "node": "node_id", "protocol": "protocol"}
RUN_COLUMNS = (
    "SELECT r.*, c.profile_id, c.settings, v.device, "
    "CASE WHEN json_type(r.details, '$.environment') IS NOT NULL "
    "THEN json_extract(r.details, '$.environment.network_id') ELSE v.network END AS network, "
    "COALESCE(json_extract(r.details, '$.environment.tun'), json_extract(c.settings, '$.tun')) AS tun, "
    "COALESCE(json_extract(r.details, '$.entry_method'), CASE WHEN "
    "json_extract(r.details, '$.mode')='explicit_http_connect' THEN 'http_connect' ELSE 'socks5' END) AS ingress, "
    "v.line, v.node, v.protocol "
    "FROM runs r JOIN config_versions c ON c.id = r.revision JOIN revision_index v ON v.revision = r.revision"
)


def statements(conn, schema):
    for statement in schema.split(";"):
        if statement.strip():
            conn.execute(statement)


def index_revision(conn, revision, settings):
    values = normalize_settings(settings)
    conn.execute("INSERT INTO revision_index VALUES (?, ?, ?, ?, ?, ?)",
                 (revision, *(values.get(key) for key in DIMENSIONS.values())))


def upgrade(conn, old_version):
    if old_version == 0:
        statements(conn, BASE + SAMPLES + HISTORY)
    elif old_version in (1, 2):
        conn.execute("ALTER TABLE profiles ADD COLUMN active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1))")
        conn.execute("ALTER TABLE samples RENAME TO old_samples")
        statements(conn, SAMPLES + HISTORY)
        conn.execute("INSERT INTO samples SELECT rowid, run_id, target, status, details FROM old_samples")
        conn.execute("DROP TABLE old_samples")
        for revision, raw in conn.execute("SELECT id, settings FROM config_versions"):
            index_revision(conn, revision, json.loads(raw))
        if old_version == 1:
            conn.execute(
                "INSERT OR IGNORE INTO app_state SELECT 'selected_profile', p.id FROM profiles p "
                "JOIN config_versions c ON c.id=p.current_revision ORDER BY c.created_utc DESC, c.rowid DESC LIMIT 1"
            )
    elif old_version != 3:
        raise ValueError(f"不支持数据库版本 {old_version}。")
    statements(conn, MONITOR)
    conn.execute(f"PRAGMA user_version = {VERSION}")
    validate_database(conn, VERSION)


def interrupted_cutoff():
    return (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat(timespec="milliseconds")


def profile_row(row):
    return {"id": row["profile_id"], "revision": row["id"], "active": bool(row["active"]),
            "settings": normalize_settings(json.loads(row["settings"])),
            "favorite": bool(row["favorite"]) if "favorite" in row.keys() else False}


def run_row(row):
    run = dict(row)
    run["status"] = run.pop("display_status", run["status"])
    run["settings"] = normalize_settings(json.loads(run["settings"]))
    run["details"] = json.loads(run["details"])
    return run


class Store:
    def __init__(self, directory):
        self.root = Path(directory).resolve()
        parent = self.root / "data"
        if not parent.resolve().is_relative_to(self.root):
            raise ValueError("SQLite 数据目录超出便携目录。")
        parent.mkdir(parents=True, exist_ok=True)
        self.db = parent / "netlab.sqlite3"
        if not self.db.resolve().is_relative_to(parent):
            raise ValueError("SQLite 文件超出数据目录。")
        self.migration_backup = None
        with closing(self.connect()) as conn, conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == VERSION:
                return
            conn.execute("BEGIN IMMEDIATE")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == VERSION:
                return
            if version in (1, 2, 3):
                validate_database(conn, version)
                self.migration_backup = create_backup(self.root, self.db, before_version=version)
            elif version != 0 or conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' LIMIT 1").fetchone():
                raise ValueError(f"无法打开数据库版本 {version}。如需回退，请恢复到独立目录。")
            upgrade(conn, version)

    def connect(self):
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def profiles(self, *, active_only=False):
        with closing(self.connect()) as conn:
            rows = conn.execute(
                "SELECT c.id, c.profile_id, c.settings, p.active, f.key IS NOT NULL AS favorite FROM profiles p "
                "JOIN config_versions c ON p.current_revision = c.id "
                "LEFT JOIN app_state s ON s.key = 'selected_profile' AND s.value = p.id "
                "LEFT JOIN app_state f ON f.key = 'favorite:' || p.id "
                "WHERE (? = 0 OR p.active = 1) "
                "ORDER BY p.active DESC, s.value IS NOT NULL DESC, f.key IS NOT NULL DESC, "
                "(SELECT MAX(r.start_utc) FROM runs r JOIN config_versions rc ON rc.id=r.revision "
                " WHERE rc.profile_id=p.id) DESC, c.created_utc DESC, c.rowid DESC", (int(active_only),)
            )
            return [profile_row(row) for row in rows]

    def latest_profile(self):
        with closing(self.connect()) as conn:
            row = conn.execute(
                "SELECT c.id, c.profile_id, c.settings, p.active FROM app_state s "
                "JOIN profiles p ON p.id = s.value JOIN config_versions c ON c.id = p.current_revision "
                "WHERE s.key = 'selected_profile' AND p.active = 1"
            ).fetchone()
            return profile_row(row) if row else None

    def profile(self, profile_id, *, active_only=False):
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT c.id, c.profile_id, c.settings, p.active, f.key IS NOT NULL AS favorite "
                               "FROM profiles p JOIN config_versions c ON c.id=p.current_revision "
                               "LEFT JOIN app_state f ON f.key='favorite:' || p.id "
                               "WHERE p.id=? AND (?=0 OR p.active=1)", (profile_id, int(active_only))).fetchone()
            return profile_row(row) if row else None

    def select_profile(self, profile):
        with closing(self.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM profiles WHERE id = ? AND active = 1", (profile["id"],)).fetchone() is None:
                raise ValueError("档案已停用或不存在。")
            self._select(conn, profile["id"])

    def set_active(self, profile_id, active):
        with closing(self.connect()) as conn, conn:
            if not conn.execute("UPDATE profiles SET active = ? WHERE id = ?", (int(active), profile_id)).rowcount:
                raise ValueError("档案不存在。")
            if not active:
                conn.execute("DELETE FROM app_state WHERE key = 'selected_profile' AND value = ?", (profile_id,))

    @staticmethod
    def _select(conn, profile_id):
        conn.execute("INSERT INTO app_state VALUES ('selected_profile', ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (profile_id,))

    def save_profile(self, settings, previous, *, select=True):
        settings = normalize_settings(settings)
        if previous and settings == previous["settings"]:
            return previous
        profile_id = previous["id"] if previous else uuid4().hex
        revision = uuid4().hex
        with closing(self.connect()) as conn, conn:
            conn.execute("INSERT INTO config_versions VALUES (?, ?, ?, ?)",
                         (revision, profile_id, utc_now(), json.dumps(settings, ensure_ascii=False)))
            index_revision(conn, revision, settings)
            if previous:
                updated = conn.execute("UPDATE profiles SET current_revision = ? WHERE id = ? AND current_revision = ?",
                                       (revision, profile_id, previous["revision"]))
                if not updated.rowcount:
                    raise ValueError("档案已被另一操作修改，请重新打开。")
            else:
                conn.execute("INSERT INTO profiles(id, current_revision) VALUES (?, ?)", (profile_id, revision))
                if select:
                    self._select(conn, profile_id)
            active = bool(conn.execute("SELECT active FROM profiles WHERE id = ?", (profile_id,)).fetchone()[0])
        return {"id": profile_id, "revision": revision, "settings": settings, "active": active}

    def environment(self):
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT value FROM app_state WHERE key='current_environment'").fetchone()
        return json.loads(row[0]) if row else {"tun": "unknown", "source": "尚未声明"}

    def save_environment(self, environment):
        if environment.get("tun") not in TUN:
            raise ValueError("TUN 声明无效。")
        environment = {**environment, "source": "用户声明", "updated_utc": utc_now()}
        with closing(self.connect()) as conn, conn:
            self._save_environment(conn, environment)
        return environment

    @staticmethod
    def _save_environment(conn, environment):
        conn.execute("INSERT INTO app_state VALUES ('current_environment', ?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (json.dumps(environment, ensure_ascii=False),))

    def condition_ingresses(self):
        with closing(self.connect()) as conn:
            return {key.removeprefix("common_ingress:"): value for key, value in conn.execute(
                "SELECT key, value FROM app_state WHERE key GLOB 'common_ingress:*'") if value in INGRESS_PREFERENCES}

    def save_conditions(self, profile, ingress, environment):
        if ingress not in INGRESS_PREFERENCES or environment.get("tun") not in TUN:
            raise ValueError("检测方式或 TUN 声明无效。")
        environment = {**environment, "source": "用户声明", "updated_utc": utc_now()}
        with closing(self.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM profiles WHERE id=? AND current_revision=? AND active=1",
                                (profile["id"], profile["revision"])).fetchone():
                raise ValueError("档案已变化或已停用，请重新选择。")
            self._select(conn, profile["id"])
            conn.execute("INSERT INTO app_state VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         ("common_ingress:" + profile["id"], ingress))
            self._save_environment(conn, environment)
        return environment

    def networks(self):
        with closing(self.connect()) as conn:
            rows = conn.execute("SELECT details, start_utc AS started FROM runs UNION ALL "
                                "SELECT context, started_utc FROM monitor_sessions ORDER BY started DESC")
            networks = {}
            for row in rows:
                environment = json.loads(row["details"]).get("environment") or {}
                if environment.get("network_id") and environment.get("network_name"):
                    networks.setdefault(environment["network_id"], environment["network_name"])
        current = self.environment()
        if current.get("network_id") and current.get("network_name"):
            networks[current["network_id"]] = current["network_name"]
        return networks

    def toggle_favorite(self, profile):
        key = "favorite:" + profile["id"]
        with closing(self.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM profiles WHERE id=?", (profile["id"],)).fetchone():
                raise ValueError("档案已删除。")
            if not conn.execute("DELETE FROM app_state WHERE key=?", (key,)).rowcount:
                conn.execute("INSERT INTO app_state VALUES (?, '1')", (key,))
                return True
        return False

    def repeat_reason(self, run):
        if run["status"] == "running":
            return "run_in_progress"
        port = run["settings"].get("port")
        if run["mode"] != "quick" or type(port) is not int or not 1 <= port <= 65535:
            return "snapshot_unavailable"
        profile = self.profile(run["profile_id"])
        if not profile:
            return "profile_missing"
        if not profile["active"]:
            return "profile_archived"
        return None

    def prepare_repeat(self, identifier):
        if not isinstance(identifier, str) or not identifier or len(identifier) > 160:
            raise ValueError("历史运行标识无效。")
        run = self.details(identifier)
        if run is None:
            raise LookupError("找不到这次历史运行。")
        reason = self.repeat_reason(run)
        if reason:
            raise ValueError({"run_in_progress": "历史运行尚未结束。", "snapshot_unavailable": "历史快照不完整。",
                              "profile_missing": "历史运行的档案已移除。", "profile_archived": "历史运行的档案已归档。"}[reason])
        return replay_profile(run), replay_environment(run)

    def begin_run(self, revision, *, environment=None, variant=None, ingress="socks5", repeat_run_id=None,
                  accepted_profile_id=None):
        run_id = uuid4().hex
        start = utc_now()
        with closing(self.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            details = {}
            if repeat_run_id is not None:
                row = conn.execute(RUN_COLUMNS + " JOIN profiles p ON p.id=c.profile_id "
                                   "WHERE r.id=? AND r.revision=? AND r.mode='quick' AND p.active=1 "
                                   "AND (r.status<>'running' OR r.start_utc<?)",
                                   (repeat_run_id, revision, interrupted_cutoff())).fetchone()
                if not row or variant:
                    raise ValueError("历史快照已不可复测，请重新查看这次运行。")
                source = run_row(row)
                settings = source["settings"]
                environment = replay_environment(source)
                ingress = recorded_ingress(source["details"])
                details["repeat_run_id"] = repeat_run_id
                if source["details"].get("temporary_variant"):
                    details["temporary_variant"] = True
            else:
                active = conn.execute(
                    "SELECT p.id, c.settings FROM profiles p JOIN config_versions c ON c.profile_id=p.id "
                    "WHERE c.id=? AND p.active=1 AND ((? IS NULL AND c.id=p.current_revision) OR p.id=?)",
                    (revision, accepted_profile_id, accepted_profile_id)).fetchone()
                if not active:
                    raise ValueError("档案已停用或已修改，请重新选择后快测。")
                settings = normalize_settings(json.loads(active["settings"]))
            if variant:
                settings = normalize_settings(variant["settings"])
                revision = variant["revision"]
                conn.execute("INSERT INTO config_versions VALUES (?, ?, ?, ?)",
                             (revision, active["id"], start, json.dumps(settings, ensure_ascii=False)))
                index_revision(conn, revision, settings)
                details["temporary_variant"] = True
            if environment is not None:
                details.update(environment=environment, parameter_id=parameter_id(settings))
            if environment is not None or ingress != "socks5":
                details.update(mode=ingress_mode(ingress), entry_method=ingress)
            conn.execute("INSERT INTO runs(id, revision, mode, start_utc, status, details) "
                         "VALUES (?, ?, 'quick', ?, 'running', ?)",
                         (run_id, revision, start, json.dumps(details, ensure_ascii=False)))
        return run_id, start

    def save_sample(self, run_id, sample):
        with closing(self.connect()) as conn, conn:
            result = conn.execute("INSERT INTO samples(run_id, target, status, details) VALUES (?, ?, ?, ?)",
                                  (run_id, sample["target"], sample["status"], json.dumps(sample, ensure_ascii=False)))
            return result.lastrowid

    def samples(self, run_id):
        with closing(self.connect()) as conn:
            return [{**json.loads(row["details"]), "sample_id": row["id"]} for row in conn.execute(
                "SELECT id, details FROM samples WHERE run_id = ? ORDER BY id", (run_id,)
            )]

    def finish_run(self, run_id, status, details, report):
        name = report.relative_to(self.root).as_posix() if report else None
        if name:
            report_path(self.root, name)
        with closing(self.connect()) as conn, conn:
            start = conn.execute("SELECT details FROM runs WHERE id = ?", (run_id,)).fetchone()
            if start is None:
                raise ValueError("找不到运行记录。")
            details = {**json.loads(start["details"]), **details}
            conn.execute("UPDATE runs SET end_utc = ?, status = ?, details = ?, application_bytes = ?, report = ? WHERE id = ?",
                         (utc_now(), status, json.dumps(details, ensure_ascii=False), details["application_bytes"],
                          name, run_id))

    def history(self, filters=None, *, limit=10, offset=0):
        filters = filters or {}
        cutoff = interrupted_cutoff()
        display = "CASE WHEN r.status = 'running' AND r.start_utc < ? THEN 'interrupted' ELSE r.status END"
        parts = []
        args = []
        for key, column in {
            **{key: key for key in DIMENSIONS}, "tun": "tun", "ingress": "ingress", "revision": "revision", "exclude": "id",
            "on_or_after": "start_utc", "before": "start_utc", "status": "display_status", "profile": "profile_id",
        }.items():
            if key in filters:
                comparison = {"exclude": "!=", "on_or_after": ">=", "before": "<"}.get(key, "=")
                parts.append(f"{column} {comparison} ?")
                args.append(filters[key])
        base = RUN_COLUMNS.replace("SELECT r.*,", f"SELECT r.*, r.rowid AS run_order, {display} AS display_status,", 1)
        where = " WHERE " + " AND ".join(parts) if parts else ""
        with closing(self.connect()) as conn:
            return [run_row(row) for row in conn.execute(
                "SELECT * FROM (" + base + ")" + where
                + " ORDER BY start_utc DESC, run_order DESC LIMIT ? OFFSET ?",
                (cutoff, *args, limit, offset)
            )]

    def details(self, run_id):
        with closing(self.connect()) as conn:
            row = conn.execute(RUN_COLUMNS + " WHERE r.id = ?", (run_id,)).fetchone()
            if row is None:
                return None
            record = run_row(row)
            if record["status"] == "running" and record["start_utc"] < interrupted_cutoff():
                record["status"] = "interrupted"
            return record

    def history_choices(self, key):
        if key not in DIMENSIONS and key != "revision":
            raise ValueError("历史筛选字段无效。")
        column = "v.revision" if key == "revision" else f"v.{key}"
        choices = {}
        with closing(self.connect()) as conn:
            rows = conn.execute(
                f"SELECT {column} AS value, c.settings FROM revision_index v "
                "JOIN config_versions c ON c.id = v.revision "
                "WHERE EXISTS (SELECT 1 FROM runs r WHERE r.revision = v.revision) "
                "ORDER BY c.created_utc DESC, c.rowid DESC"
            )
            for row in rows:
                if row["value"] is None or row["value"] in choices:
                    continue
                values = normalize_settings(json.loads(row["settings"]))
                label = values.get({"device": "device_name", "network": "network_name",
                                    "line": "name", "node": "node_name", "revision": "name"}.get(key, "protocol"))
                choices[row["value"]] = label or "未命名"
        return choices

    def run_excluded(self, run_id):
        with closing(self.connect()) as conn:
            return conn.execute("SELECT 1 FROM app_state WHERE key = ?", ("exclude:" + run_id,)).fetchone() is not None

    def set_run_excluded(self, run_id, excluded):
        key = "exclude:" + run_id
        with closing(self.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM runs WHERE id = ?", (run_id,)).fetchone():
                raise ValueError("找不到此运行。")
            if excluded:
                conn.execute("INSERT OR IGNORE INTO app_state VALUES (?, '1')", (key,))
            else:
                conn.execute("DELETE FROM app_state WHERE key = ?", (key,))

    def reference_thresholds(self):
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT value FROM app_state WHERE key='reference_thresholds'").fetchone()
        if row:
            try:
                severe, degraded = json.loads(row["value"])
                if 0 < severe < degraded <= 100:
                    return severe, degraded
            except (TypeError, ValueError):
                pass
        return None

    def set_reference_thresholds(self, severe, degraded):
        if not 0 < severe < degraded <= 100:
            raise ValueError("严重退化阈值应小于退化阈值，两者均需大于 0 且不超过 100。")
        with closing(self.connect()) as conn, conn:
            conn.execute("INSERT INTO app_state VALUES ('reference_thresholds', ?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (json.dumps([severe, degraded]),))

    def reference_runs(self, current):
        with closing(self.connect()) as conn:
            rows = conn.execute(
                "SELECT r.id, r.start_utc, r.revision, r.status, r.mode, r.details, c.settings, s.details AS sample, "
                "a.key IS NOT NULL AS excluded FROM runs r "
                "JOIN config_versions c ON c.id=r.revision JOIN revision_index v ON v.revision=r.revision "
                "LEFT JOIN app_state a ON a.key = 'exclude:' || r.id "
                "LEFT JOIN samples s ON s.id = (SELECT id FROM samples WHERE run_id=r.id "
                "AND target='https_download' ORDER BY id DESC LIMIT 1) "
                "WHERE (r.revision=? OR (? IS NOT NULL AND v.line=?)) AND r.start_utc < ? "
                "ORDER BY r.start_utc DESC, r.rowid DESC LIMIT 30",
                (current["revision"], current["settings"].get("line_id"), current["settings"].get("line_id"),
                 current["start_utc"]),
            )
            return [{**dict(row), "settings": normalize_settings(json.loads(row["settings"])), "details": json.loads(row["details"]),
                     "sample": json.loads(row["sample"]) if row["sample"] else {}} for row in rows]

    def report_file(self, name):
        if name:
            try:
                path = report_path(self.root, name)
            except (OSError, ValueError):
                return None
            if path.is_file():
                return path
        return None

    def latest_report(self):
        with closing(self.connect()) as conn:
            for row in conn.execute("SELECT report FROM runs WHERE report IS NOT NULL ORDER BY start_utc DESC, rowid DESC"):
                if path := self.report_file(row["report"]):
                    return path
        return None


def import_alpha1(source, store):
    """Copy legacy private data into an empty store and retain original files."""
    source = Path(source).resolve()
    old_db = source / "netlab.sqlite3"
    if not old_db.is_file():
        raise ValueError("找不到 alpha.1 数据库。")
    reports = store.root / "reports"
    migrated_reports = False
    with TemporaryDirectory(prefix=".netlab-import-", dir=store.root) as directory:
        staging = Path(directory)
        backup = staging / "snapshot.sqlite3"
        _, links = copy_database(old_db, backup, 1)
        for name in links:
            old_report = report_path(source, name)
            if not old_report.is_file():
                raise ValueError("旧数据库中的报告缺失，导入未写入任何数据。")
            copied = staging / name
            copied.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(old_report, copied)
            if old_report.read_bytes() != copied.read_bytes():
                raise ValueError("旧报告复制校验失败。")
        with closing(sqlite3.connect(backup)) as snapshot, snapshot:
            snapshot.execute("PRAGMA foreign_keys = ON")
            snapshot.execute("BEGIN IMMEDIATE")
            upgrade(snapshot, 1)
        with closing(store.connect()) as conn:
            conn.execute("ATTACH DATABASE ? AS legacy", (str(backup),))
            conn.execute("BEGIN IMMEDIATE")
            try:
                if (reports.exists() or conn.execute(
                        "SELECT EXISTS(SELECT 1 FROM config_versions) OR EXISTS(SELECT 1 FROM runs)"
                ).fetchone()[0]):
                    raise ValueError("目标目录已有档案、历史或报告。请选择一个新的便携目录导入。")
                for table in ("config_versions", "profiles", "revision_index", "runs", "samples", "app_state"):
                    conn.execute(f"INSERT INTO main.{table} SELECT * FROM legacy.{table}")
                validate_database(conn, VERSION)
                if (staging / "reports").exists():
                    (staging / "reports").rename(reports)
                    migrated_reports = True
                conn.commit()
            except BaseException:
                conn.rollback()
                if migrated_reports:
                    reports.rename(staging / "reports")
                raise
