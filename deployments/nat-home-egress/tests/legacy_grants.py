"""Issues #12 and #13, on disposable files only.

Exercise genuine WPF imports and activity on the Windows runner, then test the
affected copies written by the verified R3 through R6 trials in a separate process. Linux
reuses the simulated four-import fixture. No remote queries or file uploads.
"""

import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from copy import deepcopy
from pathlib import Path

import desktop
import independent
import interaction
import official

TESTS = Path(__file__).resolve().parent
CLIENT = TESTS.parent / "client"
TRIALS = {
    "r3": "e08ef21f4af2eedd1d5e182ec6724ffd0219d557a910c94783f53d2e5b322ca1",
    "r4": "84a603ff2b72379dda5f1f05d869670e1873fc19a3c984e3d1b3630670e4a9c6",
    "r5": "9a31c983cd2109586498ff948acabc362fcd752f1b0eec41f971e4c5eae6c5dc",
    "r5.1": "ceb18bb93fcf3de7b758b4f65c5c2386204698263fbd792cd78457f41c19c092",
    "r6": "854939eda4aa41be4feecf8367e303621a3b299dcd4d7ebf2907b27e76f52818",
}


def old_trial(folder, action, trial):
    """Do not load the current client in this process."""
    assert trial in TRIALS
    assert folder.name == "受影响项目" and folder.parent.name.startswith(trial + "-sandbox-")
    assert folder.resolve(strict=True) == folder
    assert folder.is_relative_to(Path(os.environ["RUNNER_TEMP"]).resolve())
    if os.name == "nt":
        assert os.environ.get("GITHUB_ACTIONS") == "true"
    archive = CLIENT / "trials" / f"Workbench-{trial}.zip"
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == TRIALS[trial]
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        with zipfile.ZipFile(archive) as z:
            z.extractall(tmp)
        sys.path.insert(0, tmp)
        import editor
        import publish

        assert Path(editor.__file__).parent == Path(tmp)
        d = editor.Draft(folder)
        assert Path(d.saved["location"]["data"]) == folder.parent.parent / "v2rayN 测试"
        assert len(publish.managed(folder)) == 4
        if action == "--rollback-fixture":
            assert len(d.project["modes"]) == 4
            publish.rollback(folder, workspace=d)
            d.reload()
            assert len(d.project["modes"]) == 3
            p = deepcopy(d.p)
            editor.edit_rule(
                p, dict(enabled=True, ruleType=1, domain=["full:prior.example.org"], outboundTag="HOME")
            )
            d.change(p)
            plan = d.plan()
            assert len(plan["changed"]) == 3
            d.publish(plan, [], True)
        assert len(d.project["modes"]) == 3 and not d.dirty
        assert len(publish.managed(folder).keys() - d.project["modes"].keys()) == 1
        assert len(publish.revision(folder, publish.state(folder)["previous"])[1]["modes"]) == 3


def trial_worker(project, action, trial):
    proc = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", __file__, action, str(project), trial],
        timeout=90,
        capture_output=True,
    )
    assert proc.returncode == 0, f"isolated {trial} worker failed during " + action


def detach(ui, bv, records):
    import history
    import publish

    folder = ui.folder
    managed = publish.managed(folder)
    assert records == managed and bv not in ui.app.p["modes"]
    before = history.preview(folder, 1, mid=bv)
    assert before["linked"] == 1 and before["protected"] == 1 and not before["previous"]
    local = independent.old_files(folder)
    ui.tab(3)
    assert ui.app.old_bindings_btn.winfo_viewable()
    assert "1 份旧绑定" in str(ui.app.old_bindings_btn.cget("text"))
    ui.click("old_bindings")
    assert ui.modal("old_bindings")
    dialog = ui.scope()
    assert dialog.tree.get_children() == (bv,)
    ui.row(dialog.tree, bv)
    note = dialog.contents.get("1.0", "end")
    identity = records[bv]
    for term in (independent.BV, bv, identity["version"], identity["id"], identity["file"][-13:], "一致"):
        assert term in note
    assert identity["data"] not in note
    ui.confirm("old_bindings")
    ui.click("cancel")
    assert independent.old_files(folder) == local
    if not ui.modal("old_bindings"):
        ui.click("old_bindings")
    ui.row(ui.scope().tree, bv)
    ui.confirm("old_bindings")
    ui.confirm()
    if ui.modal("old_bindings"):
        ui.scope().destroy()
        ui.wait()
    ui.reopen()
    ui.tab(3)
    assert not ui.app.old_bindings_btn.winfo_viewable()
    assert publish.managed(folder) == {k: v for k, v in managed.items() if k != bv}
    after = history.preview(folder, 1, mid=bv)
    assert after["linked"] == after["protected"] == 0
    assert after["mixed"] == after["versions"] == 1 and after["drop_versions"] == 0
    assert before["versions"] == after["versions"]
    remaining = independent.old_files(folder)
    assert {key for key in set(local) | set(remaining) if local.get(key) != remaining.get(key)} == {
        Path("managed.json")
    }


