"""Issue #9. Only fresh synthetic projects and loopback nodes.

On Windows use the real UI for every Custom import and profile switch, with the
editor closed. Elsewhere replay against a throwaway database and fake listener.
Neither path removes any imported file or calls a public endpoint.
"""

import os
import sqlite3
import sys
import tempfile
import time
import uuid
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import desktop
import independent
import interaction
import official
import revision


def seed(root, folder):
    import editor

    a, b, av, hy, hop, bv = revision.seed(folder, root)
    draft = editor.Draft(folder)
    p = deepcopy(draft.p)
    # The native UI driver accepts exactly these two synthetic VLESS labels.
    p["modes"][av]["name"] = independent.AV
    p["modes"][bv]["name"] = independent.BV
    draft.change(p)
    draft.publish(draft.plan({a, b}), [], True)
    return a, b, av, hy, hop, bv


def exercise(root, pid, files):
    import editor
    import history
    import publish
    import sources
    import verify_windows
    from common import file_json, packed

    folder = root.parent / "移除独立组合"
    evidence = root.parent / "local-evidence"
    before = desktop.snapshot(root)
    initial = independent.protected(root)
    assert not initial["TunModeItem"]["EnableTun"]
    a, b, av, hy, hop, bv = seed(root, folder)
    keep = {av, hy, hop}
    prefs = history.preferences(folder)
    previous, saved, info = publish.current(folder)
    previous_files = independent.old_files(previous)
    assert saved["modes"][av]["selected"] == saved["modes"][bv]["selected"]
    assert len(saved["nodes"]) == 6

    def import_one(mid, i):
        return independent.manual_import(folder, root, mid, pid, None if pid else files[i])

    mapping = {mid: import_one(mid, i) for i, mid in enumerate((av, hy, hop))}
    ui = desktop.Driver(folder, evidence)
    try:
        ui.click("bind")
        ui.confirm("bind")
    finally:
        ui.app.close()
    bindings = publish.managed(folder)
    assert {mid: r["id"] for mid, r in bindings.items()} == mapping
    external = import_one(bv, 3)
    records = {r["IndexId"]: r for r in sources.custom_files(root)}
    assert len(records) == 4 and set(records) == set(mapping.values()) | {external}
    b_file = publish.target(root, records[external])
    b_bytes = b_file.read_bytes()
    a_files = {mid: publish.bound_file(folder, mid) for mid in keep}
    a_bytes = {mid: path.read_bytes() for mid, path in a_files.items()}
    protected = independent.protected(root)
    independent.same_settings(initial, protected, "four synthetic imports", native=bool(pid))
    active = desktop.snapshot(root)
    assert active == before
    print(
        "removal before: 2 sets, 4 Custom records, 3 A bindings, 1 unbound B, 6 base nodes including shared VLESS pair",
        flush=True,
    )

    def guards(written=frozenset()):
        assert desktop.snapshot(root) == active
        independent.same_settings(protected, independent.protected(root), "project-only actions")
        assert records == {r["IndexId"]: r for r in sources.custom_files(root)}
        assert b_file.read_bytes() == b_bytes
        assert history.preferences(folder) == prefs
        assert independent.old_files(previous) == previous_files
        managed = publish.managed(folder)
        for mid in keep:
            assert managed[mid]["id"] == mapping[mid] and publish.bound_file(folder, mid) == a_files[mid]
            if mid not in written:
                assert managed[mid] == bindings[mid]
        assert {mid for mid in keep if a_files[mid].read_bytes() != a_bytes[mid]} == written

    def switch(mid, expected):
        nonlocal active, protected
        local = independent.old_files(folder)
        if pid:
            independent.activate(pid, saved["modes"][mid]["name"])
            runtime = independent.observe(folder, mid)
        else:
            simulate_selection(root, records[expected])
            runtime = verify_windows.running(folder, mid)
        assert runtime["index"] == expected and runtime["file"] == info["files"][mid]
        assert local == independent.old_files(folder)
        active = desktop.snapshot(root)
        assert active[:2] == before[:2] and active[3] == expected
        now = independent.protected(root)
        independent.same_settings(protected, now, "fixture switch", native=bool(pid))
        protected = now
        guards()
        return runtime

    def select_b(ui):
        ui.tab(0)
        ui.row(ui.app.modes, bv)
        assert ui.app.mode_id() == bv

    def cancel_preview(ui, activity, bound):
        select_b(ui)
        local = independent.old_files(folder)
        ui.click("delete")
        assert ui.modal("remove_mode")
        plan = ui.scope().plan
        assert plan["mid"] == bv and plan["sid"] == b and plan["exclusive"]
        assert plan["activity"] == activity and plan["bound"] == bound
        assert independent.BV in ui.scope().contents.get("1.0", "end")
        blocked = bound or activity != "other"
        assert ui.scope().accept.instate(["disabled"]) == blocked
        assert desktop.find(ui.scope(), "drop_exclusive").instate(["disabled"]) == blocked
        if not blocked:
            assert not desktop.find(ui.scope(), "drop_exclusive").instate(["selected"])
            ui.click("drop_exclusive")
        assert local == independent.old_files(folder)
        ui.click("cancel")
        assert local == independent.old_files(folder)
        guards()

    ui = desktop.Driver(folder, evidence)
    try:
        assert ui.app.scanned[bv]["status"] == "found"
        cancel_preview(ui, "other", False)
    finally:
        ui.app.close()
    running_b = switch(bv, external)
    ui = desktop.Driver(folder, evidence)
    try:
        select_b(ui)
        ui.click("check")

        def state(mid):
            return ui.app.modes.item(mid, "values")[6]

        assert state(bv) == "正在使用，配置一致"
        assert all(state(k) == "未选用" for k in keep)
        assert "最后核对" in ui.app.message.get() and "v2rayN 当前选中" in ui.app.message.get()
        ui.row(ui.app.modes, av)
        assert state(bv) == "正在使用，配置一致" and state(av) == "未选用"
        assert verify_windows.running(folder, bv) == running_b
        guards()
        print(
            "activity: selected unbound B matches running file and Xray listener; three bound rows unused, selecting A in workbench did not switch client",
            flush=True,
        )
        cancel_preview(ui, "possible", False)
        ui.click("bind")
        ui.confirm("bind")
        assert publish.managed(folder)[bv]["id"] == external
        cancel_preview(ui, "active", True)
        assert verify_windows.running(folder, bv) == running_b
    finally:
        ui.app.close()
    print(
        "removal safeguards: unbound preview and cancel unchanged, active B blocked before and after binding",
        flush=True,
    )

    running_a = switch(av, mapping[av])
    assert running_a["index"] != running_b["index"]
    if pid:
        assert (running_a["pid"], running_a["stamp"]) != (running_b["pid"], running_b["stamp"])
    ui = desktop.Driver(folder, evidence)
    try:
        cancel_preview(ui, "other", True)
        ui.click("unbind_home")
        ui.confirm()
        assert publish.managed(folder) == bindings
        assert bv in ui.app.p["modes"] and ui.app.scanned[bv]["status"] == "found"
        guards()
        independent.add(ui, a, "kept.example.org")
        independent.add(ui, b, "exclusive.example.org", 0)
        assert ui.app.draft.pending() == ({a, b}, False)
        draft_a = deepcopy(ui.app.draft.project["rule_sets"][a])
        assert draft_a != saved["rule_sets"][a]
        cancel_preview(ui, "other", False)
        print(
            "removal safeguards: switched to retained A, binding still blocks B, released B only, 4 copies unchanged; A and B drafts preserved on cancel",
            flush=True,
        )
        ui.click("delete")
        assert ui.modal("remove_mode")
        assert not desktop.find(ui.scope(), "drop_exclusive").instate(["selected"])
        ui.click("drop_exclusive")
        assert desktop.find(ui.scope(), "drop_exclusive").instate(["selected"])
        ui.confirm("remove_mode")

        def check_removed():
            d = editor.Draft(folder)
            directory, p, manifest = publish.current(folder)
            assert set(p["modes"]) == set(manifest["files"]) == set(publish.managed(folder)) == keep
            assert (
                set(p["rule_sets"]) == {a} and p["nodes"] == saved["nodes"] and p["trust"] == saved["trust"]
            )
            assert set((directory / "import").iterdir()) == {
                directory / "import" / (k + ".json") for k in keep
            }
            assert set(d.project["modes"]) == set(ui.app.modes.get_children()) == keep
            assert d.project["nodes"] == p["nodes"]
            current = packed([d.project, d.stacks, p])
            assert b not in current and bv not in current and "exclusive.example.org" not in current
            assert set(publish.scan(folder)) == keep
            return d

        for reopen in (False, True):
            if reopen:
                ui.reopen()
            d = check_removed()
            assert d.pending() == ({a}, False) and d.project["rule_sets"][a] == draft_a
            assert d.saved["rule_sets"][a] == saved["rule_sets"][a]
            assert d.saved["modes"] == {k: saved["modes"][k] for k in keep}
            assert d.info["files"] == {k: info["files"][k] for k in keep}
            assert publish.state(folder)["previous"] == previous.name
            assert publish.managed(folder) == bindings
            assert verify_windows.running(folder, av) == running_a
            guards()
        print(
            "removal after reopen: 1 set, 3 A bindings and copies byte-identical, A draft intact, B absent from project, exports and undo; old version and external B retained",
            flush=True,
        )

        # Both B revisions (original and renamed) also contain all three A modes.
        # The most recent is still required for rollback. A separate confirmation
        # on this scope must leave every file, including the unpublished draft, intact.
        local = independent.old_files(folder)
        plan = history.preview(folder, 1, mid=bv)
        assert plan["mid"] == bv and plan["previous"] and plan["protected"] >= 1
        assert plan["mixed"] == plan["versions"] == 2
        assert plan["drop_versions"] == plan["drop_backups"] == plan["free"] == 0
        assert local == independent.old_files(folder)
        result = history.cleanup(folder, plan, True)
        assert result["versions"] == result["backups"] == result["freed"] == 0
        remaining = history.preview(folder, 1, mid=bv)
        assert remaining["mixed"] == remaining["versions"] == plan["versions"]
        assert remaining["previous"] and remaining["backups"] == plan["backups"]
        assert local == independent.old_files(folder)
        assert check_removed().project["rule_sets"][a] == draft_a
        guards()
        print(
            f"removal B archive: before {plan['versions']} versions including {plan['mixed']} mixed and "
            f"1 protected previous, {plan['backups']} backups; confirmed {result['versions']} versions and "
            f"{result['backups']} backups removed, {result['freed']} bytes freed; after {remaining['versions']} "
            f"versions, {remaining['backups']} backups, settings and all 4 Custom files unchanged",
            flush=True,
        )

        independent.add(ui, a, "later.example.org", 0)
        ui.click("save")
        assert ui.modal("publish") and ui.scope().included == keep
        assert set(ui.scope().plan["changed"]) == keep
        ui.row(ui.scope().changes, hop)
        ui.confirm("publish")
        assert not check_removed().dirty
        guards({av, hy})
        written = {k: a_files[k].read_bytes() for k in (av, hy)}
        ui.reopen()
        ui.click("primary")
        assert ui.modal("publish") and ui.scope().plan["backlog"] == [hop] and not ui.scope().included
        ui.row(ui.scope().changes, hop)
        version = publish.state(folder)
        ui.confirm("publish")
        assert publish.state(folder) == version
        ui.reopen()
        assert not check_removed().dirty
        guards(keep)
        assert all(a_files[k].read_bytes() == value for k, value in written.items())
        assert verify_windows.observe(saved["location"]) == running_a
        for path in a_files.values():
            domains = {domain for r in file_json(path)["routing"]["rules"] for domain in r.get("domain", [])}
            assert {"full:kept.example.org", "full:later.example.org"} <= domains
            assert "full:exclusive.example.org" not in domains
        print(
            "removal follow-up: A-only publish and explicit catch-up, both A rules preserved, no B revival; 4 Custom identities, external B, native rows, routing, running A, settings unchanged",
            flush=True,
        )
    finally:
        ui.app.close()


