"""Private recovery copy for the first schema-3 to schema-4 edit. Never touch a Custom file."""

import hashlib
import os
import shutil
import stat
import tempfile
from pathlib import Path

from common import atomic, decode, digest, require, write_new

ORIGINAL = "original-v3"
BAD = "无法核实升级前的本机原件。请保留存档，检查文件占用、链接或磁盘空间。未继续迁移"


def _read(root, relative):
    # %TEMP% can use 8.3 spellings. A string comparison against resolve() rejects
    # legitimate paths. Inspect every component without following reparse points.
    root = root.absolute()
    require(relative.parts and not relative.anchor and ".." not in (*root.parts, *relative.parts), BAD)
    path = root / relative
    for parent in reversed(path.parents):
        s = parent.lstat()
        require(
            stat.S_ISDIR(s.st_mode)
            and not getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            BAD,
        )
    s = path.lstat()
    require(
        stat.S_ISREG(s.st_mode)
        and s.st_nlink == 1
        and s.st_dev == root.stat().st_dev
        and not getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
        BAD,
    )
    return path.read_bytes()


def _collect(root, destination=None):
    """Enumerate only known names and validated references. The index is never a path list."""
    import publish

    index = {}

    def visit(relative):
        path = Path(relative)
        data = _read(root, path)
        if destination:
            (destination / path).parent.mkdir(exist_ok=True, parents=True, mode=0o700)
            write_new(destination / path, data)
        index[path.as_posix()] = hashlib.sha256(data).hexdigest()
        return decode(data)

    files = {
        name: visit(name)
        for name in ("current.json", "managed.json", "draft.json", "retention.json", "backup-owners.json")
        if os.path.lexists(root / name)
    }
    require("current.json" in files or "draft.json" in files, BAD)
    ids = set(files.get("current.json", {}).values())
    if "draft.json" in files:
        ids.add(files["draft.json"]["base"])
    for record in files.get("managed.json", {}).values():
        ids.add(record["version"])
        if record["backup"]:
            ids.add(record["old_version"])
            backup = visit(Path("backups") / (publish.identifier(record["backup"]) + ".json"))
            require(digest(backup) == record["old_hash"], BAD)
    for version in ids - {None}:
        prefix = Path("versions") / publish.identifier(version)
        manifest = visit(prefix / "manifest.json")
        project = visit(prefix / "project.json")
        require(digest(project) == manifest["project"] and set(project["modes"]) == set(manifest["files"]), BAD)
        for mid, expected in manifest["files"].items():
            copy = visit(prefix / "import" / (publish.identifier(mid) + ".json"))
            require(digest(copy) == expected, BAD)
    return index


def verify(root):
    index = decode(_read(root, Path("index.json")))
    require(isinstance(index, dict) and index and index == _collect(root), BAD)


def preserve(folder):
    """Caller holds publishing.lock. Copy reachable recovery data once, without following links."""
    import publish

    target = folder / ORIGINAL
    state = publish.state(folder)
    draft = decode(_read(folder, Path("draft.json"))) if os.path.lexists(folder / "draft.json") else None
    if not state["active"] and not draft:
        return
    if state["active"]:
        version = publish.identifier(state["active"])
        active = decode(_read(folder, Path("versions") / version / "project.json"))
        if active["schema"] != 3 and (not draft or draft["project"]["schema"] == 4):
            return
    elif draft["project"]["schema"] == 4:
        return
    publish.available(folder)
    if os.path.lexists(target):
        # Resume only after checking the complete chain, including old backup files.
        verify(target)
        return
    # An existing v4 draft must not be mistaken for the pre-conversion original.
    require(not draft or draft["project"]["schema"] == 3, BAD)
    tmp = Path(tempfile.mkdtemp(dir=folder, prefix=".migration-"))
    try:
        index = _collect(folder, tmp)
        atomic(tmp / "index.json", index)
        verify(tmp)
        require(not os.path.lexists(target), BAD)
        tmp.rename(target)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)
