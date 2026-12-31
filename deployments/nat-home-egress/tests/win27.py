"""Windows only. Stock WPF imports 3+1. The fourth is never selected or run."""

import gc
import os
from contextlib import ExitStack
from pathlib import Path
import sys

import desktop
import independent
import interaction
import official
from sniff23 import port_pair


def stage(root, folder, pid):
    import books
    import nodes
    import policy
    import publish
    import sources
    from test_workbench import site

    loc = sources.location(root, root)
    app = sources.app_settings(root)
    before = desktop.snapshot(root)
    p = policy.project()
    p.update(
        location=loc,
        rules=[
            dict(enabled=True, network="udp", port="443", outboundTag="block"),
            dict(enabled=True, ip=["192.168.0.0/16"], outboundTag="direct"),
            site("ordinary.example", "LC"),
            site("other.example", "HOME"),
            dict(enabled=True, network="tcp,udp", port="1-65535", outboundTag="HOME"),
        ],
    )
    for key, row in sources.profiles(root, list("123456")).items():
        node = nodes.candidate(
            nodes.from_profile(row, app), "LC" if int(key) % 2 else "HOME", "示例 " + key, key
        )
        nodes.put(p, node, confirmed=True)
    ids = policy.presets(p)
    assert len(ids) == 3
    project = books.upgrade(p, folder)
    next(iter(project["rule_sets"].values()))["name"] = "日常"
    assert publish.save(project, folder)["published"]
    hy = next(k for k in ids if project["modes"][k]["name"] == "智能 HY2")
    mapping = {mid: independent.manual_import(folder, root, mid, pid) for mid in ids}
    assert desktop.snapshot(root) == before
    publish.enroll_many(folder, mapping, True)
    assert set(publish.managed(folder)) == set(ids)
    print(
        "win27 WPF 3 ordinary imports by GUID, no pre-SOCKS; six original rows and routing unchanged",
        flush=True,
    )
    return hy, mapping


def inventory(folder):
    import publish

    directory, _, info = publish.current(folder)

    def stamp(f):
        return f.read_bytes(), f.stat().st_mtime_ns

    local = {mid: stamp(directory / "import" / (mid + ".json")) for mid in info["files"]}
    grants = publish.managed(folder)
    return local, {mid: (r, stamp(publish.bound_file(folder, mid))) for mid, r in grants.items()}


def exercise(root, folder, hy, pid, evidence):
    import native_tun
    import publish
    import sources
    import variants
    import verify_windows as verify
    from common import file_json

    directory, project, info = publish.current(folder)
    assert not any(native_tun.kind(cfg) for cfg in publish.anchors(directory, info).values())
    before = inventory(folder)
    client = desktop.snapshot(root)
    observed = verify.running(folder, hy)
    assert not sources.app_settings(root)["TunModeItem"]["EnableTun"]
    system = native_tun.families()
    print("win27 read-only family flags", vars(system), flush=True)
    assert system.device is False
    ui = desktop.Driver(folder, evidence)
    try:
        ui.app.paint_home(hy)
        ui.wait()
        ui.snap("win-ordinary")
        for confirm in (False, True):
            ui.app.mode_details()
            ui.wait()
            assert ui.modal("mode_details")
            ui.snap("win-details")
            ui.click("add_tun")
            assert ui.modal("add_tun")
            ui.snap("win-preview")
            assert inventory(folder) == before
            if not confirm:
                ui.click("cancel")
                assert inventory(folder) == before and desktop.snapshot(root) == client
                assert not ui.app.draft.dirty
                ui.app.paint_home(hy)
            else:
                ui.confirm("add_tun")
                assert ui.modal("tun_import")
                ui.snap("win-import")
                ui.click("ok")
        directory2, project2, info2 = publish.current(folder)
        child = variants.related(project2, hy)
        assert child and len(info2["files"]) == 4 and len(project2["rule_sets"]) == 1
        assert set(publish.managed(folder)) == set(project["modes"])
        previous, grants = inventory(folder)
        assert grants == before[1] and all(previous[k] == pair for k, pair in before[0].items())
        assert all(
            info2["artifacts"][k]["version"] == directory.name and info2["artifacts"][k]["utc"] == info["utc"]
            for k in before[0]
        )
        target = directory2 / "import" / (child + ".json")
        cfg = file_json(target)
        assert native_tun.kind(cfg)
        assert [i["sniffing"]["routeOnly"] for i in cfg["inbounds"]] == [True, False, True]
        assert cfg["inbounds"][-1]["settings"]["autoSystemWfpBlockLeak"] == ["dns", "misconfigtun"]
        assert cfg["routing"]["rules"][:5] == native_tun.guard_rules(
            native_tun.verify_build(project2["location"])
        )
        assert desktop.snapshot(root) == client
        assert verify.running(folder, hy) == observed
        assert not ui.app.draft.plan()["creates_version"]
        ui.app.paint_home(child)
        ui.wait()
        ui.snap("win-four")
        print(
            "win27 cancel + 1 native generation, 3 files, mtimes, revisions, bindings and WPF untouched",
            flush=True,
        )
    finally:
        ui.app.close()
    del ui
    gc.collect()
    # AddCustomServer gives the imported item a new ID. MainWindowViewModel.AddServerAsync
    # only reloads when it is the active ID. Require an existing active ordinary profile.
    assert verify.running(folder, hy) == observed and client[-1] and client[-1] == observed["index"]
    assert not sources.app_settings(root)["TunModeItem"]["EnableTun"]
    new_id = independent.manual_import(folder, root, child, pid)
    assert new_id != observed["index"] and verify.running(folder, hy) == observed
    assert desktop.snapshot(root) == client and native_tun.families().device is False
    ui = desktop.Driver(folder, evidence)
    try:
        ui.app.paint_home(child)
        ui.wait()
        ui.click("bind")
        ui.snap("win-bind")
        ui.confirm("bind")
        assert publish.managed(folder)[child]["id"] == new_id
        assert publish.bound_file(folder, child).read_bytes() == target.read_bytes()
        assert (
            verify.running(folder, hy) == observed and verify.inspect_mode(folder, child)["code"] == "other"
        )
        assert desktop.snapshot(root) == client
        ui.app.paint_home(child)
        ui.app.mode_details()
        ui.wait()
        ui.snap("win-bound")
        ui.click("ok")
        print(
            "win27 WPF fourth import and binding, inactive; same 3 originals, GUI, runtime and PID unchanged",
            flush=True,
        )
    finally:
        ui.app.close()
    del ui
    gc.collect()
    return child


