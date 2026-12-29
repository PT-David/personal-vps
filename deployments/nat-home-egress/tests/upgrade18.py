"""Issue 18. Replay an isolated 6.1 project, then restore its complete pre-upgrade backup.

The original verified ZIP builds the three bindings with its own synthetic
test fixture. A separate process opens the candidate GUI and publishes A only.
No system settings, real client or external network requests are needed.
"""

import gc
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

CLIENT = Path(__file__).resolve().parents[1] / "client"
DIGEST = "4e94bbfd45033f6f95017eb6f7efe9b36eb7bad974deaf223a64938054687686"


def check_project(folder):
    import compose
    import editor
    import publish
    import sources
    from common import file_json

    d = editor.Draft(folder)
    pointer = publish.state(folder)
    current, saved, files = publish.current(folder)
    assert d.base == pointer["active"] == current.name and pointer["previous"]
    assert publish.revision(folder, pointer["previous"])[1]["schema"] == 3
    doc = file_json(d.path)
    assert d.saved == saved and d.project == doc["project"] and d.stacks == doc["undo"]
    assert d.sid == doc["focus"] and d.dirty and not d.warning
    assert "exits" not in saved and "exits" not in d.project
    ids = {row["name"]: mid for mid, row in saved["modes"].items()}
    assert set(ids) == {"智能｜日常｜VLESS", "智能｜日常｜HY2 跳跃", "智能｜社交｜VLESS"}
    assert len(saved["rule_sets"]) == 2 and d.pending() == (set(saved["rule_sets"]), False)
    assert set(d.stacks) == set(saved["rule_sets"])
    assert len(files["files"]) == len(publish.managed(folder)) == 3
    generated = compose.generate(saved)
    assert set(generated) == set(saved["modes"])
    for mid in generated:
        source = current / "import" / (mid + ".json")
        assert file_json(source) == generated[mid]
        assert publish.bound_file(folder, mid).read_bytes() == source.read_bytes()
    social = ids["智能｜社交｜VLESS"]
    root = Path(saved["location"]["data"])
    assert sources.app_settings(root)["IndexId"] == publish.managed(folder)[social]["id"]
    assert file_json(sources.live_path(root)) == generated[social]
    return d, ids


