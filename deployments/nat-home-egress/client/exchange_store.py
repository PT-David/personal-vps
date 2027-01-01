"""Local high-water marks for opt-in PPM exports. Never stored in versioned project snapshots."""

import hashlib
import os
import platform
import stat
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import migration
import ppm_plan as wire
from common import Refused, atomic_bytes, decode, digest, packed, require, transaction

LEDGER = "ppm-export-v1.json"
CHANGED = "文件在预览后已更换或内容有变，请重新打开 PPM 方案"
DAMAGED = "交换记录不完整或版本未知，请保留现场并恢复相应备份"
INVALID = "请使用独立的本机常规文件，不能使用网络路径、链接或重解析点"
EXISTS = "目标文件已存在或位于受保护目录。请另选新的 JSON 文件"


class Copied(Refused):
    """Only an explicit new-project confirmation can start an independent copy."""


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def _plain(path, directory):
    info = path.lstat()
    allowed = (
        stat.S_ISDIR(info.st_mode) if directory else (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    )
    require(
        allowed and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
        INVALID,
    )
    return info


def _parent(file):
    require(
        file.is_absolute()
        and ".." not in file.parts
        and not file.anchor.startswith("\\\\")
        and ":" not in file.name
        and "\\" not in file.name,
        INVALID,
    )
    if os.name == "nt":
        import ctypes

        require(ctypes.windll.kernel32.GetDriveTypeW(file.anchor) in (2, 3, 6), INVALID)
    for part in reversed(file.parents):
        _plain(part, True)
    p = file.parent.stat()
    return p.st_dev, p.st_ino


def read(path, limit):
    _parent(path)
    before = _plain(path, False)
    require(before.st_size <= limit, "文件过大，请核对来源及 2 MiB 交换限制")
    data = migration._read(path.parent, Path(path.name))
    after = _plain(path, False)
    require(
        os.path.samestat(before, after)
        and len(data) == before.st_size == after.st_size
        and before.st_mtime_ns == after.st_mtime_ns,
        CHANGED,
    )
    return data, (before.st_dev, before.st_ino, before.st_mtime_ns, len(data), sha(data))


@dataclass(frozen=True)
class Catalog:
    path: Path
    stamp: tuple
    blob: bytes

    def document(self):
        return wire.catalog(self.blob)

    def check(self):
        require(read(self.path, wire.LIMIT) == (self.blob, self.stamp), CHANGED)


def read_catalog(path):
    path = Path(path)
    require(path.suffix.lower() == ".json", wire.CATALOG)
    data, stamp = read(path, wire.LIMIT)
    wire.catalog(data)
    return Catalog(path, stamp, data)


def source_token(draft):
    draft._check()
    require(draft.base, "请先保存并生成一个组合")
    root = draft.folder
    version = root / "versions" / draft.base
    paths = [root / "current.json", version / "manifest.json", version / "project.json"]
    paths += [version / "import" / (k + ".json") for k in sorted(draft.info["files"])]
    if draft.token:
        paths.append(draft.path)
    return tuple(read(path, 32 * 1024 * 1024)[1] for path in paths)


def _valid_hash(v):
    return isinstance(v, str) and len(v) == 64 and all(c in "0123456789abcdef" for c in v)


def _validate(doc):
    wire.exact(doc, "schema owner projectId catalog catalogs bindings books modes")
    require(
        type(doc["schema"]) is int
        and doc["schema"] == 1
        and _valid_hash(doc["owner"])
        and wire.identifier(doc["projectId"]),
        DAMAGED,
    )
    for group in ("bindings", "books", "modes"):
        require(isinstance(doc[group], dict) and all(wire.identifier(k) for k in doc[group]), DAMAGED)
    seen = doc["catalogs"]
    require(
        isinstance(seen, dict) and wire.identifier(doc["catalog"]) and doc["catalog"] in seen, DAMAGED
    )
    for key, ref in seen.items():
        wire.exact(ref, "revision hash")
        require(
            wire.identifier(key) and wire.revision(ref["revision"]) and _valid_hash(ref["hash"]), DAMAGED
        )
    for row in doc["bindings"].values():
        wire.exact(row, "nodeId source remote")
        require(
            wire.identifier(row["nodeId"]) and _valid_hash(row["source"]) and _valid_hash(row["remote"]),
            DAMAGED,
        )
    require(len({r["nodeId"] for r in doc["bindings"].values()}) == len(doc["bindings"]), DAMAGED)
    for group in ("books", "modes"):
        for row in doc[group].values():
            wire.exact(row, "revision hash" + (" sid alias" if group == "modes" else ""))
            require(wire.revision(row["revision"]) and _valid_hash(row["hash"]), DAMAGED)
            if group == "modes":
                require(
                    wire.identifier(row["sid"])
                    and row["sid"] in doc["books"]
                    and (row["alias"] == "" or wire.public_name(row["alias"])),
                    DAMAGED,
                )


def _pack(state, pending):
    _validate(state)
    value = dict(state=state, pending=pending)
    data = packed(dict(value, checksum=digest(value))).encode()
    require(len(data) <= 8 * 1024 * 1024, "交换记录过大，保留原件")
    return data


def _unpack(blob):
    try:
        doc = decode(blob)
        wire.exact(doc, "state pending checksum")
        checksum = doc.pop("checksum")
        require(
            checksum == digest(doc) and (doc["pending"] == "" or _valid_hash(doc["pending"])), DAMAGED
        )
        _validate(doc["state"])
        return doc["state"], doc["pending"]
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
        raise Refused(DAMAGED) from None


def _state(file):
    if not os.path.lexists(file):
        return None
    return read(file, 8 * 1024 * 1024)


def _origin(folder):
    # Distinguish a restored/copy directory from a mere rename of a rule or combination.
    info = folder.stat()
    return digest([os.path.normcase(str(folder.resolve())), platform.node(), info.st_dev, info.st_ino])


def new_id():
    return uuid4().hex


class Store:
    def __init__(self, draft, *, fork=False):
        self.draft = draft
        self.file = draft.folder / LEDGER
        self.source = source_token(draft)
        self.start = _state(self.file)
        self.pending = ""
        owner = _origin(draft.folder)
        if self.start:
            old, self.pending = _unpack(self.start[0])
            if old["owner"] == owner:
                require(not fork, "项目位置未变，请沿用现有来源")
                self.state = old
                return
            if not fork:
                raise Copied("检测到工作区副本或换机。请确认按新来源导出并重新核对线路。")
        self.pending = ""
        self.state = dict(
            schema=1,
            owner=owner,
            projectId=new_id(),
            catalog="",
            catalogs={},
            bindings={},
            books={},
            modes={},
        )

    def guard(self, catalog, start):
        require(
            _origin(self.draft.folder) == self.state["owner"]
            and source_token(self.draft) == self.source
            and _state(self.file) == start,
            CHANGED,
        )
        catalog.check()

    def deliver(self, catalog, blob, state, dest, protected):
        """Publish by create-only rename/link. Reserve the revision before making any bytes visible."""
        dest = Path(dest)
        parent = _parent(dest)
        require(
            dest.suffix.lower() == ".json"
            and not os.path.lexists(dest)
            and all(not dest.resolve().is_relative_to(Path(root).resolve()) for root in protected),
            EXISTS,
        )
        staged = dest.with_name("." + uuid4().hex + ".part")
        reservation = _pack(state, sha(blob))
        final = _pack(state, "")
        with transaction(self.draft.folder, archive=True):

            def verify(start):
                self.guard(catalog, start)
                require(parent == _parent(dest) and not os.path.lexists(dest), EXISTS)

            verify(self.start)
            written = False
            reserved = None
            temp_id = None
            try:
                with staged.open("xb") as f:
                    temp_id = _plain(staged, False)
                    require(f.write(blob) == len(blob), "写入不完整")
                    f.flush()
                    os.fsync(f.fileno())
                atomic_bytes(self.file, reservation, before_replace=lambda: verify(self.start))
                reserved = _state(self.file)
                require(reserved and reserved[0] == reservation, CHANGED)
                verify(reserved)
                require(
                    read(staged, wire.LIMIT)[0] == blob and os.path.samestat(temp_id, staged.lstat()),
                    CHANGED,
                )
                if os.name == "nt":
                    # Windows rename refuses an existing destination, including a racing writer.
                    os.rename(staged, dest)
                else:
                    os.link(staged, dest, follow_symlinks=False)
                written = True
                if os.name != "nt":
                    staged.unlink()
                require(read(dest, wire.LIMIT)[0] == blob, CHANGED)
                atomic_bytes(self.file, final, before_replace=lambda: self.guard(catalog, reserved))
            except Exception as exc:
                if written:
                    # A process loss here also leaves the reserved high-water mark. Never overwrite a delivery.
                    raise Refused(
                        "文件可能已另存。已预留修订，重新打开后核对摘要，勿覆盖已有文件"
                    ) from None
                if reserved and reserved[0] == reservation and _state(self.file) == reserved:
                    if self.start:
                        atomic_bytes(
                            self.file,
                            self.start[0],
                            before_replace=lambda: require(_state(self.file) == reserved, CHANGED),
                        )
                    else:
                        self.file.unlink()
                if isinstance(exc, Refused):
                    raise
                raise Refused("未能另存，检查本机目录权限及可用空间后重试") from None
            finally:
                if temp_id and os.path.lexists(staged) and os.path.samestat(temp_id, staged.lstat()):
                    staged.unlink()