def upgrade(folder, bv, records, guards, trial):
    with tempfile.TemporaryDirectory(prefix=trial + "-sandbox-", dir=folder.parent) as tmp:
        stage = Path(tmp).resolve()
        affected = stage / "受影响项目"
        backup = stage / "更新前备份"
        shutil.copytree(folder, affected)
        trial_worker(affected, "--rollback-fixture", trial)
        guards()
        prior = independent.old_files(affected)
        shutil.copytree(affected, backup)
        assert prior == independent.old_files(backup)
        ui = desktop.Driver(affected, stage / "local-evidence")
        try:
            assert prior == independent.old_files(affected)
            detach(ui, bv, records)
        finally:
            ui.app.close()
        guards()
        affected.rename(stage / "保留修复结果")
        backup.rename(affected)
        trial_worker(affected, "--verify-fixture", trial)
        assert independent.old_files(affected) == prior
        guards()
    print(
        f"grants upgrade: {trial} rolled back and republished A, current client opened affected project "
        f"and detached only B, complete backup reopened in {trial} unchanged",
        flush=True,
    )


def seed(folder, root):
    import editor
    import nodes
    import policy
    import sources

    project = policy.project()
    rule = dict(enabled=True, ruleType=1, domain=["full:example.org"], outboundTag="LC")
    project.update(location=sources.location(root, root), rules=[rule])
    settings = sources.app_settings(root)
    for key, row in sources.profiles(root, list("123456")).items():
        node = nodes.candidate(
            nodes.from_profile(row, settings), "LC" if int(key) % 2 else "HOME", row["Remarks"], key
        )
        nodes.put(project, node, confirmed=True)
    hy, av, hop = policy.presets(project)
    project["modes"][av]["name"] = independent.AV
    d = editor.Draft(folder)
    d.change(project)
    d.rename_set("日常")
    d.publish(d.plan(), [], True)
    return d.sid, av, hy, hop


