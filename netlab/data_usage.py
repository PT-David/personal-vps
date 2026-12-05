"""Measure the portable data on demand, excluding the program and linked files."""
from contextlib import closing
from stat import FILE_ATTRIBUTE_REPARSE_POINT, S_ISDIR, S_ISREG


def data_usage(store):
    seen = set()
    incomplete = False

    def size(path):
        nonlocal incomplete
        try:
            entry = path.lstat()
            if getattr(entry, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT or path.resolve() != path:
                return 0
            if S_ISDIR(entry.st_mode):
                return sum(size(child) for child in path.iterdir())
            if S_ISREG(entry.st_mode):
                identity = entry.st_dev, entry.st_ino
                if entry.st_ino and identity in seen:
                    return 0
                if entry.st_ino:
                    seen.add(identity)
                return entry.st_size
        except FileNotFoundError:
            return 0
        except (OSError, RuntimeError):
            incomplete = True
        return 0

    with closing(store.connect()) as connection:
        connection.execute("BEGIN")
        page_size = connection.execute("PRAGMA page_size").fetchone()[0]
        pages = connection.execute("PRAGMA page_count").fetchone()[0]
        free_pages = connection.execute("PRAGMA freelist_count").fetchone()[0]
    database = {"main_bytes": size(store.db), "page_size": page_size, "pages": pages,
                "free_pages": free_pages, "reclaimable_bytes": page_size * free_pages}
    for name in ("wal", "shm", "journal"):
        database[f"{name}_bytes"] = size(store.db.with_name(f"{store.db.name}-{name}"))
    groups = {name: size(store.root / name) for name in ("reports", "backups", "logs", "exports")}
    return {"database": database, "groups": groups,
            "total_bytes": sum(value for name, value in database.items()
                               if name.endswith("_bytes") and name != "reclaimable_bytes") + sum(groups.values()),
            "incomplete": incomplete}
