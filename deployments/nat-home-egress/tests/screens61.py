"""Capture real Tk windows in a private Xvfb, using synthetic records and a reviewed trial ZIP.

From client/ with P3_CORE set, Xvfb, xauth, Chinese fonts and ImageMagick installed:
  python3 -I -B ../tests/screens61.py trials/Workbench-r6.zip before --baseline
  python3 -I -B ../tests/screens61.py trials/Workbench-r6.1.zip after --sha256 <trusted-digest>

Only the layout fixture is supplied externally for r6, which predates that test.
Tk scaling simulates font/display scale. These are not native Windows DPI captures.
"""

import argparse
import hashlib
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import zipfile
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

R6 = "854939eda4aa41be4feecf8367e303621a3b299dcd4d7ebf2907b27e76f52818"


@contextmanager
def fixture(cls):
    case = cls()
    try:
        case.setUp()
        yield case
    finally:
        assert case.doCleanups()


def shot(window, out, name, posted=False):
    window.update()
    w, h = window.winfo_width(), window.winfo_height()
    target = out / (name + ".png")
    if posted:
        # A Tk combobox's popdown has its own window. Capture the application
        # rectangle from our private Xvfb so the actual list is included.
        bounds = f"{w}x{h}+{window.winfo_rootx()}+{window.winfo_rooty()}"
        source = ["root", "-crop", bounds, "+repage"]
    else:
        source = [str(window.winfo_id())]
    subprocess.run(["import", "-window", *source, "-strip", str(target)], check=True, timeout=10)
    raw = target.read_bytes()
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    assert (int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big")) == (w, h)
    print(name, w, h, flush=True)


def home(out, baseline):
    if baseline:
        fixture_path = Path(__file__).resolve().parents[1] / "client" / "test_layout.py"
        spec = importlib.util.spec_from_file_location("layout_fixture", fixture_path)
        layout = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(layout)
    else:
        import test_layout as layout

    def capture(root, app, idle, stage):
        assert abs(float(root.tk.call("tk", "scaling")) - 96 * pct / 7200) < 0.04
        if stage != "sets":
            tree = app.modes
            print("tree", tree.winfo_height(), tree.yview(), [tree.bbox(i) for i in tree.get_children()])
            shot(root, out, f"home-{stage}-{pct}")
            if not baseline and stage == "after" and pct == 100:
                app.show_checks()
                idle()
                dialog = root.grab_current()
                assert dialog.winfo_name() == "diagnostic_details"
                shot(dialog, out, "diagnostics")
                dialog.destroy()
                idle()
        elif not baseline:
            app.tabs.select(2)
            idle()
            combo = app.book.sets
            left, right = combo["values"]
            assert left[:8] != right[:8]
            root.tk.call("ttk::combobox::Post", combo._w)
            try:
                idle()
                assert app._grab_path().endswith(".popdown")
                shot(root, out, f"sets-{pct}", posted=True)
            finally:
                root.tk.call("ttk::combobox::Unpost", combo._w)
                idle()

    for pct in (100,) if baseline else (100, 125, 150):
        with fixture(layout.Layout) as case:
            case.checked_home(pct / 100, wide=pct != 100, capture=capture, baseline=baseline)


def open_page(case, page):
    import gui

    instance = gui.tk.Tk()
    instance.tk.call("tk", "scaling", 96 / 72)
    with patch.object(gui.tk, "Tk", return_value=instance):
        root, app, idle = case.open_gui()
    root.geometry("940x630+30+30")
    app.tabs.select(page)
    idle()
    return root, app, idle


def comparisons(out):
    import editor
    import test_compare
    from test_positions import find
    from test_workbench import snapshot

    for name, (home_row, lc) in zip(("scope", "network"), test_compare.equivalent_conditions(), strict=True):
        with fixture(test_compare.Fixture) as t:
            draft = t.pair()
            for sid in (t.a, t.b):
                draft.select(sid)
                p = deepcopy(draft.p)
                p["default"] = "LC"
                editor.edit_rule(p, home_row if sid == t.a else lc, p["rule_ids"][0])
                if sid == t.a:
                    editor.edit_rule(p, lc, index=1)
                draft.change(p)
            before = snapshot(t.root.parent)
            root, app, idle = open_page(t, 2)
            app.book.choose(t.a, t.av)
            idle()
            find(app.rules_page, "compare").invoke()
            idle()
            panel = root.grab_current()
            assert panel.winfo_name() == "compare"
            panel.geometry("900x580+32+32")
            labels = {pair: label for label, pair in panel.choices.items()}
            panel.left.set(labels[t.a, t.av])
            panel.right.set(labels[t.b, t.bv])
            idle()
            report = panel.title_text.get() + t.rendered(panel.notices)
            assert all(s in report for s in ("首条", "动作", "同一目标"))
            assert ("DNS 适用范围" in report) == (name == "scope")
            assert not panel.results and "仅条件或条数" not in report and "预计" not in report
            shot(panel, out, name + "-config")
            panel.target.set("example.org")
            panel.run.invoke()
            idle()
            assert [r.tag for r in panel.results] == ["HOME", "LC"]
            assert "匹配条件不同" not in t.rendered(panel.notices)
            shot(panel, out, name + "-target")
            panel.target.set("")
            idle()
            assert not panel.results
            panel.destroy()
            idle()
            assert snapshot(t.root.parent) == before


def archives(out):
    import test_removal
    from test_workbench import snapshot

    with fixture(test_removal.Removal) as t:
        t.remove(t.prepared())
        t.gone(t.bv)
        before = snapshot(t.root.parent)
        root, app, idle = open_page(t, 3)
        app.archive.open()
        idle()
        win = root.grab_current()
        assert win.winfo_name() == "history_preview" and t.bv not in win.ids.values()
        shot(win, out, "archive")
        win.toggle.invoke()
        idle()
        win.picker.current(0)
        win.preview_btn.invoke()
        idle()
        assert win.plan["mid"] == t.bv
        shot(win, out, "history")
        win.destroy()
        idle()
        assert snapshot(t.root.parent) == before


def run(archive, output, digest):
    assert not sys.flags.optimize and sys.flags.isolated
    raw = Path(archive).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == digest, "unexpected ZIP digest"
    core = Path(os.environ["P3_CORE"]).resolve(strict=True)
    version = subprocess.check_output([str(core), "version"], timeout=8)
    assert b"26.10.10" in version and b"701af60" in version
    print("ZIP", digest, flush=True)
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        trial = Path(tmp).resolve() / "trial"
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            assert z.testzip() is None and len(z.namelist()) == len(set(z.namelist()))
            for path in z.namelist():
                assert (trial / path).resolve().is_relative_to(trial)
            z.extractall(trial)
        os.environ["P3_CORE"] = str(core)
        os.environ["LOCALAPPDATA"] = tmp
        sys.path.insert(0, str(trial))
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError),
            patch("socket.socket.connect", side_effect=AssertionError),
        ):
            import gui
            import test_workbench

            assert all(Path(m.__file__).resolve().parent == trial for m in (gui, test_workbench))
            home(out, baseline=digest == R6)
            if digest != R6:
                comparisons(out)
                archives(out)
    print("Synthetic file snapshots unchanged during checks and previews.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("out", type=Path)
    version = parser.add_mutually_exclusive_group(required=True)
    version.add_argument("--baseline", action="store_true")
    version.add_argument("--sha256")
    args = parser.parse_args()
    # Never use a pre-existing display, even if the caller has one.
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "XAUTHORITY")}
    subprocess.run(
        [
            "xvfb-run",
            "-a",
            "-s",
            "-screen 0 1600x1000x24 -nolisten tcp",
            sys.executable,
            "-I",
            "-B",
            "-X",
            "utf8",
            "-c",
            "import runpy,sys; runpy.run_path(sys.argv[1])['run'](*sys.argv[2:])",
            str(Path(__file__).resolve()),
            str(args.archive),
            str(args.out),
            R6 if args.baseline else args.sha256,
        ],
        env=env,
        check=True,
    )


if __name__ == "__main__":
    main()
