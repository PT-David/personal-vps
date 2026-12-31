"""Opt-in local archive retention. No traversal of a v2rayN installation or linked paths."""

import hashlib
import os
import re
import stat
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import books
import publish
from common import Refused, atomic, digest, file_json, reason, require, transaction

DEFAULT_KEEP = 10
_ID = re.compile(r"[0-9a-f]{32}")
# Only publish.uid() names can belong to an archive we may remove.
_OWNED = re.compile(r"[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}")
_SHA = re.compile(r"[0-9a-f]{64}")
PREF = "retention.json"
OWNERS = "backup-owners.json"
STAGE = "cleanup"
TICKET = "cleanup.json"
UNCLAIMED = "待清理区或清理记录不匹配。已停止，请保留原件，按 F1 查看「清理中断」"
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
        with transaction(folder, archive=True):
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
            for child in ("versions", "backups", STAGE, TICKET):
                store = folder / child
                require(not (candidate.is_relative_to(store) or store.is_relative_to(candidate)), UNSAFE)


def _document(folder, project):
    if project["schema"] == 4:
        books.check(project)
    else:
        require(project["schema"] == 3 and isinstance(project["rules"], list), BROKEN)
    require(isinstance(project["modes"], dict) and isinstance(project["nodes"], dict), BROKEN)
    if project.get("location"):
        _separate(folder, project["location"])


def _fingerprint(path, attrs):
    # Keep only the file identity and a byte digest. Never copy credentials or absolute paths into a ticket.
    return [attrs[1], hashlib.sha256(path.read_bytes()).hexdigest()]


def _owners(folder, dev):
    path = folder / OWNERS
    if not _exists(path):
        return {}
    _safe(path, False, dev)
    doc = file_json(path)
    require(
        set(doc) == {"schema", "claims", "check"}
        and doc["schema"] == 1
        and isinstance(doc["claims"], dict)
        and digest(doc["claims"]) == doc["check"],
        BROKEN,
    )
    for bid, proof in doc["claims"].items():
        require(
            _OWNED.fullmatch(bid)
            and set(proof) == {"mid", "version", "file"}
            and _ID.fullmatch(proof["mid"])
            and _OWNED.fullmatch(proof["version"])
            and _SHA.fullmatch(proof["file"]),
            BROKEN,
        )
    return doc["claims"]


def record_backups(folder, records, *, staged=False):
    """Under the publisher lock, preserve provenance before a binding loses its old backup.
    Legacy or damaged files without evidence remain ineligible for per-mode cleanup.
    Never require a healthy binding, writable registry or usable backup just to detach.
    """
    errors = (OSError, ValueError, TypeError, AttributeError, KeyError, RuntimeError, OverflowError)
    try:
        if not any(rec.get("backup") for rec in records.values()):
            return
        folder = _root(folder)
        dev = _safe(folder, True).st_dev
        _safe(folder / "managed.json", False, dev)
        live = publish.managed(folder)
        if staged:
            path = folder / "pending.json"
            _safe(path, False, dev)
            pending = file_json(path)
            if records != pending["updated"] or live != pending["records"]:
                return
        elif records != live:
            return
        backups = folder / "backups"
        _safe(backups, True, dev)
        old = _owners(folder, dev)
        claims = {bid: proof for bid, proof in old.items() if _exists(backups / (bid + ".json"))}
        bids = [item.get("backup") for item in records.values()]
        for mid, row in records.items():
            try:
                bid = row.get("backup")
                if not bid or bid in old or bids.count(bid) != 1 or not _OWNED.fullmatch(bid):
                    continue
                version = row["old_version"]
                if not _ID.fullmatch(mid) or not _OWNED.fullmatch(version):
                    continue
                if staged and (
                    mid not in pending["mids"]
                    or live[mid]["version"] != version
                    or live[mid]["hash"] != row["old_hash"]
                ):
                    continue
                base = folder / "versions" / version
                _safe(base.parent, True, dev)
                _safe(base, True, dev)
                _safe(base / "manifest.json", False, dev)
                saved = backups / (bid + ".json")
                attrs = _identity(saved, dev)
                if attrs[3] > 16 * 1024 * 1024:
                    continue
                # The claim alone grants no authority. Cleanup independently re-verifies
                # version, binding ownership, file identity and full configuration digest.
                if file_json(base / "manifest.json")["files"][mid] == row["old_hash"] == digest(
                    file_json(saved)
                ) and attrs == _identity(saved, dev):
                    claims[bid] = dict(mid=mid, version=version, file=digest(attrs))
            except errors:
                continue
        if claims != old:
            atomic(folder / OWNERS, dict(schema=1, claims=claims, check=digest(claims)))
    except errors:
        return


