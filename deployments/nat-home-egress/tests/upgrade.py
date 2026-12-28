"""Run the previous trial and this trial in separate interpreters on a disposable client."""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

CLIENT = Path(__file__).resolve().parents[1] / "client"
PREVIOUS = "0de771e9c4dfdbe84977ab992ef1d4b8b09f81dd8ca3cef1ba364754e236fb4a"


def current(folder, mid, sid):
    import editor
    import history
    import publish
    import removal

    d = editor.Draft(folder)
    assert len(d.saved["modes"]) == 3 and mid in d.project["modes"]
    assert d.dirty and history.preferences(folder)["enabled"]
    plan = removal.preview(d, mid)
    assert plan["can_remove"] and plan["exclusive"] and plan["sid"] == sid
    removal.apply(d, plan, True, True)
    d = editor.Draft(folder)
    assert len(d.saved["modes"]) == 2 and mid not in d.project["modes"]
    assert sid not in d.project["rule_sets"] and d.dirty
    assert history.preferences(folder)["enabled"] and len(publish.managed(folder)) == 2


def previous(program):
    import editor
    import history
    import publish
    from test_workbench import Workbench, snapshot

    fixture = Workbench()
    try:
        fixture.setUp()
        d = fixture.pair()
        fixture.activate(fixture.av)
        folder = fixture.folder
        publish.unbind(folder, [fixture.bv], True)
        history.configure(folder, history.preview(folder, 3), True, True)
        fixture.edit(d, fixture.a, "kept.example.org", "LC")
        fixture.edit(d, fixture.b, "exclusive.example.org", "HOME")
        preferences = history.preferences(folder)
        before = snapshot(folder)
        copies = snapshot(fixture.root)
        backup = folder.parent / "升级前备份"
        shutil.copytree(folder, backup)
        assert snapshot(backup) == before
        invoke(program, folder, fixture.bv, fixture.b)
        converted = editor.Draft(folder)
        assert len(converted.saved["modes"]) == 2
        assert converted.project["rule_sets"][fixture.a] == d.project["rule_sets"][fixture.a]
        assert history.preferences(folder) == preferences
        assert snapshot(fixture.root) == copies
        # Reversible switch into an empty destination. Never merge two states.
        folder.rename(folder.parent / "升级后留存")
        backup.rename(folder)
        restored = editor.Draft(folder)
        assert snapshot(folder) == before and snapshot(fixture.root) == copies
        assert restored.saved == d.saved and restored.project == d.project
        assert restored.stacks == editor.Draft(folder).stacks and restored.dirty
        assert len(publish.managed(folder)) == 2 and fixture.bv in restored.project["modes"]
        print(
            "upgrade: verified R2 to R3 scoped deletion, retained draft and retention policy, R2 reopened complete pre-upgrade backup, isolated copies unchanged",
            flush=True,
        )
    finally:
        fixture.doCleanups()


def invoke(program, *args):
    proc = subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", __file__, str(program), *map(str, args)], timeout=90
    )
    assert proc.returncode == 0


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.path.insert(0, sys.argv[1])
        if len(sys.argv) == 3:
            previous(Path(sys.argv[2]))
        else:
            current(Path(sys.argv[2]), *sys.argv[3:])
    else:
        if os.name == "nt":
            assert os.environ["GITHUB_ACTIONS"] == "true"
            current_program = Path(os.environ["RUNNER_TEMP"]) / "中文 双出口 P3D"
        else:
            current_program = CLIENT
        archive = CLIENT / "trials" / "Workbench-r2.zip"
        assert hashlib.sha256(archive.read_bytes()).hexdigest() == PREVIOUS
        with tempfile.TemporaryDirectory() as tmp:
            with zipfile.ZipFile(archive) as z:
                z.extractall(tmp)
            invoke(tmp, current_program)
