"""Run from a verified extracted trial under Xvfb, or in a disposable Windows session."""

import gc
from pathlib import Path
import sys
import threading
import tkinter as tk
import unittest
import weakref
from unittest.mock import patch


def main():
    sys.path.insert(0, str(Path.cwd()))
    from test_archive_scope import ArchiveScope
    from test_archive_list import ArchiveList

    refs, finalized = [], []
    original = tk.Tk.__init__

    def init(root, *args, **kwargs):
        original(root, *args, **kwargs)
        refs.append(weakref.ref(root))
        weakref.finalize(
            root, lambda: finalized.append(threading.current_thread() is threading.main_thread())
        )

    # Defer automatic collection, so the checks cannot pass by accident due
    # to unrelated allocations. Explicit collection remains available.
    gc.collect()
    enabled = gc.isenabled()
    gc.disable()
    try:
        with patch.object(tk.Tk, "__init__", init):
            suite = unittest.TestSuite(
                unittest.defaultTestLoader.loadTestsFromTestCase(cls) for cls in (ArchiveList, ArchiveScope)
            )
            result = unittest.TextTestRunner().run(suite)
            assert result.wasSuccessful() and not result.skipped
            live = sum(ref() is not None for ref in refs)
            print("Tk roots", len(refs), "left", live, "finalized on main thread", sum(finalized))
            assert refs and live == 0 and len(refs) == sum(finalized)
    finally:
        if enabled:
            gc.enable()
        gc.collect()


if __name__ == "__main__":
    main()