def _choices(names, active, draft, orphans, resume):
    choices = {}
    taken = {"全部存档"}
    counts = Counter(name.casefold() for name in names.values())
    for mid, name in sorted(names.items()):
        flags = []
        if mid not in active:
            flags.append("仅草稿" if mid in draft else "已移除")
        if mid in orphans:
            flags.append("旧绑定")
        if mid == resume:
            flags.append("待续")
        suffix = "（" + "、".join(flags) + "）" if flags else ""
        base = label = name + suffix
        if counts[name.casefold()] > 1 or label in taken:
            label = "[" + mid[:8] + "] " + base
            serial = 2
            while label in taken:
                label = f"[{mid[:8]}-{serial}] {base}"
                serial += 1
        choices[mid] = label
        taken.add(label)
    return choices


def remaining(plan):
    parts = []
    mid = plan["mid"]
    if mid in plan["removed"]:
        parts.append("它已从当前项目移除。")
    elif mid in plan["draft_only"]:
        parts.append("它仅存在于草稿。清理不会删除草稿。")
    if mid in plan["old_bindings"]:
        parts.append("旧绑定仍在保护历史。请先在设置中逐项核对原授权。")
    if plan["current"]:
        parts.append("当前版仍含此组合。")
    if plan["previous"]:
        parts.append("上一版仍含此组合，供主动回退。")
    if plan["draft_source"]:
        parts.append("保留草稿来源。")
    if plan["linked"]:
        parts.append(f"有 {plan['linked']} 版仍被绑定或副本恢复引用。")
    if plan["protected"]:
        parts.append(f"共保护 {plan['protected']} 版、{plan['held']} 份备份。")
    if plan["mixed"]:
        parts.append(f"还有 {plan['mixed']} 版混合快照含其他组合或规则集，不能单独删除，可能同时受保护。")
    if plan["recent"]:
        parts.append(f"另有 {plan['recent']} 个独有版本在保留范围。")
    if plan["unknown"]:
        parts.append(f"全库有 {plan['unknown']} 份备份无法确认归属，保留原件。")
    if plan["ignored"]:
        parts.append(f"全库另有 {plan['ignored']} 个未识别项，保留原件。")
    if plan["recent"] or plan["previous"] or plan["mixed"]:
        parts.append(
            "待日常更新后不再用于恢复且超出保留范围，可在「全部存档」核对整版清理。其他组合的该版历史也会失去。无需专门发布。"
        )
    if mid in plan["removed"]:
        parts.append("历史、授权引用和待续清理都处理完后，此项下次打开列表时自动消失。")
    return "".join(parts) or "此范围没有其他需保留的已核实存档。"


def related(folder, mid):
    """Non-authorizing summary for the removal dialog. Never delete with the project."""
    with _lock(folder) as folder:
        plan = _inventory(folder, None, mid, allow_empty=True)[0]
    return (
        f"本地存档含此组合 {plan['versions']} 版、已确认归属的备份 {plan['backups']} 份。"
        f"当前可单独清理 {plan['drop_versions']} 版、{plan['drop_backups']} 份备份。"
        f"其中混合快照 {plan['mixed']} 版，恢复引用保护 {plan['protected']} 版，两者可能重叠。"
        + ("上一版仍含此组合，供主动回退。" if plan["previous"] else "")
        + (f"全库 {plan['unknown']} 份备份归属无法确认，保留原件。" if plan["unknown"] else "")
        + ("另有中断的清理待续。" if plan["pending_cleanup"] else "")
    )