def exercise(root, pid, files):
    import editor
    import policy
    import publish
    import sources
    import verify_windows

    folder = root.parent / "旧授权复验"
    evidence = root.parent / "local-evidence"
    initial = desktop.snapshot(root)
    settings = independent.protected(root)
    assert not settings["TunModeItem"]["EnableTun"]
    a, av, hy, hop = seed(folder, root)
    first = {av, hy, hop}
    original = publish.state(folder)["active"]

    def bind(mids, start):
        imported = {
            mid: independent.manual_import(folder, root, mid, pid, None if pid else files[i])
            for i, mid in enumerate(mids, start)
        }
        ui = desktop.Driver(folder, evidence)
        try:
            ui.click("bind")
            ui.confirm("bind")
            assert all(publish.managed(folder)[mid]["id"] == key for mid, key in imported.items())
        finally:
            ui.app.close()

    bind((av, hy, hop), 0)
    old = publish.managed(folder)
    copies = {mid: publish.bound_file(folder, mid).read_bytes() for mid in first}
    d = editor.Draft(folder)
    d.add_set("社交", copy=True)
    p = deepcopy(d.p)
    p["default"] = "HOME"
    bv = policy.put_mode(p, independent.BV, p["modes"][av]["selected"])
    d.change(p)
    d.publish(d.plan(), [], True)
    assert publish.state(folder)["previous"] == original
    bind((bv,), 3)
    records = publish.managed(folder)
    assert {k: records[k] for k in first} == old and set(records) == first | {bv}
    copies[bv] = publish.bound_file(folder, bv).read_bytes()
    rows = {r["IndexId"]: r for r in sources.custom_files(root)}
    assert set(rows) == {r["id"] for r in records.values()} and len(rows) == 4
    paths = {k: publish.target(root, rows[r["id"]]) for k, r in records.items()}
    assert desktop.snapshot(root) == initial
    if pid:
        independent.activate(pid, independent.AV)
        live = independent.observe(folder, av)
    else:
        fixtures.simulate_selection(root, rows[records[av]["id"]])
        live = verify_windows.running(folder, av)
    assert live["index"] == records[av]["id"]
    active = desktop.snapshot(root)
    assert active[:2] == initial[:2] and active[3] == live["index"]
    protected = independent.protected(root)
    independent.same_settings(settings, protected, "isolated manual import and selection", native=bool(pid))

    def guards():
        assert active == desktop.snapshot(root)
        assert rows == {r["IndexId"]: r for r in sources.custom_files(root)}
        assert {mid: path.read_bytes() for mid, path in paths.items()} == copies
        independent.same_settings(protected, independent.protected(root), "old grant management")
        assert {k: publish.managed(folder)[k] for k in first} == old

    guards()
    print(
        "grants setup: A VLESS/HY2/hopping then B VLESS imported and bound, A selected, listener and active configuration matched",
        flush=True,
    )
    for trial in TRIALS:
        upgrade(folder, bv, records, guards, trial)
    ui = desktop.Driver(folder, evidence)
    try:
        for returning in (False, True, False):
            ui.tab(3)
            ui.click("rollback")
            preview = ui.scope().contents.get("1.0", "end")
            assert independent.BV in preview
            assert ("重新出现" if returning else "从当前项目消失") in preview and "仍保留" in preview
            ui.confirm()
            expected = first | {bv} if returning else first
            assert set(ui.app.p["modes"]) == expected
            assert publish.managed(folder) == records
            ui.tab(3)
            assert bool(ui.app.old_bindings_btn.winfo_viewable()) != returning
            if returning:
                assert publish.scan(folder)[bv]["status"] == "bound"
                ui.tab(0)
                ui.row(ui.app.modes, bv)
                assert not ui.app.quick_release.instate(["disabled"])
            guards()
        print(
            "grants rollback: forward restored B and its binding; second rollback retained all 4 grants and external copies",
            flush=True,
        )
        independent.add(ui, a, "later.example.org")
        ui.click("save")
        assert ui.scope().included == first
        for mid in (av, hy, hop):
            ui.row(ui.scope().changes, mid)
        assert not ui.scope().included
        ui.confirm("publish")
        ui.reopen()
        assert publish.state(folder)["previous"] == original and not ui.app.draft.dirty
        assert set(publish.scan(folder)) == first
        assert all(item["status"] == "outdated" for item in publish.scan(folder).values())
        guards()
        detach(ui, bv, records)
        guards()
        assert verify_windows.observe(d.saved["location"]) == live
        print(
            "grants release: A-only publication with no writes; orphan B visible on reopen; cancel inert; detach removed only B grant, protection 1 to 0, mixed version kept; 6 native rows, 4 Custom copies, runtime, listener and settings unchanged",
            flush=True,
        )
    finally:
        ui.app.close()


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] in ("--rollback-fixture", "--verify-fixture"):
        old_trial(Path(sys.argv[2]), sys.argv[1], sys.argv[3])
    elif os.name == "nt":
        assert os.environ["GITHUB_ACTIONS"] == "true"
        tmp = Path(os.environ["RUNNER_TEMP"]).resolve()
        sys.path.insert(0, str(tmp / "中文 双出口 P3D"))
        root, port, files = interaction.prepare(tmp)
        assert not files
        official.run(root, port, lambda live, pid: exercise(root, pid, files))
    else:
        sys.path.insert(0, str(CLIENT))
        # Keep the fixture driver separate from client/removal.py.
        spec = importlib.util.spec_from_file_location("removal_fixtures", TESTS / "removal.py")
        fixtures = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fixtures)
        with tempfile.TemporaryDirectory() as tmp:
            fixtures.replay(Path(tmp).resolve(), exercise)
