"""Capture four real Tk dialogs from a verified trial. Run with -I -B in a private Xvfb."""

import argparse
import hashlib
import io
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch


def capture(out, trial):
    from screens61 import fixture, shot

    import gui
    import test_combo18
    import test_multi18
    import test_preview18
    from test_workbench import snapshot

    for module in (gui, test_combo18, test_multi18, test_preview18):
        assert Path(module.__file__).resolve().parent == trial

    def selected(win, key):
        if key in ("manager", "daily"):
            shot(win, out, "exits" if key == "manager" else key)

    with fixture(test_combo18.MultiExit) as case:
        case.multi(capture=selected)
    with fixture(test_preview18.Predictions) as case:
        before = snapshot(case.folder)
        panel = case.both()
        panel.target.set("b.example.org")
        panel.run.invoke()
        case.root.update()
        assert [(r.number, r.tag) for r in panel.results] == [(2, "LC")] * 2
        assert panel.view.rows[2][1:3] == ("HY2", "VLESS")
        shot(panel, out, "switch")
        panel.destroy()
        assert snapshot(case.folder) == before
    with fixture(test_multi18.Multi) as case:
        case.four(True)
        root, app, idle = case.open_gui()
        root.geometry("1120x752")
        app.paint_home(case.av)
        idle()
        before = snapshot(case.root.parent)
        app.preview_scope({case.a}, True)
        idle()
        win = root.grab_current()
        assert win.winfo_name() == "missing_routes"
        assert win.table.item("0", "values")[2:4] == ("日本", "第 3 条")
        shot(win, out, "missing")
        win.accept.invoke()
        idle()
        combo = root.grab_current()
        combo.vless.invoke()
        idle()
        assert case.jp in combo.chosen()
        combo.destroy()
        idle()
        assert snapshot(case.root.parent) == before


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    assert not sys.flags.optimize and sys.flags.isolated
    raw = args.archive.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == args.sha256
    core = Path(os.environ["P3_CORE"]).resolve(strict=True)
    version = subprocess.check_output([str(core), "version"], timeout=8)
    assert b"26.10.10" in version and b"701af60" in version
    print("ZIP", args.sha256, flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        trial = Path(tmp).resolve() / "trial"
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            assert z.testzip() is None and len(z.namelist()) == len(set(z.namelist()))
            for path in z.namelist():
                assert (trial / path).resolve().is_relative_to(trial)
            z.extractall(trial)
        os.environ["P3_CORE"] = str(core)
        os.environ["LOCALAPPDATA"] = tmp
        sys.path[:0] = [str(trial), str(Path(__file__).resolve().parent)]
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError),
            patch("socket.socket.connect", side_effect=AssertionError),
        ):
            capture(args.out, trial)


if __name__ == "__main__":
    main()