def _ticket(base, paths, files, parents, dev, scope=None):
    record = dict(
        schema=1,
        version=base.name,
        device=dev,
        directory=parents[base][1],
        imports=parents[base / "import"][1],
        files={p.name: _fingerprint(p, files[p]) for p in paths},
    )
    if scope:
        record["scope"] = scope
    return dict(record, check=digest(record))


def _remaining(folder, record, dev, files, parents):
    """Validate one outstanding rename. Only a suffix of the fixed deletion order may remain."""
    stage = folder / STAGE
    if record is None:
        require(not _exists(stage) and not _exists(folder / TICKET), UNCLAIMED)
        return None
    require(
        isinstance(record, dict)
        and set(record) - {"scope"}
        == {"schema", "version", "device", "directory", "imports", "files", "check"}
        and record["schema"] == 1
        and record["device"] == dev
        and record["check"] == digest({k: v for k, v in record.items() if k != "check"})
        and _OWNED.fullmatch(record["version"]),
        UNCLAIMED,
    )
    names = record["files"]
    require(isinstance(names, dict) and {"manifest.json", "project.json"} <= names.keys(), UNCLAIMED)
    configs = sorted(names.keys() - {"project.json", "manifest.json"})
    require(
        all(re.fullmatch(r"[0-9a-f]{32}\.json", name) for name in configs)
        and all(
            isinstance(value, list)
            and len(value) == 2
            and type(value[0]) is int
            and _SHA.fullmatch(value[1])
            for value in names.values()
        ),
        UNCLAIMED,
    )
    if "scope" in record:
        require(_ID.fullmatch(record["scope"]) and configs == [record["scope"] + ".json"], UNCLAIMED)
    source = folder / "versions" / record["version"]
    moved = _exists(stage)
    require(not (moved and _exists(source)), UNCLAIMED)
    if not moved and not _exists(source):
        # Removal finished, but the process did not get to remove the receipt.
        return []
    base = stage if moved else source
    imports = base / "import"
    order = [imports / name for name in configs] + [
        imports,
        base / "project.json",
        base / "manifest.json",
        base,
    ]
    found = {base}
    for directory, key in ((base, "directory"), (imports, "imports")):
        if directory in found:
            attrs = _identity(directory, dev, True)
            require(attrs[1] == record[key], UNCLAIMED)
            parents[directory] = attrs
            found.update(directory.iterdir())
    remaining = order[-len(found) :]
    require(found == set(remaining) and (moved or remaining == order), UNCLAIMED)
    for path in remaining:
        if path not in (base, imports):
            attrs = _identity(path, dev)
            require(_fingerprint(path, attrs) == names[path.name], UNCLAIMED)
            files[path] = attrs
    # A crash before the rename left a complete, normal version. The current retention
    # plan, including any new references, decides its fate. Only the receipt is obsolete.
    return remaining if moved else []


def _incomplete(version):
    raise Refused(
        f"本地版本 {version} 缺少文件，可能是旧版清理中断或存档损坏。已暂停清理。"
        "请保留整个目录，按 F1 查看「残缺版本」恢复步骤，勿自行删除"
    )


