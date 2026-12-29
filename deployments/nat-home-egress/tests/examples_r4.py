"""Recreate synthetic review examples on a disposable Xvfb display. No user installation."""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "client"))
import test_activity
import test_archive_list
import test_positions


def snap(widget, key, prefix="r4"):
    widget.update()
    target = HERE / "examples" / (prefix + "-" + key + ".png")
    target.parent.mkdir(exist_ok=True)
    subprocess.run(
        ["import", "-window", str(widget.winfo_id()), "-strip", str(target)], check=True, timeout=8
    )


def main():
    case = test_activity.Activity()
    try:
        case.setUp()
        case.activate(case.av)
        root, app, idle = case.open_gui()
        root.geometry("940x630")
        app.paint_home(case.bv)
        with patch("verify_windows.listener", return_value=case.listener()):
            app.check.invoke()
            idle()
        snap(root, "home")
        app.open_faq("检查加载")
        snap(root.grab_current(), "help")
    finally:
        case.doCleanups()
    case = test_archive_list.ArchiveList()
    try:
        case.setUp()
        case.backup(case.b, case.original)
        win = case.modal()
        win.toggle.invoke()
        win.picker.current(0)
        win.preview_btn.invoke()
        snap(win, "history")
    finally:
        case.doCleanups()
    case = test_positions.Positions()
    try:
        case.setUp()
        case.open()
        win = case.insert(4)
        snap(win, "insert")
        win.accept.invoke()
        snap(case.root.grab_current(), "preview")
    finally:
        case.doCleanups()


if __name__ == "__main__":
    assert os.name == "posix" and os.environ.get("P3_CORE")
    main()
