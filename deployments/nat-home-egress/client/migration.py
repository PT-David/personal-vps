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
    path = root / relative
    require(
        root.resolve(strict=True) == root.absolute()
        and ".." not in relative.parts
        and not relative.is_absolute()
        and path.resolve(strict=True) == path.absolute(),
        BAD,
    )
    for parent in path.relative_to(root).parents:
        s = (root / parent).lstat()
        require(
            stat.S_ISDIR(s.st_mode)
            and not getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            BAD,
        )
    s = path.lstat()
    require(
        stat.S_ISREG(s.st_mode)
        and s.st_nlink == 1
        and not getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
        BAD,
    )
    return path.read_bytes()


def verify(root):
    index = decode(_read(root, Path("index.json")))
    require(isinstance(index, dict) and index and ("current.json" in index or "draft.json" in index), BAD)
    for file, expected in index.items():
        require(hashlib.sha256(_read(root, Path(file))).hexdigest() == expected, BAD)


def preserve(folder):
    """Caller holds publishing.lock. Copy reachable recovery data once, without following links."""
    import publish

    target = folder / ORIGINAL
    if os.path.lexists(target):
        # An interrupted construction has a private temporary name, never this final name.
        require(
            target.is_dir()
            and target.resolve(strict=True) == target.absolute()
            and (target / "index.json").is_file(),
            BAD,
        )
        return
    state = publish.state(folder)
    draft = decode(_read(folder, Path("draft.json"))) if os.path.lexists(folder / "draft.json") else None
    if not state["active"] and not draft:
        return
    if draft and draft["project"]["schema"] == 4:
        return
    if state["active"]:
        version = publish.identifier(state["active"])
        active = decode(_read(folder, Path("versions") / version / "project.json"))
        if active["schema"] != 3:
            return
    publish.available(folder)
    tmp = Path(tempfile.mkdtemp(dir=folder, prefix=".migration-"))
    index = {}

    def copy(relative):
        path = Path(relative)
        data = _read(folder, path)
        (tmp / path).parent.mkdir(exist_ok=True, parents=True, mode=0o700)
        write_new(tmp / path, data)
        index[path.as_posix()] = hashlib.sha256(data).hexdigest()
        return decode(data)

    try:
        for name in ("current.json", "managed.json", "draft.json", "retention.json"):
            if os.path.lexists(folder / name):
                copy(name)
        ids = set(state.values())
        if draft:
            ids.add(draft["base"])
        for record in publish.managed(folder).values():
            ids.add(record["version"])
            if record["backup"]:
                ids.add(record["old_version"])
                backup = copy(Path("backups") / (publish.identifier(record["backup"]) + ".json"))
                require(digest(backup) == record["old_hash"], BAD)
        for version in ids - {None}:
            prefix = Path("versions") / publish.identifier(version)
            manifest = copy(prefix / "manifest.json")
            copy(prefix / "project.json")
            for mid in manifest["files"]:
                copy(prefix / "import" / (publish.identifier(mid) + ".json"))
            publish.revision(tmp, version)
        atomic(tmp / "index.json", index)
        verify(tmp)
        require(not os.path.lexists(target), BAD)
        tmp.rename(target)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)