def _inventory(folder, keep, mid=None, *, allow_empty=False):
    """Read all references before creating a plan. Return deletion paths only to lock holders."""
    scope = mid
    if scope is not None:
        publish.identifier(scope)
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
        modern = draft.get("schema") == 4
        required_keys = {"base", "project", "utc", "undo"} | ({"schema", "focus"} if modern else set())
        require(set(draft) == required_keys, BROKEN)
        _when(draft["utc"])
        _document(folder, draft["project"])
        if modern:
            require(
                draft["project"]["schema"] == 4
                and draft["focus"] in draft["project"]["rule_sets"]
                and isinstance(draft["undo"], dict),
                BROKEN,
            )
            for sid, frames in draft["undo"].items():
                require(sid in draft["project"]["rule_sets"] and isinstance(frames, list), BROKEN)
                for frame in frames:
                    require(isinstance(frame["owners"], list) and type(frame["shared"]) is bool, BROKEN)
                    for field, key, value, expected in frame["edits"]:
                        if field == "location" and value:
                            _separate(folder, value)
        elif draft["undo"] is not None:
            _document(folder, draft["undo"])
        if draft["base"] is not None:
            protected.add(publish.identifier(draft["base"]))

    names_by_version = {}
    mixed = set()
    dates, versions_meta, owned = {}, {}, {}
    for base in entries(versions):
        directory = stat.S_ISDIR(base.lstat().st_mode)
        _safe(base, directory, dev)
        if not _OWNED.fullmatch(base.name):
            ignored += 1
            continue
        require(directory, UNSAFE)
        version = base.name
        names = {f.name for f in entries(base)}
        expected = {"project.json", "manifest.json", "import"}
        require(names <= expected, "生成版内有未识别文件。请保留原件，核实后重新预览")
        if names != expected:
            _incomplete(version)
        paths = [base / "project.json", base / "manifest.json"]
        configs = entries(base / "import")
        for f in paths + configs:
            remember(f)
        manifest = file_json(paths[1])
        require(
            set(manifest) - {"artifacts", "deferred"} == {"utc", "files", "project", "rules"}
            and isinstance(manifest["files"], dict)
            and all(_ID.fullmatch(k) and _SHA.fullmatch(v) for k, v in manifest["files"].items()),
            BROKEN,
        )
        config_names = {p.name for p in configs}
        expected = {mid + ".json" for mid in manifest["files"]}
        require(config_names <= expected, BROKEN)
        if config_names != expected:
            _incomplete(version)
        _, project, info = publish.revision(folder, version)
        _document(folder, project)
        protected.update(row["origin"] for row in info.get("deferred", {}).values())
        require(info == manifest and info["rules"] == books.fingerprint(project), BROKEN)
        require(info["files"] or project["schema"] == 4, BROKEN)
        names_by_version[version] = {k: v["name"] for k, v in project["modes"].items()}
        if scope in project["modes"] and (
            len(project["modes"]) > 1 or len(project.get("rule_sets", {})) > 1
        ):
            mixed.add(version)
        dates[version] = _when(info["utc"])
        versions_meta[version] = (info["files"], project["location"]["data"])
        owned[version] = configs + paths
    require(not dates or cur["active"], BROKEN)
    required = {}
    owners = {}
    linked_versions = set()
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
            require(key in versions_meta and mid in versions_meta[key][0], BROKEN)
            hashes, data = versions_meta[key]
            require(data == item["data"] and hashes[mid] == item[prefix + "hash"], BROKEN)
            protected.add(key)
            linked_versions.add(key)
        if item["backup"] is not None:
            bid = publish.identifier(item["backup"])
            require(bid not in required, BROKEN)
            required[bid] = item["old_hash"]
            owners[bid] = mid
    require(protected <= dates.keys(), BROKEN)
    files = {}
    if _exists(folder / OWNERS):
        remember(folder / OWNERS)
    claims = _owners(folder, dev)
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
        files[path.stem] = path
        if path.stem in required:
            require(digest(file_json(path)) == required[path.stem], "恢复所需的备份已改变。已停止清理")
            continue
        proof = claims.get(path.stem)
        # An unclaimed UUID-shaped file is counted, never opened or deleted.
        if proof and proof["version"] in versions_meta and proof["file"] == digest(identities[path]):
            hashes, _ = versions_meta[proof["version"]]
            if proof["mid"] in hashes and hashes[proof["mid"]] == digest(file_json(path)):
                owners[path.stem] = proof["mid"]
    require(required.keys() <= files.keys() and (not files or _exists(folder / "managed.json")), BROKEN)
    # A protected ID must still have its full, verified source in versions. A ticket is never a substitute.
    record = state_file(TICKET)
    pending = _remaining(folder, record, dev, identities, parents)
    if pending is not None and scope:
        require(record.get("scope") == scope, "另一范围有中断的清理。请先回到原范围或「全部存档」核对续清。")
    require(pending is None or cur["active"], BROKEN)
    waiting = sum(identities[p][3] for p in pending or () if p in identities)
    # Earlier versions used second precision. Keep every tie at the cutoff.
    ordered = sorted(dates.values(), reverse=True)
    cutoff = ordered[min(keep, len(ordered)) - 1] if ordered else None
    doomed = {k: owned[k] for k, stamp in dates.items() if stamp < cutoff and k not in protected}
    # Labels are display only. Coexisting and removed modes never share a selector key.
    active = names_by_version.get(cur["active"], {})
    names = {}
    for version in sorted(dates, key=lambda v: (dates[v], v)):
        names.update(names_by_version[version])
    names.update(active)
    draft_modes = draft["project"]["modes"] if draft else {}
    names.update({key: item["name"] for key, item in draft_modes.items()})
    resume = record.get("scope") if record else None
    if resume:
        names.setdefault(resume, "待续清理")
    orphans = managed.keys() - active.keys()
    choices = _choices(names, active, draft_modes, orphans, resume)
    unknown = len(files.keys() - owners.keys())
    if scope:
        require(scope in names or allow_empty, "相关存档已变化。请关闭窗口并重新预览。")
        owned = {k: v for k, v in owned.items() if scope in names_by_version[k]}
        protected.intersection_update(owned)
        doomed = {k: v for k, v in doomed.items() if k in owned and k not in mixed}
        files = {k: v for k, v in files.items() if owners.get(k) == scope}
    # UUID shape and matching bytes cannot establish ownership of orphan files.
    # This gate applies equally to per-mode, manual global and automatic cleanup.
    extras = [p for k, p in files.items() if k in owners and k not in required]

    def amount(paths):
        return sum(identities[p][3] for p in paths)

    def size(groups):
        return sum(amount(group) for group in groups.values())

    token = digest(
        dict(
            policy=pref,
            scope=scope,
            keep=keep,
            files={str(p): v for p, v in identities.items()},
            dirs={str(p): v for p, v in parents.items()},
            ignored=ignored,
        )
    )
    plan = dict(
        keep=keep,
        enabled=pref["enabled"],
        mid=scope,
        choices=choices,
        removed=sorted(names.keys() - active.keys() - draft_modes.keys()),
        old_bindings=sorted(orphans),
        draft_only=sorted(draft_modes.keys() - active.keys()),
        current=cur["active"] in owned,
        previous=cur["previous"] in owned,
        draft_source=bool(draft and draft["base"] in owned),
        linked=len(linked_versions.intersection(owned)),
        mixed=len(mixed),
        recent=len(owned.keys() - protected - mixed - doomed.keys()),
        unknown=unknown,
        held=len(files.keys() & required.keys()),
        versions=len(owned),
        backups=len(files),
        pending_cleanup=pending is not None,
        bytes=size(owned) + amount(files.values()) + waiting,
        drop_versions=len(doomed),
        drop_backups=len(extras),
        free=size(doomed) + amount(extras) + waiting,
        protected=len(protected),
        ignored=ignored,
        token=token,
    )
    return plan, doomed, extras, identities, parents, dev, pending