def simulate_selection(root, record):
    import sources
    from common import atomic

    assert os.name != "nt" and root.parent == Path(os.environ["RUNNER_TEMP"])
    assert root.name == "v2rayN 测试" and not (root / "v2rayN.exe").stat().st_size
    app = sources.app_settings(root)
    app["IndexId"] = record["IndexId"]
    atomic(root / "guiConfigs/guiNConfig.json", app)
    sources.live_path(root).write_bytes((root / "guiConfigs" / record["Address"]).read_bytes())


def replay(tmp, exercise=exercise):
    assert os.name != "nt"
    os.environ["RUNNER_TEMP"] = str(tmp)
    root = tmp / "v2rayN 测试"
    root.mkdir()
    (root / "v2rayN.exe").touch()
    core = root / "bin/xray/xray.exe"
    core.parent.mkdir(parents=True)
    core.symlink_to(os.environ["P3_CORE"])
    port, files = desktop.prepare_synthetic(root)
    fourth = files[0].with_name(str(uuid.uuid4()) + ".json")
    files.append(fourth)
    with closing(sqlite3.connect(root / "guiConfigs/guiNDB.db")) as db:
        official.insert(
            db,
            "ProfileItem",
            dict(
                IndexId="10",
                ConfigType=2,
                CoreType=2,
                ConfigVersion=4,
                Address=fourth.name,
                Port=0,
                Subid="",
                Remarks=independent.BV,
                DisplayLog=1,
            ),
        )
        db.commit()
    (root / "binConfigs").mkdir()
    inbound = dict(
        protocol="mixed",
        listen="127.0.0.1",
        port=port,
        tag="socks",
        settings=dict(udp=True),
        sniffing=dict(enabled=True, destOverride=["http", "tls"], routeOnly=False),
    )
    official.write(root / "binConfigs/config.json", dict(inbounds=[inbound], log=dict(loglevel="warning")))
    stamp = int((time.time() + 11644473720) * 1e7)
    with patch("verify_windows.listener", return_value=("127.0.0.1", 77, stamp)):
        print("Linux replay only: simulated imports, profile selections and listener", flush=True)
        exercise(root, None, files)


if __name__ == "__main__":
    if os.name == "nt":
        assert os.environ["GITHUB_ACTIONS"] == "true"
        tmp = Path(os.environ["RUNNER_TEMP"]).resolve()
        sys.path.insert(0, str(tmp / "中文 双出口 P3D"))
        root, port, files = interaction.prepare(tmp)
        assert not files
        official.run(root, port, lambda live, pid: exercise(root, pid, files))
    else:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))
        with tempfile.TemporaryDirectory() as temp:
            replay(Path(temp).resolve())
