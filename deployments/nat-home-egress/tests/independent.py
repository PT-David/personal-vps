"""Issue #6 stage 1. Disposable Windows WPF controls; local replay exercises the editor only.

No HTTP, DNS lookup or test of actual egress. The workbench and the driver controlling
the isolated official application have separate lifetimes. No screenshot upload.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import desktop
import interaction
import official

BASE = Path(__file__).resolve().parents[1]
LEGACY = "38733795aaec5f3105a9846922fc56d1" + "0ac4ae742a004e181a2867c9a0a36ed5"
AV, AH, BV = "智能｜日常｜VLESS", "智能｜日常｜HY2 跳跃", "智能 VLESS 社交"


def legacy(root, folder, action):
    """Build an actual schema 3 fixture in a different interpreter using the reviewed ZIP."""
    archive = BASE / "P3D4-Windows.zip"
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == LEGACY
    with tempfile.TemporaryDirectory(dir=root.parent) as scratch:
        with zipfile.ZipFile(archive) as z:
            z.extractall(scratch)
        sys.path.insert(0, scratch)
        import nodes
        import policy
        import publish
        import sources

        assert Path(publish.__file__).parent == Path(scratch)
        if action != "seed":
            import editor

            if action == "restore":
                folder = folder / "original-v3"
            prior = editor.Draft(folder)
            assert not prior.dirty and len(prior.p["modes"]) == 2 and prior.p["schema"] == 3
            if action == "bind":
                matches = {mid: publish.copies(folder, mid) for mid in prior.p["modes"]}
                assert all(len(rows) == 1 for rows in matches.values())
                publish.enroll_many(folder, {mid: rows[0]["IndexId"] for mid, rows in matches.items()}, True)
            assert all(item["status"] == "bound" for item in publish.scan(folder).values())
            return
        p = policy.project()
        p.update(
            location=sources.location(root, root),
            rules=[dict(enabled=True, ruleType=1, domain=["full:example.org"], outboundTag="HOME")],
        )
        app = sources.app_settings(root)
        ids = {}
        for key, row in sources.profiles(root, list("1256")).items():
            obj = nodes.candidate(
                nodes.from_profile(row, app), "LC" if int(key) % 2 else "HOME", row["Remarks"], key
            )
            ids[key] = nodes.put(p, obj, confirmed=True)
        policy.put_mode(p, AV, dict(LC=ids["1"], HOME=ids["2"]))
        policy.put_mode(p, AH, dict(LC=ids["5"], HOME=ids["6"]))
        assert publish.save(p, folder)["published"]


def activate(pid, label):
    """Fixture user action. Never edit an active setting or the runtime file."""
    assert os.name == "nt" and os.environ["GITHUB_ACTIONS"] == "true" and label in (AV, BV, "智能｜固定 HY2", "智能｜跳跃 HY2")
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run(
        [
            str(shell),
            "-NoProfile",
            "-STA",
            "-NonInteractive",
            "-File",
            str(Path(__file__).with_name("clipboard.ps1")),
            "-AppId",
            str(pid),
            "-Activate",
            label,
        ],
        capture_output=True,
        timeout=35,
    )
    if result.returncode:
        import re

        print(
            "stage1 context location",
            re.findall(r"clipboard\.ps1:(\d+)", result.stderr.decode(errors="ignore")),
            flush=True,
        )
        raise AssertionError("isolated activation command failed")


def observe(folder, mid):
    import verify_windows

    deadline = time.monotonic() + 32
    while True:
        try:
            return verify_windows.running(folder, mid)
        except (ValueError, OSError) as e:
            if time.monotonic() >= deadline:
                raise AssertionError(
                    "activity, runtime or listener did not converge: " + getattr(e, "code", "unknown")
                ) from None
            time.sleep(0.35)


def manual_import(folder, root, mid, pid, simulated=None):
    import publish

    directory, p, _ = publish.current(folder)
    src = directory / "import" / (mid + ".json")
    if pid:
        interaction.import_file(pid, src, p["modes"][mid]["name"])
    else:
        assert os.name != "nt" and simulated.parent == root / "guiConfigs" and not simulated.exists()
        shutil.copyfile(src, simulated)
    end = time.monotonic() + 15
    while time.monotonic() < end:
        matches = publish.copies(folder, mid)
        if len(matches) == 1 and (not pid or matches[0]["Remarks"] == p["modes"][mid]["name"]):
            item = matches[0]
            assert not item.get("PreSocksPort")
            assert publish.target(root, item).read_bytes() == src.read_bytes()
            return item["IndexId"]
        time.sleep(0.15)
    raise AssertionError("copy not committed")


def old_files(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def mode(folder, name):
    import publish

    return next(k for k, m in publish.current(folder)[1]["modes"].items() if m["name"] == name)


def edit_sets(folder, evidence):
    """Drive the actual rule-set controls and the explicit two-node chooser."""
    old = old_files(folder)
    ui = desktop.Driver(folder, evidence)
    try:
        assert old == old_files(folder)
        a = ui.app.draft.sid
        ui.tab(2)
        ui.click("rename_set")
        ui.fill("name", "日常")
        ui.confirm("set_edit")
        saved = old_files(folder / "original-v3")
        assert all(saved[k] == v for k, v in old.items())
        ui.click("save")
        assert not ui.scope().included
        ui.confirm("publish")
        ui.tab(2)
        ui.click("copy_set")
        ui.fill("name", "社交")
        ui.confirm("set_edit")
        b = ui.app.draft.sid
        assert a != b and not ui.app.book.options
        ui.row(ui.app.book.tree, ui.app.p["rule_ids"][0])
        ui.choose("dest", 0)
        ui.confirm()
        ui.click("default")
        ui.choose("exit", 1)
        ui.confirm("defaults")
        ui.tab(0)
        ui.click("new")
        for tag in ("lc", "home"):
            options = desktop.find(ui.scope(), tag)["values"]
            ui.choose(tag, next(i for i, name in enumerate(options) if "VLESS" in name))
        ui.confirm("mode_edit")
        assert len(ui.app.p["modes"]) == 3 and ui.app.draft.sid == b
        ui.click("primary")
        assert ui.modal("publish") and not ui.scope().included
        ui.confirm("publish")
        assert not ui.app.draft.dirty
        assert mode(folder, BV) in ui.app.p["modes"]
        ui.tab(2)
        ui.click("refs")
        # References now show one row per exit. Only the social combination
        # may appear, and both lines must belong to its selected VLESS pair.
        table = desktop.find(ui.scope(), "used_by")
        social = mode(folder, BV)
        assert set(table.get_children()) == {social + "LC", social + "HOME"}
        for tag, name in (("LC", "莱卡云出口"), ("HOME", "家宽出口")):
            selected = ui.app.p["modes"][social]["selected"][tag]
            alias = ui.app.p["nodes"][selected]["alias"]
            assert table.item(social + tag, "values") == (BV, name, alias + "（VLESS）")
        ui.confirm("references")
        return a, b
    finally:
        ui.app.close()


def offline(folder, av, bv, ah):
    import books
    import editor
    import publish
    from common import file_json, packed

    directory, p, manifest = publish.current(folder)
    assert set(manifest["files"]) == {av, bv, ah} and len(p["nodes"]) == 4 and len(p["rule_sets"]) == 2
    assert p["modes"][av]["selected"] == p["modes"][bv]["selected"]
    for mid in (av, bv, ah):
        expected = ("LC", "HOME", "HOME") if mid == bv else ("HOME", "LC", "LC")
        view = books.for_mode(p, mid)
        for domain, want in zip(("example.org", "example.net", "www.example.org"), expected):
            assert editor.preview_domain(view, domain, 80, "tcp")[1] == want
        output = file_json(directory / "import" / (mid + ".json"))
        assert (output["outbounds"][0]["tag"], output["routing"]["domainStrategy"]) == (expected[1], "AsIs")
        assert output["routing"]["rules"][0] == dict(
            type="field", domain=["full:example.org"], outboundTag=expected[0]
        )
        assert ("udphop" in packed(output)) == (mid == ah)
    print(
        "stage1 offline: exact HOME LC HOME; both misses LC HOME LC; av+bv same node IDs, only ah hops",
        flush=True,
    )


def add(ui, sid, domain, choice=1):
    ui.tab(2)
    ui.choose("sets", list(ui.app.book.set_ids.values()).index(sid))
    ui.click("add")
    entry = desktop.find(ui.scope(), "domains")
    entry.insert("1.0", "full:" + domain)
    ui.choose("exit", choice)
    ui.click("advanced")
    ui.choose("scope", 1)
    ui.confirm("rule_edit")


def independent(root, folder, pid, evidence, a, b, av, bv, ah):
    import publish
    from common import file_json

    def b_snapshot():
        directory, project, info = publish.current(folder)
        return (
            project["rule_sets"][b],
            info["files"][bv],
            project["modes"][bv],
            (directory / "import" / (bv + ".json")).read_bytes(),
            publish.managed(folder)[bv],
            publish.bound_file(folder, bv).read_bytes(),
            desktop.snapshot(root),
        )

    stable = b_snapshot()
    if pid:
        observed = observe(folder, bv)
    ui = desktop.Driver(folder, evidence)

    def unchanged():
        assert b_snapshot() == stable
        if pid:
            assert observed == observe(folder, bv)
            assert ui.app.loaded.get(bv) == "已匹配"

    try:
        if pid:
            ui.click("check")
            unchanged()
        before = publish.bound_file(folder, ah).read_bytes()
        add(ui, a, "news.example.org")
        ui.click("save")
        assert ui.modal("publish") and ui.scope().included == {av, ah}
        assert set(ui.scope().plan["changed"]) == {av, ah}
        ui.row(ui.scope().changes, ah)
        assert ui.scope().included == {av}
        ui.confirm("publish")
        unchanged()
        assert (
            ui.app.scanned[ah]["status"] == "outdated"
            and publish.bound_file(folder, ah).read_bytes() == before
        )
        assert file_json(publish.bound_file(folder, av))["routing"]["rules"][1]["domain"] == [
            "full:news.example.org"
        ]
        ui.reopen()
        if pid:
            ui.click("check")
        ui.click("primary")
        assert ui.scope().plan["backlog"] == [ah] and not ui.scope().plan["changed"]
        assert not ui.scope().included
        ui.row(ui.scope().changes, ah)
        version = publish.state(folder)
        ui.confirm("publish")
        assert version == publish.state(folder) and ui.app.scanned[ah]["status"] == "bound"
        unchanged()
        print(
            "stage1 independent: only av+ah changed; av written, ah visibly pending, reopen and catch up ah without new version; bv bytes and binding fixed",
            flush=True,
        )
        add(ui, b, "pending.example.org", 3)
        add(ui, a, "more.example.org")
        ui.click("save")
        ui.confirm("scope")
        assert ui.scope().included == {av, ah}
        ui.confirm("publish")
        assert ui.app.draft.pending() == ({b}, False)
        unchanged()
        ui.reopen()
        ui.tab(2)
        ui.choose("sets", list(ui.app.book.set_ids.values()).index(b))
        assert ui.app.p["rules"][-1]["domain"] == ["full:pending.example.org"]
        ui.click("undo")
        assert not ui.app.draft.dirty
        if pid:
            assert observe(folder, bv) == observed
            print(
                "stage1 WPF bv active: original listener process and start time, selected record, runtime, file, binding and revision unchanged with or without draft B",
                flush=True,
            )
        earlier = [publish.bound_file(folder, k).read_bytes() for k in (av, ah)]
        add(ui, b, "reverse.example.org", 0)
        ui.click("save")
        assert ui.scope().included == {bv}
        ui.confirm("publish")
        assert earlier == [publish.bound_file(folder, k).read_bytes() for k in (av, ah)]
        assert stable[5] != publish.bound_file(folder, bv).read_bytes()
        assert stable[-1] == desktop.snapshot(root)
        if pid:
            import verify_windows

            assert verify_windows.inspect_mode(folder, bv)["code"] == "reload"
        print(
            "stage1 reverse: bv only; other copies unchanged, running file untouched, manual reload needed",
            flush=True,
        )
    finally:
        ui.app.close()


def protected(root):
    import sources

    app = sources.app_settings(root)
    return {k: app[k] for k in ("SystemProxyItem", "TunModeItem", "SimpleDNSItem")}


def same_settings(before, after, step, native=False):
    # The isolated WPF client may serialize additional defaults on its first save.
    # No existing setting may change. The workbench also must not add any fields.
    for group, values in before.items():
        current = after[group]
        extra = current.keys() - values.keys()
        changed = {key for key, value in values.items() if key not in current or current[key] != value}
        if extra or changed:
            print(
                "stage1 settings",
                step,
                group,
                "defaults added",
                len(extra),
                "changed",
                len(changed),
                flush=True,
            )
        assert not changed and (native or not extra)


def run(root, files, pid):
    import publish
    import sources
    from common import digest, file_json

    folder = root.parent / "独立规则集"
    evidence = root.parent / "local-evidence"
    evidence.mkdir()
    before = desktop.snapshot(root)
    settings = protected(root)
    assert not settings["TunModeItem"]["EnableTun"]
    args = [
        sys.executable,
        "-B",
        "-X",
        "utf8",
        str(Path(__file__).resolve()),
        "seed",
        str(root),
        str(folder),
    ]
    subprocess.run(args, check=True, timeout=40)
    av, ah = mode(folder, AV), mode(folder, AH)
    mapping = {
        mid: manual_import(folder, root, mid, pid, None if pid else files[i])
        for i, mid in enumerate((av, ah))
    }
    imported = protected(root)
    same_settings(settings, imported, "first native import", native=bool(pid))
    args[-3] = "bind"
    subprocess.run(args, check=True, timeout=40)
    original = publish.managed(folder)
    assert {mid: item["id"] for mid, item in original.items()} == mapping
    copies = [publish.bound_file(folder, k).read_bytes() for k in (av, ah)]
    a, b = edit_sets(folder, evidence)
    args[-3] = "restore"
    saved = old_files(folder)
    subprocess.run(args, check=True, timeout=40)
    assert old_files(folder) == saved
    print("stage1 original-v3 read by previous ZIP with both bindings intact", flush=True)
    assert publish.managed(folder) == original
    assert copies == [publish.bound_file(folder, k).read_bytes() for k in (av, ah)]
    bv = mode(folder, BV)
    offline(folder, av, bv, ah)
    same_settings(imported, protected(root), "migration and edits")
    manual_import(folder, root, bv, pid, None if pid else files[2])
    bound = protected(root)
    same_settings(imported, bound, "third native import", native=bool(pid))
    ui = desktop.Driver(folder, evidence)
    try:
        ui.click("bind")
        ui.confirm("bind")
        assert all(item["status"] == "bound" for item in ui.app.scanned.values())
    finally:
        ui.app.close()
    assert desktop.snapshot(root) == before
    same_settings(bound, protected(root), "binding")
    print(
        "stage1 migration: verified P3D.4.3 ZIP, two old IDs, copies, bindings and originals preserved; 3 Custom records bound",
        flush=True,
    )
    if pid:
        # There is no editor instance while the test user changes profiles.
        local = old_files(folder)
        client_files = [publish.bound_file(folder, mid).read_bytes() for mid in (av, bv, ah)]
        last = None
        prior = bound
        for mid, key, label in ((av, "av", AV), (bv, "bv", BV), (av, "av", AV), (bv, "bv", BV)):
            activate(pid, label)
            evidence_run = observe(folder, mid)
            assert evidence_run["index"] == publish.managed(folder)[mid]["id"]
            assert (
                evidence_run["file"]
                == digest(file_json(sources.live_path(root)))
                == publish.current(folder)[2]["files"][mid]
            )
            identity = evidence_run["pid"], evidence_run["stamp"]
            current = protected(root)
            same_settings(prior, current, "native switch " + key, native=last is None)
            prior = current
            assert identity != last
            last = identity
            assert files == [] and old_files(folder) == local
            assert [publish.bound_file(folder, k).read_bytes() for k in (av, bv, ah)] == client_files
            print(
                "stage1 WPF switch",
                key,
                "via Set as active; closed editor, generated bytes, active record, runtime and Xray listener matched",
                flush=True,
            )
    active = protected(root)
    independent(root, folder, pid, evidence, a, b, av, bv, ah)
    assert desktop.snapshot(root)[:2] == before[:2]
    same_settings(active, protected(root), "scoped publications")
    assert len(sources.custom_files(root)) == 3
    print(
        "stage1 6 native rows, routing and all seeded proxy/TUN/DNS fields unchanged, "
        "workbench preserves full settings, no external echo or example-site checks",
        flush=True,
    )


def main():
    if len(sys.argv) == 4 and sys.argv[1] in ("seed", "bind", "restore"):
        root, folder = map(Path, sys.argv[2:])
        assert folder.parent == root.parent and folder.name == "独立规则集" and root.name == "v2rayN 测试"
        assert (sys.argv[1] == "seed") == (not folder.exists())
        assert root.resolve().is_relative_to(Path(os.environ["RUNNER_TEMP"]).resolve())
        legacy(root, folder, sys.argv[1])
    elif os.name == "nt":
        assert os.environ["GITHUB_ACTIONS"] == "true"
        tmp = Path(os.environ["RUNNER_TEMP"]).resolve()
        sys.path.insert(0, str(tmp / "中文 双出口 P3D"))
        root, port, files = interaction.prepare(tmp)
        official.run(root, port, lambda live, pid: run(root, files, pid))
    else:
        sys.path.insert(0, str(BASE / "client"))
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["RUNNER_TEMP"] = tmp
            root = Path(tmp) / "v2rayN 测试"
            root.mkdir()
            (root / "v2rayN.exe").touch()
            core = root / "bin/xray/xray.exe"
            core.parent.mkdir(parents=True)
            core.symlink_to(os.environ["P3_CORE"])
            port, files = desktop.prepare_synthetic(root)
            (root / "binConfigs").mkdir()
            official.write(
                root / "binConfigs/config.json",
                dict(
                    inbounds=[
                        dict(
                            protocol="mixed",
                            listen="127.0.0.1",
                            port=port,
                            tag="socks",
                            settings=dict(udp=True),
                            sniffing=dict(enabled=True, destOverride=["http", "tls"], routeOnly=False),
                        )
                    ],
                    log=dict(loglevel="warning"),
                ),
            )
            run(root, files, None)


if __name__ == "__main__":
    main()