def summary(folder):
    """Display-only read. Never acquire a writer lock in the background or return an approval token."""
    folder = _root(folder)
    if not _exists(folder):
        return dict(
            enabled=False, keep=DEFAULT_KEEP, versions=0, backups=0, bytes=0, free=0, pending_cleanup=False
        )
    require(not _exists(folder / "pending.json"), "更新中断，请先恢复，未清理存档")
    require(not _exists(folder / "publishing.lock"), "可能正在保存，请稍后点「预览与清理」核对")
    plan = _inventory(folder, None)[0]
    plan.pop("token")
    for k in ("choices", "removed", "old_bindings", "draft_only"):
        plan.pop(k)
    return plan


def preview(folder, keep=None, *, mid=None):
    with _lock(folder) as folder:
        return _inventory(folder, keep, mid)[0]


def configure(folder, plan, enabled, confirm=False):
    require(not plan.get("mid"), "请在「全部存档」中修改自动清理设置")
    require(confirm and type(enabled) is bool, "请核对预览并确认保留设置")
    with _lock(folder) as folder:
        require(_inventory(folder, plan["keep"])[0] == plan, CHANGED)
        atomic(folder / PREF, dict(schema=1, keep=plan["keep"], enabled=enabled))


def disable(folder):
    with _lock(folder, allow_pending=True) as folder:
        pref = preferences(folder)
        atomic(folder / PREF, dict(pref, enabled=False))