def selective(root, folder, record, evidence, *, restore=False):
    """An ordinary Custom can be reloaded in WPF. Never activate its new counterpart."""
    from copy import deepcopy
    import editor
    import publish
    import verify_windows as verify

    hy, child = record["parent"], record["child"]
    observed = verify.running(folder, hy)
    before = desktop.snapshot(root)
    if restore:
        assert observed["file"] != record["first"]["file"]
        assert observed["pid"] != record["first"]["pid"] or observed["stamp"] != record["first"]["stamp"]
        assert before[0:2] == record["originals"]
        assert before[-1] == record["ordinary"]
        assert publish.apply(folder, child, True, restore=True)
        assert verify.running(folder, hy) == observed
        assert publish.apply(folder, hy, True, restore=True)
        assert publish.rollback(folder)
        assert desktop.snapshot(root) == before
        assert verify.inspect_mode(folder, hy)["code"] == "reload"
        _, previous = inventory(folder)
        for key, (grant, (payload, stamp)) in record["grants"].items():
            new, (data, when) = previous[key]
            assert new["id"] == grant["id"] and new["file"] == grant["file"] and data == payload
            if key not in (hy, child):
                assert previous[key] == (grant, (payload, stamp))
        print(
            "win27 WPF ordinary reload and two individual restores, unchanged other copies; second reload required",
            flush=True,
        )
        return
    record["originals"] = before[0:2]
    record["first"] = observed
    record["grants"] = inventory(folder)[1]
    d = editor.Draft(folder)
    p = deepcopy(d.p)
    # Include a real DNS policy change in this preview as well as routing.
    editor.edit_rule(p, dict(enabled=True, domain=["full:one-more.example"], outboundTag="HOME"), index=2)
    d.change(p)
    ui = desktop.Driver(folder, evidence)
    try:
        ui.app.paint_home(child)
        ui.wait()
        plan = ui.app.draft.plan()
        assert set(plan["changed"]) == set(record["grants"]) == set(plan["eligible"])
        ui.app.review(plan)
        ui.wait()
        review = ui.scope()
        assert ui.modal("publish") and child not in review.included
        for mid in review.included ^ {hy, child}:
            review.toggle(mid)
        assert review.included == {hy, child}
        ui.snap("win-update")
        ui.confirm("publish")
        _, seen = inventory(folder)
        assert {k for k, v in seen.items() if v != record["grants"][k]} == {hy, child}
        assert all(v[0]["id"] == record["grants"][k][0]["id"] for k, v in seen.items())
        assert verify.inspect_mode(folder, hy)["code"] == "reload"
        assert desktop.snapshot(root) == before
        other = next(k for k in seen if k not in (hy, child))
        ui.app.paint_home(other)
        ui.app.mode_details()
        ui.wait()
        ui.snap("win-pending")
        assert "仍用旧版" in ui.scope().contents.get("1.0", "end")
        ui.click("ok")
        print(
            "win27 selected 2/4 writable copies, other originals unchanged, stale ordinary runtime correctly refused",
            flush=True,
        )
    finally:
        ui.app.close()
    del ui
    gc.collect()