def upgrade(stage):
    """The caller passes only the new fixture's location, never a normal client path."""
    import editor
    import egress
    import gui
    import nodes
    import policy
    import publish
    import sources
    import test_modes
    from test_workbench import snapshot

    folder = stage / "tool"
    before = snapshot(stage)
    d, mids = check_project(folder)
    root = Path(d.saved["location"]["data"])
    assert root == stage / "合成 样例"
    active = publish.state(folder)
    grants = publish.managed(folder)
    main = gui.tk.Tk()
    app = gui.App(main, folder, auto=False)
    try:
        main.update()
        assert not app.error and app.stage == 5
        assert app.draft.saved == d.saved and app.draft.project == d.project
        assert set(app.modes.get_children()) == set(mids.values())
    finally:
        app.close()
    del main, app
    gc.collect()
    assert snapshot(stage) == before
    rows = [
        dict(enabled=True, domain=[f"full:site{i}.example.org"], outboundTag=tag)
        for i, tag in enumerate(("proxy", "HOME", "direct", "block"))
    ]
    assert [r["outboundTag"] for r in policy.import_rules(rows, {}, logical=True)] == [
        "LC",
        "HOME",
        "direct",
        "block",
    ]
    print(
        "upgrade18 candidate first open: three profile IDs, names, grants, drafts, undo and history unchanged",
        flush=True,
    )

    # Use the already saved draft of A, leave B's active profile and pending draft untouched.
    av, ah, bv = [mids[name] for name in ("智能｜日常｜VLESS", "智能｜日常｜HY2 跳跃", "智能｜社交｜VLESS")]
    a = d.saved["modes"][av]["rule_set"]
    b = d.saved["modes"][bv]["rule_set"]
    old_social = deepcopy(d.project["rule_sets"][b])
    old_undo = deepcopy(d.stacks[b])
    old_client = snapshot(root)
    d.select(a)
    p = deepcopy(d.p)
    jp = egress.add(p, "日本")
    node = nodes.from_profile(dict(test_modes.profile(1), Port=32450), sources.app_settings(root))
    nid = nodes.put(p, nodes.candidate(node, jp, "日本 VLESS"), confirmed=True)
    for mid in (av, ah):
        mode = p["modes"][mid]
        policy.put_mode(p, mode["name"], {**mode["selected"], jp: nid}, mid)
    editor.edit_rule(p, dict(enabled=True, domain=["full:c.example.org"], outboundTag=jp))
    d.change(p)
    plan = d.plan({a}, True)
    assert set(plan["changed"]) == set(plan["eligible"]) == {av, ah}
    assert snapshot(root) == old_client
    d.publish(plan, [av, ah], True)
    d = editor.Draft(folder)
    assert d.pending() == ({b}, False)
    assert d.project["rule_sets"][b] == old_social and d.stacks[b] == old_undo
    assert d.saved["modes"][bv] == d.project["modes"][bv] and jp not in d.saved["modes"][bv]["selected"]
    bindings = publish.managed(folder)
    assert bindings[bv] == grants[bv]
    assert {k: v["id"] for k, v in bindings.items()} == {k: v["id"] for k, v in grants.items()}
    new_client = snapshot(root)
    assert {p for p in old_client.keys() | new_client.keys() if old_client.get(p) != new_client.get(p)} == {
        publish.bound_file(folder, mid).relative_to(root) for mid in (av, ah)
    }
    assert publish.state(folder)["previous"] == active["active"]
    d.select(b)
    d.undo()
    assert not d.dirty
    publish.rollback(folder, workspace=d)
    assert publish.state(folder)["active"] == active["active"]
    assert snapshot(root) == new_client  # Internal rollback alone cannot undo external files.
    print(
        "upgrade18 only both A copies changed; B draft, active ID, listener config and copy preserved; local rollback passed",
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
    archive = (CLIENT / "trials/Workbench-r6.1.zip").read_bytes()
    assert hashlib.sha256(archive).hexdigest() == DIGEST
    with tempfile.TemporaryDirectory(dir=tmp) as private:
        sandbox = Path(private).resolve()
        previous = sandbox / "previous"
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            assert z.testzip() is None and len(z.namelist()) == len(set(z.namelist())) == 76
            z.extractall(previous)
        sys.path.insert(0, str(previous))
        import test_workbench as old
        import editor
        import publish

        assert all(Path(m.__file__).resolve().parent == previous for m in (old, editor, publish))
        seed = old.Workbench()
        try:
            with patch.object(tempfile, "tempdir", str(sandbox)):
                seed.setUp()
                draft = seed.pair()
                seed.activate(seed.bv)
                seed.edit(draft, seed.b, "pending.example.org", "block")
                seed.edit(draft, seed.a, "pending-a.example.org", "HOME")
            if os.name == "nt":
                # Read the real PE version when the candidate checks this fixture.
                shutil.copy2(core.parents[2] / "v2rayN.exe", seed.root / "v2rayN.exe")
            stage = seed.folder.parent
            assert stage.parent == sandbox
            check_project(seed.folder)
            original = old.snapshot(stage)
            backup = sandbox / "backup"
            shutil.copytree(stage, backup)
            assert old.snapshot(backup) == original
            worker = (
                "from pathlib import Path; import runpy,sys; "
                "sys.path.insert(0, sys.argv[1]); "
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
                timeout=120,
                check=True,
            )
            assert old.snapshot(stage) != original and old.snapshot(backup) == original
            # Preserve the candidate's files separately, then restore at the original absolute paths.
            stage.rename(sandbox / "candidate")
            backup.rename(stage)
            check_project(seed.folder)
            assert old.snapshot(stage) == original
            print(
                "upgrade18 verified 6.1 ZIP reopened restored backup, original project + three copies byte-identical"
            )
        finally:
            assert seed.doCleanups()


if __name__ == "__main__":
    main()
