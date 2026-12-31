"""PR #30. Reproduce the 20 cells against the read-only 8.4 ZIP, then exercise the replacement."""

import gc
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch
import zipfile

HERE = Path(__file__).resolve().parent
CLIENT = HERE.parent / "client"


def use(path):
    sys.path[:0] = [str(path), str(HERE)]


def compare(old, trial, evidence):
    # Test-only entry and family flags come from Options. Xray syntax and version are real.
    use(old)
    sys.path.append(str(trial))
    import editor
    import publish
    import test_save30 as matrix
    import test_workbench
    from common import Refused

    assert Path(publish.__file__).parent == old and Path(matrix.__file__).parent == trial
    results = []
    for state in matrix.STATES:
        for cond in matrix.CONDITIONS:
            x, child = matrix.setup(state, cond)
            try:
                matrix.edit(x.d)
                matrix.environment(x, cond)
                before = test_workbench.snapshot(x.folder.parent)
                held = bool(child and cond != "baseline")
                try:
                    plan = x.d.plan()
                    assert not held and set([x.vl, x.hy, x.hop]) <= set(plan["changed"])
                except Refused as error:
                    assert held and "原生入口、地址族" in str(error)
                assert test_workbench.snapshot(x.folder.parent) == before
                results.append(dict(state=state, environment=cond, refused84=held))
                if state == "bound" and cond == "mtu":
                    with tempfile.TemporaryDirectory() as safe:
                        backup = Path(safe) / "backup"
                        shutil.copytree(x.folder.parent, backup, copy_function=shutil.copy2)
                        subprocess.run(
                            [
                                sys.executable,
                                "-I",
                                "-B",
                                "-X",
                                "utf8",
                                __file__,
                                "upgrade",
                                str(trial),
                                str(x.folder),
                                x.hy,
                                child,
                                str(evidence),
                            ],
                            check=True,
                            timeout=185,
                        )
                        # Only this owned test directory is switched. No merge or destructive cleanup.
                        client = x.folder.parent
                        client.rename(Path(safe) / "after")
                        backup.rename(client)
                        assert test_workbench.snapshot(client) == before
                        loaded = editor.Draft(x.folder)
                        assert loaded.dirty and loaded.project == x.d.project
                        assert publish.managed(x.folder)[child]["id"] == "i3"
                        print("review30 exact 8.4 state, files, grants and draft recovered", flush=True)
            finally:
                x.doCleanups()
    assert sum(r["refused84"] for r in results) == 9
    (evidence / "baseline.json").write_text(json.dumps(results, indent=2), encoding="ascii")