def stopped_fixture(evidence):
    """Isolated synthetic files only. No WPF or running TUN exists in this phase."""
    from unittest.mock import patch
    import sources
    import verify_windows as verify
    from common import atomic, file_json
    from test_variants27 import Options
    from test_workbench import snapshot

    fx = Options()
    try:
        fx.setUp()
        child = fx.add()
        fx.app["TunModeItem"]["EnableTun"] = True
        fx.activate(child)
        live = sources.live_path(fx.root)
        for label in ("absent", "partial", "mismatch"):
            if label == "partial":
                cfg = file_json(live)
                cfg["inbounds"][-1]["settings"]["autoSystemRoutingTable"].append("2001:db8::/64")
                atomic(live, cfg)
            elif label == "mismatch":
                fx.app["TunModeItem"]["EnableTun"] = False
                fx.activate(child)
            before = snapshot(fx.root.parent)
            with patch.object(verify, "owner", return_value=fx.seen.return_value):
                ui = desktop.Driver(fx.folder, evidence)
                try:
                    ui.app.paint_home(child)
                    ui.app.check.invoke()
                    ui.wait()
                    data = ui.app.report["inboundCheck"]
                    assert data["traffic"] == "未核实" and data["families"]["device"] == "未见在用"
                    assert {"absent": "未见在用", "partial": "部分", "mismatch": "开关与文件"}[label] in data[
                        "summary"
                    ]
                    if label == "partial":
                        assert data["families"]["runtime"][1] == "局部覆盖"
                        assert "不一致" in data["action"]
                    ui.app.entry_link.invoke()
                    ui.wait()
                    ui.scope().entries.selection_set("tun")
                    ui.wait()
                    ui.snap("win-entry-" + label)
                    ui.click("ok")
                finally:
                    ui.app.close()
            assert snapshot(fx.root.parent) == before
            del ui
            gc.collect()
        print(
            "win27 stopped synthetic TUN files, simulated ownership only, no interface, partial IPv6, switch conflict",
            flush=True,
        )
    finally:
        fx.doCleanups()


def main():
    assert os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true" and not sys.flags.optimize
    tmp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    trial = (tmp / "中文 双出口 P3D").resolve(strict=True)
    assert trial.is_relative_to(tmp)
    sys.path.insert(0, str(trial))
    import sources

    root, _, files = interaction.prepare(tmp)
    assert not files and root.resolve().is_relative_to(tmp)
    folder = root.parent / "三个普通组合"
    evidence = tmp / "win27"
    evidence.mkdir()
    with ExitStack() as reserve:
        port = port_pair(reserve)
    record = {}
    for phase in ("seed", "add", "restore", "returned"):
        app = sources.app_settings(root)
        assert app["SystemProxyItem"]["SysProxyType"] == 2 and not app["TunModeItem"]["EnableTun"]
        app["TunModeItem"].update(
            EnableLegacyProtect=False, StrictRoute=True, AutoRoute=True, Mtu=1400, EnableIPv6Address=False
        )
        app["Inbound"][0].update(
            LocalPort=port,
            SecondLocalPortEnabled=True,
            AllowLANConn=False,
            SniffingEnabled=True,
            RouteOnly=False,
            DestOverride=["http", "tls"],
        )
        if phase != "seed":
            import publish
            import native_tun
            from common import file_json

            assert record["ordinary"] == publish.managed(folder)[record["parent"]]["id"]
            assert not native_tun.kind(file_json(publish.bound_file(folder, record["parent"])))
            app["IndexId"] = record["ordinary"]
        official.write(root / "guiConfigs/guiNConfig.json", app)

        def ready(live, pid):
            assert all(i["protocol"] == "mixed" and i["listen"] == "127.0.0.1" for i in live["inbounds"])
            if phase == "seed":
                hy, mapping = stage(root, folder, pid)
                record.update(parent=hy, ordinary=mapping[hy])
            elif phase == "add":
                record["child"] = exercise(root, folder, record["parent"], pid, evidence)
                selective(root, folder, record, evidence)
            elif phase == "restore":
                selective(root, folder, record, evidence, restore=True)
            else:
                import verify_windows as verify

                assert verify.running(folder, record["parent"])["file"] == record["first"]["file"]
                assert desktop.snapshot(root)[0:2] == record["originals"]
                assert native_tun.families().device is False
                print(
                    "win27 ordinary reload returned to original file. TUN copy never selected or run",
                    flush=True,
                )

        official.run(root, port, ready)
    assert record["child"]
    stopped_fixture(evidence)
    print(
        "win27 complete; no device, administrative request, system proxy change or TUN traffic test",
        flush=True,
    )


if __name__ == "__main__":
    main()
