"""Private SQLite snapshots with their referenced reports and a verified manifest."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import stat
from tempfile import TemporaryDirectory
import time
from uuid import uuid4
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from probes import utc_now


DB_NAME = "data/netlab.sqlite3"
MANIFEST = "manifest.json"
SUPPORTED_SCHEMAS = {1, 2, 3, 4}


def report_name(value):
    if not isinstance(value, str):
        raise ValueError("报告路径格式无效。")
    path = PurePosixPath(value)
    reserved = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    if (path.parts[:2] not in {("reports", "quick"), ("reports", "monitor")} or path.suffix.lower() != ".html"
            or path.as_posix() != value or any(part in {".", ".."} or part.endswith((" ", "."))
                or part.split(".")[0].upper() in reserved
                or (len(part.split(".")[0]) == 4 and part[:3].upper() in {"COM", "LPT"}
                    and part[3] in "0123456789¹²³")
                or any(ord(char) < 32 or char in '<>:"\\|?*' for char in part) for part in path.parts)):
        raise ValueError("报告路径超出便携数据目录或格式无效。")
    return value


def report_path(root, value):
    name = report_name(value)
    root = Path(root).resolve()
    path = root / name
    if not path.resolve().is_relative_to(root / "reports"):
        raise ValueError("报告路径超出便携数据目录。")
    return path


def open_readonly(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=3)


def validate_database(conn, expected=None):
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version not in SUPPORTED_SCHEMAS or (expected is not None and version != expected):
        raise ValueError(f"不支持的数据库版本 {version}。")
    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise ValueError("SQLite 完整性校验失败。")
    if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("SQLite 外键校验失败。")
    return version


def referenced_reports(conn):
    names = {report_name(row[0]) for row in conn.execute("SELECT DISTINCT report FROM runs WHERE report IS NOT NULL")}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_state'").fetchone():
        for (value,) in conn.execute("SELECT value FROM app_state WHERE key GLOB 'monitor_report:*'"):
            item = json.loads(value)
            if item.get("status") == "ready":
                names.add(report_name(item["path"]))
    return names


def fingerprint(path):
    digest = sha256()
    size = 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
            size += len(block)
    return {"sha256": digest.hexdigest(), "size": size}


def copy_database(source, destination, expected=None):
    deadline = time.monotonic() + 15

    def progress(_status, _remaining, _total):
        if time.monotonic() > deadline:
            raise TimeoutError("SQLite 一致性备份超时。")

    with closing(open_readonly(source)) as db, closing(sqlite3.connect(destination)) as snapshot:
        db.backup(snapshot, pages=128, progress=progress, sleep=0.1)
        version = validate_database(snapshot, expected)
        reports = referenced_reports(snapshot)
    return version, reports


def create_backup(root, database, *, before_version=None):
    root = Path(root).resolve()
    directory = root / "backups"
    if not directory.resolve().is_relative_to(root):
        raise ValueError("备份目录超出便携数据目录。")
    directory.mkdir(parents=True, exist_ok=True)
    prefix = f"pre-v{before_version}-" if before_version else "netlab-"
    stamp = utc_now().replace(":", "").replace("+0000", "Z").replace(".", "-")
    archive_path = directory / f"{prefix}{stamp}-{uuid4().hex[:8]}.zip"
    with TemporaryDirectory(prefix=".backup-", dir=directory) as folder:
        stage = Path(folder)
        (stage / "data").mkdir()
        snapshot = stage / DB_NAME
        version, reports = copy_database(database, snapshot, before_version)
        files = {DB_NAME: fingerprint(snapshot)}
        missing = []
        for name in sorted(reports):
            source = report_path(root, name)
            if not source.is_file():
                missing.append(name)
                continue
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            files[name] = fingerprint(target)
        manifest = {"format": 1, "schema": version, "created_utc": utc_now(),
                    "private": True, "files": files, "missing_reports": missing}
        archive_temp = stage / "backup.zip"
        with ZipFile(archive_temp, "w", compression=ZIP_DEFLATED, allowZip64=True) as archive:
            for name in files:
                archive.write(stage / name, name)
            archive.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2))
        with ZipFile(archive_temp) as archive:
            if archive.testzip() is not None:
                raise ValueError("备份 ZIP 回读校验失败。")
        archive_temp.rename(archive_path)
    return archive_path


def archive_manifest(archive):
    names = set()
    folded = set()
    for item in archive.infolist():
        name = item.filename
        if name not in {MANIFEST, DB_NAME}:
            report_name(name)
        if (name.casefold() in folded or item.is_dir()
                or stat.S_ISLNK(item.external_attr >> 16) or item.orig_filename != name):
            raise ValueError("备份含重复或不安全的文件。")
        names.add(name)
        folded.add(name.casefold())
    try:
        manifest = json.loads(archive.read(MANIFEST).decode("utf-8"))
        files, missing = manifest["files"], manifest["missing_reports"]
        if (manifest.get("format") != 1 or manifest.get("private") is not True
                or manifest.get("schema") not in SUPPORTED_SCHEMAS
                or not isinstance(files, dict) or not isinstance(missing, list)
                or DB_NAME not in files or set(files) | {MANIFEST} != names
                or any(not isinstance(spec, dict) for spec in files.values())):
            raise ValueError
        missing_set = {report_name(name) for name in missing}
        if missing_set.intersection(files) or len(missing_set) != len(missing):
            raise ValueError
    except (KeyError, AttributeError, TypeError, ValueError) as error:
        raise ValueError("备份清单缺失或无效。") from error
    return manifest, missing_set


def restore_backup(archive_path, destination):
    destination = Path(destination).absolute()
    if destination.exists() or destination.is_symlink():
        raise ValueError("请选择尚不存在的新目录。恢复不会覆盖现有数据。")
    if not destination.parent.is_dir():
        raise ValueError("恢复目标的上一级目录不存在。")
    try:
        with ZipFile(archive_path) as archive, TemporaryDirectory(prefix=".netlab-restore-", dir=destination.parent) as temp:
            stage = Path(temp) / "snapshot"
            manifest, missing = archive_manifest(archive)
            for name, expected in manifest["files"].items():
                target = stage / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name) as source, target.open("xb") as writer:
                    shutil.copyfileobj(source, writer)
                if fingerprint(target) != expected:
                    raise ValueError("备份文件大小或 SHA-256 不匹配。")
            with closing(open_readonly(stage / DB_NAME)) as db:
                validate_database(db, manifest["schema"])
                references = referenced_reports(db)
            if references != ((set(manifest["files"]) - {DB_NAME}) | missing):
                raise ValueError("备份中的报告与 SQLite 引用不一致。")
            (stage / "backup-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            if destination.exists() or destination.is_symlink():
                raise ValueError("目标目录已存在，恢复未发布。")
            stage.rename(destination)
    except (BadZipFile, RuntimeError, NotImplementedError) as error:
        raise ValueError("备份 ZIP 损坏或不可读取。") from error
    return destination
