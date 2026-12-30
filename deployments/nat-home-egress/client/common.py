"""Local-only state and safe error messages. Keep raw exceptions out of UI and JSON."""

import hashlib
import json
import os
import sqlite3
import subprocess
import uuid
from contextlib import contextmanager
from pathlib import Path

DEFAULT = Path(os.environ.get("LOCALAPPDATA", Path.cwd())) / "VPS-P3D2"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Refused(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise Refused(reason)


def unique(pairs):
    result = {}
    for k, v in pairs:
        require(k not in result, "JSON 键重复")
        result[k] = v
    return result


def decode(data):
    if isinstance(data, bytes):
        data = data.decode("utf-8-sig")
    return json.loads(data, object_pairs_hook=unique)


def packed(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(obj):
    return hashlib.sha256(packed(obj).encode()).hexdigest()


def one(items, message):
    items = list(items)
    require(len(items) == 1, message)
    return items[0]


def file_json(path):
    return decode(path.read_bytes())


def write_new(path, data):
    with path.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def atomic(path, value):
    atomic_bytes(path, packed(value).encode())


def atomic_bytes(path, data, *, before_replace=None):
    temp = path.with_name("." + uuid.uuid4().hex + ".tmp")
    try:
        write_new(temp, data)
        if before_replace:
            before_replace()
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def _archive_lock(lock):
    """POSIX has no O_TEMPORARY. Recover only our own unlocked cleanup marker."""
    import fcntl
    import stat

    busy = "另一个窗口正在保存。请等它完成，再重新打开本工具"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        created = True
    except FileExistsError:
        attrs = lock.lstat()
        require(stat.S_ISREG(attrs.st_mode) and attrs.st_nlink == 1 and 0 < attrs.st_size < 128, busy)
        fd = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        created = False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused(busy) from None
        attrs = os.fstat(fd)
        require(
            stat.S_ISREG(attrs.st_mode) and attrs.st_nlink == 1 and os.path.samestat(attrs, lock.lstat()),
            busy,
        )
        mark = f"archive-cleanup-v1 {attrs.st_dev} {attrs.st_ino}\n".encode("ascii")
        if created:
            require(os.write(fd, mark) == len(mark), busy)
        else:
            require(os.read(fd, 128) == mark, busy)
        try:
            yield
        finally:
            if os.path.samestat(attrs, lock.lstat()) and os.fstat(fd).st_nlink == 1:
                lock.unlink()
    finally:
        os.close(fd)


@contextmanager
def transaction(folder, *, archive=False):
    folder.mkdir(exist_ok=True, parents=True, mode=0o700)
    lock = folder / "publishing.lock"
    if archive and os.name == "posix":
        with _archive_lock(lock):
            yield
        return
    try:
        # On Windows the kernel removes our exclusive marker even if the process is killed.
        # Never delete a marker owned by a concurrent or legacy client.
        temporary = getattr(os, "O_TEMPORARY", 0)
        handle = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY | temporary, 0o600)
    except (FileExistsError, PermissionError) as exc:
        if isinstance(exc, PermissionError) and not lock.exists():
            raise
        raise Refused("另一个窗口正在保存。请等它完成，再重新打开本工具") from exc
    try:
        yield
    finally:
        os.close(handle)
        if not temporary:
            lock.unlink(missing_ok=True)


def reason(exc):
    if isinstance(exc, Refused):
        return str(exc)
    if isinstance(exc, sqlite3.Error):
        return "读取节点库失败。请确认是 v2rayN 7.25.6 并等待保存完成"
    if isinstance(exc, FileNotFoundError):
        return "缺少所选程序、文件或配置。请重新定位安装目录及数据目录"
    if isinstance(exc, PermissionError):
        return "当前用户无法读取或保存该文件。请检查所选目录，无需关闭防护"
    if isinstance(exc, (ValueError, KeyError, TypeError, IndexError)):
        return "数据格式或字段不兼容。请核对导入内容、版本和节点类型"
    if isinstance(exc, OSError):
        return "本机文件或连接不可用。请检查目录、磁盘空间和本地监听"
    return "操作未完成，请使用只读诊断核对当前步骤"


def run_local(stage, cmd, timeout, **kwargs):
    try:
        result = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW, timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired:
        raise Refused(f"{stage}超时（{timeout} 秒）。请等待进程稳定再试，检查本地程序能否正常启动") from None
    except OSError as exc:
        raise Refused(stage + "未启动。" + reason(exc)) from None
    require(result.returncode == 0, f"{stage}退出码 {result.returncode}。请核对版本、配置与本机访问权限")
    return result.stdout