def _clear(folder, inventory):
    plan, versions, spare, files, parents, dev, pending = inventory
    removed = dict(versions=0, backups=0, freed=0)
    ticket, stage = folder / TICKET, folder / STAGE
    root_identity = _identity(folder, dev, True)[:2]

    def guard():
        _root(folder)
        require(
            _identity(folder, dev, True)[:2] == root_identity and not _exists(folder / "pending.json"),
            CHANGED,
        )
        for name in ("current.json", "managed.json", "draft.json", PREF, OWNERS):
            path = folder / name
            require((_identity(path, dev) if _exists(path) else None) == files.get(path), CHANGED)

    def check(path, directory=False):
        # Parent times change as siblings are removed. Directory identity must remain stable.
        parent = path if directory else path.parent
        while parent != folder:
            require(_identity(parent, dev, True)[:2] == parents[parent][:2], CHANGED)
            parent = parent.parent
        if not directory:
            require(_identity(path, dev) == files[path], CHANGED)

    def remove(path):
        check(path)
        path.unlink()
        removed["freed"] += files[path][3]

    def finish(paths):
        for path in paths:
            guard()
            check(ticket)
            if path in parents:
                check(path, True)
                path.rmdir()
            else:
                remove(path)
        guard()
        check(ticket)
        require(not _exists(stage), CHANGED)
        ticket.unlink()
        if paths:
            removed["versions"] += 1

    try:
        guard()
        for path, attrs in parents.items():
            require(_identity(path, dev, True) == attrs, CHANGED)
        for path in files:
            check(path)
        if pending is not None:
            finish(pending)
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
            record = _ticket(base, paths, files, parents, dev, plan["mid"])
            require(not _exists(ticket) and not _exists(stage), UNCLAIMED)
            atomic(ticket, record)
            files[ticket] = _identity(ticket, dev)
            require(file_json(ticket) == record, CHANGED)
            guard()
            check(base, True)
            for path in paths:
                check(path)
            require(not _exists(stage), CHANGED)
            base.rename(stage)
            finish(_remaining(folder, record, dev, files, parents))
    except (OSError, Refused) as exc:
        message = (
            "文件可能被占用或没有删除权限。请解除占用或核对权限，再重新预览并确认。"
            if isinstance(exc, PermissionError)
            else reason(exc)
        )
        raise Refused(
            f"清理已停止，已移除 {removed['versions']} 版和 {removed['backups']} 份备份。" + message
        ) from None
    return removed


def cleanup(folder, plan, confirm=False):
    require(confirm, "请核对预览后明确确认清理")
    with _lock(folder) as folder:
        fresh = _inventory(folder, plan["keep"], plan.get("mid"))
        require(plan == fresh[0], CHANGED)
        result = _clear(folder, fresh)
        if plan.get("mid"):
            result["remaining"] = remaining(plan)
        return result


def after_publish(folder, result):
    """Only the successful GUI completion hook calls this, after Draft.after_publish()."""
    if not (result.get("published") or result.get("updated")):
        return None
    try:
        if not preferences(folder)["enabled"]:
            return None
        with _lock(folder) as folder:
            active = result.get("version", result.get("base"))
            require(publish.state(folder)["active"] == active, CHANGED)
            plan = _inventory(folder, None)
            if _exists(folder / "draft.json"):
                doc = file_json(folder / "draft.json")
                require(
                    doc.get("schema") == 4
                    and doc["base"] == active
                    and digest(doc) == result.get("remaining_draft"),
                    "草稿尚未处理，跳过自动清理",
                )
            if plan[0]["enabled"]:
                return _clear(folder, plan)
    except Exception as exc:
        return dict(warning="发布已完成。自动清理未完成。" + reason(exc))
    return None
