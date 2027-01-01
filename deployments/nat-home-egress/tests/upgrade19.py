"""Open and restore a pinned previous trial around the ZIP under test, on an isolated path."""

import gc
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

CLIENT = Path(__file__).resolve().parents[1] / "client"
BASELINES = {
    "r8.6": (113, "2ec5b1172a11698006852168fa14ac48763d5e38d8e94847983dcdcfc386a527"),
    "r8.5": (104, "5de7a63a23020c575751ac3a5f73055ff3286ad561349b64785d9746c0d009f7"),
    "r8.4.1": (102, "5cd7b2a9fa958f289c8a5acb9549c5e856b33a0a9d0de878d745733079252b81"),
    "r8.4": (101, "4f0a46930eae55e7961be8f87b0bb36f0c39f257ec5ff192038b320524438986"),
    "r8.3": (95, "d375cde4b421d3cddd08c40fb2d1faf45cfceb6162ef979c197ef2fbbfcc030d"),
    "r8.2": (93, "42875f7540b3016ba94b3fcda4a77b3c462796279878225eb88388770a820f70"),
    "r8.1": (89, "3d5cf378024dab26a1ba69858f0a326316e1517c01c3194ec80e0560964628ca"),
    "r7": (81, "74907a783c83c1885e3811c20db4c446462ca7c424a3e6df24b42ca51bfc73ad"),
    "r8": (87, "7ec612594a4b4cbdfc23c8d175b50c5ad54bd2c4e9a0cac8694d81999ae45271"),
}


def upgrade(stage):
    import books
    import editor
    import gui
    import probes
    import publish
    import test_verification19
    from test_workbench import snapshot

    before = snapshot(stage)
    folder = stage / "tool"
    d = editor.Draft(folder)
    project = d.saved
    old = publish.state(folder)
    root = Path(project["location"]["data"])
    assert root == stage / "合成 样例"
    ids = {v["name"]: k for k, v in project["modes"].items()}
    daily, backup, social = ids["日常"], ids["TCP 备用"], ids["智能｜社交｜VLESS"]
    a, b = (project["modes"][k]["rule_set"] for k in (daily, social))
    assert d.pending() == ({a, b}, False)
    unchanged = d.project["rule_sets"][b], d.stacks[b]
    grants = publish.managed(folder)
    assert set(grants) == {daily, backup, social}
    assert len(probes.targets(books.for_mode(project, daily))) == 4
    assert probes.targets(books.for_mode(project, social)) == probes.LEGACY
    top = gui.tk.Tk()
    app = gui.App(top, folder, auto=False)
    try:
        top.update()
        assert app.stage == 5 and not app.error
        assert set(app.modes.get_children()) == set(grants)
        assert app.draft.saved == project and app.draft.project == d.project
    finally:
        app.close()
    del app, top
    gc.collect()
    assert snapshot(stage) == before
    d.select(a)
    d.change(test_verification19.prepared(d.p))
    plan = d.plan({a}, False)
    assert set(plan["changed"]) == set(plan["eligible"]) == {daily, backup}
    original = snapshot(root)
    d.publish(plan, [daily], True)
    assert publish.scan(folder)[backup]["status"] == "outdated"
    d.publish(d.plan({a}, False), [backup], True)
    after = snapshot(root)
    assert {k for k in original.keys() | after.keys() if original.get(k) != after.get(k)} == {
        publish.bound_file(folder, k).relative_to(root) for k in (daily, backup)
    }
    assert {k: v["id"] for k, v in publish.managed(folder).items()} == {
        k: v["id"] for k, v in grants.items()
    }
    assert publish.managed(folder)[social] == grants[social]
    d = editor.Draft(folder)
    assert d.pending() == ({b}, False)
    assert (d.project["rule_sets"][b], d.stacks[b]) == unchanged
    assert project["rule_sets"][b] == d.saved["rule_sets"][b]
    d.select(b)
    d.undo()
    assert not d.dirty
    publish.rollback(folder, workspace=d)
    assert publish.state(folder)["active"] == old["active"] and snapshot(root) == after
    print(
        "upgrade19 opened untouched, two A copies updated separately, B active, grant, draft + undo preserved, local rollback left external files intact",
        flush=True,
    )


def main():
    assert not sys.flags.optimize
    core = Path(os.environ["P3_CORE"]).resolve(strict=True)
    if os.name == "nt":
        assert os.environ["GITHUB_ACTIONS"] == "true"
        tmp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
        client = (tmp / "中文 双出口 P3D").resolve(strict=True)
        assert client.is_relative_to(tmp) and core.is_relative_to(tmp)
    else:
        client = CLIENT
        tmp = Path(tempfile.gettempdir()).resolve(strict=True)
    prior = sys.argv[1] if len(sys.argv) == 2 else "r7"
    count, fingerprint = BASELINES[prior]
    archive = (CLIENT / f"trials/Workbench-{prior}.zip").read_bytes()
    assert hashlib.sha256(archive).hexdigest() == fingerprint
    with tempfile.TemporaryDirectory(dir=tmp) as sandbox:
        base = Path(sandbox).resolve()
        older = base / prior
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            assert z.testzip() is None and len(z.namelist()) == len(set(z.namelist())) == count
            z.extractall(older)
        sys.path.insert(0, str(older))
        import test_multi18
        import editor
        import publish
        import test_workbench

        assert all(
            Path(module.__file__).resolve().parent == older for module in (editor, publish, test_multi18)
        )
        fixture = test_multi18.Multi()
        try:
            with patch.object(tempfile, "tempdir", str(base)):
                fixture.setUp()
                draft = fixture.four()
                draft.publish(draft.plan({fixture.a}, True), [fixture.ah, fixture.av], True)
                fixture.activate(fixture.bv)
                fixture.edit(draft, fixture.b, "keep.example.org", "block")
                fixture.edit(draft, fixture.a, "pending.example.org", "HOME")
            if os.name == "nt":
                shutil.copy2(core.parents[2] / "v2rayN.exe", fixture.root / "v2rayN.exe")
            stage = fixture.folder.parent
            assert stage.parent == base
            old = test_workbench.snapshot(stage)
            backup = base / "backup"
            shutil.copytree(stage, backup)
            worker = (
                "from pathlib import Path; import runpy,sys; sys.path.insert(0,sys.argv[1]); "
                "runpy.run_path(sys.argv[2])['upgrade'](Path(sys.argv[3]))"
            )
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-X",
                    "utf8",
                    "-c",
                    worker,
                    str(client),
                    str(Path(__file__).resolve()),
                    str(stage),
                ],
                timeout=140,
                check=True,
            )
            assert test_workbench.snapshot(stage) != old and test_workbench.snapshot(backup) == old
            stage.rename(base / "after")
            backup.rename(stage)
            restored = editor.Draft(fixture.folder)
            assert restored.project == draft.project and restored.saved == draft.saved
            assert all(
                publish.bound_file(fixture.folder, k).read_bytes() == path.read_bytes()
                for k, path in fixture.copies.items()
            )
            assert test_workbench.snapshot(stage) == old
            print(
                f"upgrade19 previous {prior} ZIP reopened full byte-identical backup with three bindings and two drafts",
                flush=True,
            )
        finally:
            assert fixture.doCleanups()


if __name__ == "__main__":
    main()
