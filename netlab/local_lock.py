"""Process-owned advisory locks shared by the portable entry points."""
import os
import time


class Busy(ValueError):
    pass


class FileLease:
    def __init__(self, root, name):
        directory = root / "data"
        if not directory.resolve().is_relative_to(root):
            raise ValueError("数据锁目录超出便携目录。")
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / (name + ".lock")
        if self.path.is_symlink():
            raise ValueError("数据锁路径无效。")
        self.handle = None

    def acquire(self, *, seconds=0):
        deadline = time.monotonic() + seconds
        handle = self.path.open("a+b")
        try:
            while True:
                handle.seek(0)
                try:
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as error:
                    if time.monotonic() >= deadline:
                        raise Busy("当前已有检测或管理进程在使用此功能。") from error
                    time.sleep(0.04)
                else:
                    self.handle = handle
                    return self
        except BaseException:
            handle.close()
            raise

    def close(self):
        if self.handle is not None:
            self.handle.close()
            self.handle = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *_):
        self.close()