def upgrade(trial, folder, hy, child, evidence):
    use(trial)
    import desktop
    import editor
    import native_tun
    import publish
    import sources
    import verify_windows
    from common import file_json, atomic
    from test_workbench import snapshot, Workbench

    assert Path(publish.__file__).parent == trial
    old = snapshot(folder.parent)
    record = publish.managed(folder)
    d = editor.Draft(folder)
    assert d.dirty and set(record) == set(d.saved["modes"])
    root = Path(d.saved["location"]["data"])
    files = {k: publish.bound_file(folder, k).read_bytes() for k in record}
    with (
        patch("sources.windows_query", return_value="7.25.6"),
        patch.object(native_tun, "families", return_value=native_tun.Families(True, True, False, False)),
        patch.object(native_tun, "verify_build", return_value=""),
        patch("inbound_check.frontend", return_value="未见同源前置进程"),
        patch.object(verify_windows, "listener", return_value=Workbench().listener()),
    ):
        ui = desktop.Driver(folder, evidence)
        try:
            ui.app.paint_home(hy)
            ui.wait()
            for accept in (False, True):
                ui.app.review(ui.app.draft.plan())
                ui.wait()
                review = ui.scope()
                assert ui.modal("publish") and "MTU" in review.details()
                review.toggle(child)
                assert child not in review.included
                for mid in review.included ^ {hy}:
                    review.toggle(mid)
                assert review.included == {hy}
                assert snapshot(folder.parent) == old
                if accept:
                    ui.snap("save-ordinary")
                    ui.confirm("publish")
                else:
                    ui.click("cancel")
                    assert snapshot(folder.parent) == old
            assert not ui.app.draft.dirty
            assert {k for k in files if publish.bound_file(folder, k).read_bytes() != files[k]} == {hy}
            assert publish.managed(folder)[child] == record[child]
            # Simulated reload of ordinary, never a real device or process.
            atomic(sources.live_path(root), file_json(publish.bound_file(folder, hy)))
            ui.reopen()
            ui.app.paint_home(child)
            ui.wait()
            assert "旧 v1" in ui.app.modes.item(child, "values")
            assert not ui.app.draft.generated(child)
            ui.snap("reopened")
            before = snapshot(folder.parent)
            for accept in (False, True):
                ui.app.mode_details()
                ui.wait()
                assert "MTU" in ui.scope().contents.get("1.0", "end")
                ui.snap("hold-reason")
                ui.click("recheck_tun")
                assert ui.modal("recheck_tun")
                ui.snap("rebuild")
                assert before == snapshot(folder.parent)
                if not accept:
                    ui.click("cancel")
                else:
                    ui.confirm("recheck_tun")
            assert ui.app.draft.generated(child)
            assert publish.scan(folder)[child]["status"] == "outdated"
            assert publish.managed(folder)[child] == record[child]
            ui.app.review(ui.app.draft.plan())
            ui.wait()
            assert not ui.scope().included
            ui.scope().toggle(child)
            assert ui.scope().included == {child}
            ui.snap("only-tun")
            ui.confirm("publish")
            assert publish.scan(folder)[child]["status"] == "bound"
            assert {k for k in files if publish.bound_file(folder, k).read_bytes() != files[k]} == {hy, child}
            assert publish.apply(folder, hy, True, restore=True)
            assert publish.bound_file(folder, hy).read_bytes() == files[hy]
            print(
                "review30 8.4 bound project + draft, cancel, HY2 only, reopen, explicit review, "
                "native local-only, deferred copy alone, ordinary restore",
                flush=True,
            )
        finally:
            ui.app.close()
        del ui
        gc.collect()


def main(evidence):
    from matrix19 import TRIALS

    trial = CLIENT
    if os.name == "nt":
        assert os.environ["GITHUB_ACTIONS"] == "true"
        tmp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
        trial = (tmp / "中文 双出口 P3D").resolve(strict=True)
        assert trial.is_relative_to(tmp) and Path(os.environ["P3_CORE"]).resolve().is_relative_to(tmp)
        assert evidence.is_relative_to(tmp)
    evidence.mkdir(parents=True, exist_ok=False)
    before = CLIENT / "trials/Workbench-r8.4.zip"
    assert hashlib.sha256(before.read_bytes()).hexdigest() == TRIALS[before.name]
    with tempfile.TemporaryDirectory() as directory:
        older = Path(directory).resolve() / "original"
        with zipfile.ZipFile(before) as z:
            assert len(z.namelist()) == 101 and not z.testzip()
            z.extractall(older)
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-X",
                "utf8",
                __file__,
                "before",
                str(older),
                str(trial),
                str(evidence),
            ],
            timeout=530,
            check=True,
        )
    use(trial)
    import test_save30 as matrix

    results = json.loads((evidence / "baseline.json").read_text())
    for r in results:
        state, cond = r["state"], r["environment"]
        x, child = matrix.setup(state, cond)
        try:
            r.update(matrix.cell(x, child, cond))
            assert r["held"] == r["refused84"]
            print(
                "review30",
                state,
                cond,
                "held" if r["held"] else "current",
                "ordinary saved and reopened",
                flush=True,
            )
        finally:
            x.doCleanups()
    assert len(results) == 20
    (evidence / "matrix.json").write_text(json.dumps(results, indent=2), encoding="ascii")


if __name__ == "__main__":
    assert sys.flags.isolated and not sys.flags.optimize and os.environ.get("P3_CORE")
    sys.path.insert(0, str(HERE))
    if sys.argv[1] == "before":
        compare(*(Path(a) for a in sys.argv[2:]))
    elif sys.argv[1] == "upgrade":
        upgrade(Path(sys.argv[2]), Path(sys.argv[3]), *sys.argv[4:6], Path(sys.argv[6]))
    else:
        main(Path(sys.argv[1]).resolve())
