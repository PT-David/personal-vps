"""Opt-in local archive retention. No traversal of a v2rayN installation or linked paths."""

import os
import re
import stat
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import policy
import publish
from common import Refused, atomic, digest, file_json, reason, require, transaction

DEFAULT_KEEP = 10
_ID = re.compile(r"[0-9a-f]{32}")
# Only publish.uid() names can belong to an archive we may remove.
_OWNED = re.compile(r"[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}")
_SHA = re.compile(r"[0-9a-f]{64}")
PREF = "retention.json"
UNSAFE = "存档路径包含链接、共享文件或外部目录。请保留原件并检查本工具的存储位置"
BROKEN = "存档记录缺失、损坏或引用不明确。请保留已有文件，核对版本、草稿和绑定记录"
CHANGED = "预览后存档发生变化。请重新预览"


def _exists(path):
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def _safe(path, directory, dev=None):
    s = path.lstat()
    require(
        not (getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        and not stat.S_ISLNK(s.st_mode)
        and (dev is None or s.st_dev == dev)
        and (
            (stat.S_ISDIR(s.st_mode) and not os.path.ismount(path))
            if directory
            else (stat.S_ISREG(s.st_mode) and s.st_nlink == 1)
        ),
        UNSAFE,
    )
    return s


def _root(folder):
    folder = Path(folder).absolute()
    require(".." not in folder.parts and folder.parent != folder, UNSAFE)
    for parent in (folder, *folder.parents):
        if _exists(parent):
            require(parent.resolve(strict=True) == parent, UNSAFE)
            if parent == folder:
                _safe(parent, True)
            break
    return folder


@contextmanager
def _lock(folder, allow_pending=False):
    try:
        folder = _root(folder)
        with transaction(folder):
            if not allow_pending:
                require(
                    not _exists(folder / "pending.json"),
                    "存在中断的更新，请先在设置中恢复。所有存档保持原样",
                )
            yield folder
    except Refused:
        raise
    except (OSError, KeyError, TypeError, ValueError, AttributeError, RuntimeError, OverflowError) as exc:
        if isinstance(exc, PermissionError):
            raise Refused("无法访问部分存档。请核对本机文件占用和权限，保留未清理的文件") from None
        raise Refused(BROKEN) from None


def _limit(value):
    require(type(value) is int and 1 <= value <= 9999, "请填写 1 到 9999 之间的整数")
    return value


def preferences(folder):
    path = _root(folder) / PREF
    if not _exists(path):
        return dict(schema=1, keep=DEFAULT_KEEP, enabled=False)
    _safe(path, False)
    pref = file_json(path)
    require(
        set(pref) == {"schema", "keep", "enabled"} and pref["schema"] == 1 and type(pref["enabled"]) is bool,
        BROKEN,
    )
    _limit(pref["keep"])
    return pref


def _when(utc):
    require(
        isinstance(utc, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?\+00:00", utc),
        "存档生成时间格式不明，请先核对版本清单",
    )
    stamp = datetime.fromisoformat(utc)
    require(stamp <= datetime.now(timezone.utc), "存档生成时间在未来，请先核对系统时间")
    return stamp


def _identity(path, dev, directory=False):
    s = _safe(path, directory, dev)
    return (s.st_dev, s.st_ino, s.st_mtime_ns, s.st_size, s.st_ctime_ns)


def _separate(folder, location):
    require(isinstance(location, dict) and set(location) == {"root", "data", "core"}, BROKEN)
    for name in ("root", "data", "core"):
        path = Path(location[name])
        require(path.is_absolute() and ".." not in path.parts, UNSAFE)
        actual = path.resolve()
        # Both lexical and resolved paths matter if a portable installation was relocated.
        for candidate in (path, actual):
            for child in ("versions", "backups"):
                store = folder / child
                require(not (candidate.is_relative_to(store) or store.is_relative_to(candidate)), UNSAFE)


def _document(folder, project):
    require(
        project["schema"] == 3
        and isinstance(project["modes"], dict)
        and isinstance(project["nodes"], dict)
        and isinstance(project["rules"], list),
        BROKEN,
    )
    if project.get("location"):
        _separate(folder, project["location"])


def _inventory(folder, keep):
    """Read all references before creating a plan. Return deletion paths only to lock holders."""
    pref = preferences(folder)
    keep = _limit(pref["keep"] if keep is None else keep)
    dev = _safe(folder, True).st_dev
    versions = folder / "versions"
    backups = folder / "backups"
    identities = {}
    parents = {}
    ignored = 0

    def entries(parent):
        if not _exists(parent):
            return []
        parents[parent] = _identity(parent, dev, True)
        return list(parent.iterdir())

    def remember(path):
        attrs = _identity(path, dev)
        identities[path] = attrs
        return attrs[3]

    def state_file(name, default=None):
        path = folder / name
        if not _exists(path):
            return default
        remember(path)
        return file_json(path)

    cur = state_file("current.json", dict(active=None, previous=None))
    managed = state_file("managed.json", {})
    draft = state_file("draft.json")
    if _exists(folder / PREF):
        remember(folder / PREF)
    require(set(cur) == {"active", "previous"} and isinstance(managed, dict), BROKEN)
    protected = set()
    for value in cur.values():
        if value is not None:
            protected.add(publish.identifier(value))
    if _exists(folder / "draft.json"):
        require(set(draft) == {"base", "project", "utc", "undo"}, BROKEN)
        _when(draft["utc"])
        _document(folder, draft["project"])
        if draft["undo"] is not None:
            _document(folder, draft["undo"])
        if draft["base"] is not None:
            protected.add(publish.identifier(draft["base"]))

    dates, versions_meta, owned, known_hashes = {}, {}, {}, set()
    for base in entries(versions):
        directory = stat.S_ISDIR(base.lstat().st_mode)
        _safe(base, directory, dev)
        if not _OWNED.fullmatch(base.name):
            ignored += 1
            continue
        require(directory, UNSAFE)
        version = base.name
        require(
            {f.name for f in entries(base)} == {"project.json", "manifest.json", "import"},
            "生成版内有未识别文件或缺少文件。请保留原件，核实后重新预览",
        )
        paths = [base / "project.json", base / "manifest.json"]
        configs = entries(base / "import")
        for f in paths + configs:
            remember(f)
        manifest = file_json(paths[1])
        require(
            set(manifest) == {"utc", "files", "project", "rules"}
            and isinstance(manifest["files"], dict)
            and manifest["files"]
            and all(_ID.fullmatch(k) and _SHA.fullmatch(v) for k, v in manifest["files"].items()),
            BROKEN,
        )
        require({p.name for p in configs} == {mid + ".json" for mid in manifest["files"]}, BROKEN)
        _, project, info = publish.revision(folder, version)
        _document(folder, project)
        require(info == manifest and info["rules"] == digest(policy.export_rules(project))[:12], BROKEN)
        dates[version] = _when(info["utc"])
        versions_meta[version] = (info["files"], project["location"]["data"])
        known_hashes.update(info["files"].values())
        owned[version] = configs + paths
    require(not dates or cur["active"], BROKEN)
    required = {}
    linked = set()
    linked_files = set()
    for mid, item in managed.items():
        publish.identifier(mid)
        required_keys = {"version", "hash", "data", "id", "file", "backup"}
        if item["backup"] is not None:
            required_keys.update({"old_hash", "old_version"})
        require(
            set(item) == required_keys
            and isinstance(item["id"], str)
            and item["id"]
            and item["id"] not in linked
            and re.fullmatch(
                r"[a-fA-F0-9]{8}-(?:[a-fA-F0-9]{4}-){3}[a-fA-F0-9]{12}\.json", item["file"], re.I
            )
            and item["file"].casefold() not in linked_files,
            BROKEN,
        )
        linked.add(item["id"])
        linked_files.add(item["file"].casefold())
        for prefix in ("", "old_") if item["backup"] is not None else ("",):
            key = publish.identifier(item[prefix + "version"])
            hashes, data = versions_meta[key]
            require(data == item["data"] and hashes[mid] == item[prefix + "hash"], BROKEN)
            protected.add(key)
        if item["backup"] is not None:
            bid = publish.identifier(item["backup"])
            require(bid not in required, BROKEN)
            required[bid] = item["old_hash"]
    require(protected <= dates.keys(), BROKEN)
    files = {}
    for path in entries(backups):
        directory = stat.S_ISDIR(path.lstat().st_mode)
        _safe(path, directory, dev)
        if directory or not _OWNED.fullmatch(path.stem) or path.suffix != ".json":
            ignored += 1
            continue
        size = remember(path)
        if size > 16 * 1024 * 1024:
            require(path.stem not in required, BROKEN)
            ignored += 1
            continue
        h = digest(file_json(path))
        if path.stem in required:
            require(h == required[path.stem], "恢复所需的备份已改变。已停止清理")
        if h not in known_hashes:
            ignored += 1
            continue
        files[path.stem] = path
    require(required.keys() <= files.keys() and (not files or _exists(folder / "managed.json")), BROKEN)
    # Earlier versions used second precision. Keep every tie at the cutoff.
    ordered = sorted(dates.values(), reverse=True)
    cutoff = ordered[min(keep, len(ordered)) - 1] if ordered else None
    doomed = {k: owned[k] for k, stamp in dates.items() if stamp < cutoff and k not in protected}
    extras = [p for k, p in files.items() if k not in required]

    def amount(paths):
        return sum(identities[p][3] for p in paths)

    def size(groups):
        return sum(amount(group) for group in groups.values())

    token = digest(
        dict(
            policy=pref,
            keep=keep,
            files={str(p): v for p, v in identities.items()},
            dirs={str(p): v for p, v in parents.items()},
            ignored=ignored,
        )
    )
    plan = dict(
        keep=keep,
        enabled=pref["enabled"],
        versions=len(dates),
        backups=len(files),
        bytes=size(owned) + amount(files.values()),
        drop_versions=len(doomed),
        drop_backups=len(extras),
        free=size(doomed) + amount(extras),
        protected=len(protected),
        ignored=ignored,
        token=token,
    )
    return plan, doomed, extras, identities, parents, dev


def summary(folder):
    """Display-only read. Never acquire a writer lock in the background or return an approval token."""
    folder = _root(folder)
    if not _exists(folder):
        return dict(enabled=False, keep=DEFAULT_KEEP, versions=0, backups=0, bytes=0, free=0)
    require(not _exists(folder / "pending.json"), "更新中断，请先恢复，未清理存档")
    require(not _exists(folder / "publishing.lock"), "正在保存，请稍后预览")
    plan = _inventory(folder, None)[0]
    plan.pop("token")
    return plan


def preview(folder, keep=None):
    with _lock(folder) as folder:
        return _inventory(folder, keep)[0]


def configure(folder, plan, enabled, confirm=False):
    require(confirm and type(enabled) is bool, "请核对预览并确认保留设置")
    with _lock(folder) as folder:
        require(_inventory(folder, plan["keep"])[0] == plan, CHANGED)
        atomic(folder / PREF, dict(schema=1, keep=plan["keep"], enabled=enabled))


def disable(folder):
    with _lock(folder, allow_pending=True) as folder:
        pref = preferences(folder)
        atomic(folder / PREF, dict(pref, enabled=False))


def _clear(folder, inventory):
    plan, versions, spare, files, parents, dev = inventory
    removed = dict(versions=0, backups=0, freed=0)

    def guard():
        _root(folder)
        require(not _exists(folder / "pending.json"), CHANGED)
        for name in ("current.json", "managed.json", "draft.json", PREF):
            path = folder / name
            require((_identity(path, dev) if _exists(path) else None) == files.get(path), CHANGED)

    def check(path):
        # Parent times change as siblings are removed. Directory identity must remain stable.
        parent = path.parent
        while parent != folder:
            require(_identity(parent, dev, True)[:2] == parents[parent][:2], CHANGED)
            parent = parent.parent
        require(_identity(path, dev) == files[path], CHANGED)

    def remove(path):
        check(path)
        path.unlink()
        removed["freed"] += files[path][3]

    try:
        guard()
        for path, attrs in parents.items():
            require(_identity(path, dev, True) == attrs, CHANGED)
        for path in files:
            check(path)
        # Orphan copies first, while every matching source manifest is still available.
        for path in spare:
            guard()
            remove(path)
            removed["backups"] += 1
        for version, paths in versions.items():
            guard()
            base = folder / "versions" / version
            for directory in (base, base / "import"):
                require(_identity(directory, dev, True) == parents[directory], CHANGED)
            for path in paths:
                check(path)
            for path in paths:
                remove(path)
            for directory in (base / "import", base):
                require(_identity(directory, dev, True)[:2] == parents[directory][:2], CHANGED)
                directory.rmdir()
            removed["versions"] += 1
    except (OSError, Refused) as exc:
        raise Refused(
            f"清理已停止，已移除 {removed['versions']} 版和 {removed['backups']} 份备份。"
            + reason(exc)
            + "。请保留其余文件，重新预览"
        ) from None
    return removed


def cleanup(folder, plan, confirm=False):
    require(confirm, "请核对预览后明确确认清理")
    with _lock(folder) as folder:
        fresh = _inventory(folder, plan["keep"])
        require(plan == fresh[0], CHANGED)
        return _clear(folder, fresh)


def after_publish(folder, result):
    """Only the successful GUI completion hook calls this, after Draft.after_publish()."""
    if not (result.get("published") or result.get("updated")):
        return None
    try:
        if not preferences(folder)["enabled"]:
            return None
        with _lock(folder) as folder:
            require(not _exists(folder / "draft.json"), "草稿尚未处理，跳过自动清理")
            plan = _inventory(folder, None)
            require(publish.state(folder)["active"] == result.get("version", result.get("base")), CHANGED)
            if plan[0]["enabled"]:
                return _clear(folder, plan)
    except Exception as exc:
        return dict(warning="发布已完成。自动清理未完成。" + reason(exc))
    return None
