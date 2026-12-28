"""Issue #8: real independent Custom imports on an isolated Windows Actions runner.

Only fixture loopback nodes, synthetic rules and a fresh portable installation.
No requests to echo services, no real sites and no snapshot or profile uploads.
"""

import os
import sys
from copy import deepcopy
from pathlib import Path

import desktop
import independent
import interaction
import official


def seed(folder, root):
    import editor
    import nodes
    import policy
    import sources

    p = policy.project()
    rule = dict(enabled=True, ruleType=1, domain=["full:example.org"], outboundTag="LC")
    p.update(location=sources.location(root, root), rules=[rule])
    settings = sources.app_settings(root)
    for key, row in sources.profiles(root, list("123456")).items():
        ob = nodes.from_profile(row, settings)
        node = nodes.candidate(ob, "LC" if int(key) % 2 else "HOME", row["Remarks"], key)
        nodes.put(p, node, confirmed=True)
    hy, av, hop = policy.presets(p)
    d = editor.Draft(folder)
    d.change(p)
    a = d.sid
    d.rename_set("日常")
    b = d.add_set("社交", copy=True)
    p = deepcopy(d.p)
    editor.edit_rule(p, dict(rule, outboundTag="HOME"), p["rule_ids"][0])
    p["default"] = "HOME"
    bv = policy.put_mode(p, "社交 VLESS", p["modes"][av]["selected"])
    d.change(p)
    d.publish(d.plan({a, b}, shared=True), [], True)
    assert d.saved["modes"][av]["selected"] == d.saved["modes"][bv]["selected"]
    return a, b, av, hy, hop, bv


def exercise(root, pid):
    import publish
    import sources
    from common import Refused, file_json

    folder = root.parent / "独立更新"
    before = desktop.snapshot(root)
    settings = independent.protected(root)
    assert not settings["TunModeItem"]["EnableTun"]
    a, b, av, hy, hop, bv = seed(folder, root)
    first = {av, hy, hop}
    mapping = {mid: independent.manual_import(folder, root, mid, pid) for mid in (av, hy, hop)}
    evidence = root.parent / "local-evidence"
    ui = desktop.Driver(folder, evidence)
    try:
        ui.click("bind")
        ui.confirm("bind")
        assert {k: r["id"] for k, r in publish.managed(folder).items()} == mapping
    finally:
        ui.app.close()
    external_id = independent.manual_import(folder, root, bv, pid)
    old = publish.target(root, publish.copies(folder, bv)[0])
    original = old.read_bytes()
    records = {r["IndexId"]: r for r in sources.custom_files(root)}
    assert set(records) == set(mapping.values()) | {external_id} and len(records) == 4
    imported = independent.protected(root)
    independent.same_settings(settings, imported, "four native imports", native=True)
    assert before == desktop.snapshot(root)
    print(
        "revision2: 4 Custom copies verified, A VLESS/HY2/hopping bound, B VLESS shares A's nodes, unbound",
        flush=True,
    )

    def bound():
        return {mid: publish.bound_file(folder, mid).read_bytes() for mid in first}

    def guards():
        assert old.read_bytes() == original
        assert records == {r["IndexId"]: r for r in sources.custom_files(root)}
        assert {k: r["id"] for k, r in publish.managed(folder).items()} == mapping
        assert desktop.snapshot(root) == before
        independent.same_settings(imported, independent.protected(root), "isolated updates")

    ui = desktop.Driver(folder, evidence)
    try:

        def select(mid):
            ui.tab(0)
            ui.row(ui.app.modes, mid)
            assert ui.app.mode_id() == mid
            assert ui.app.primary.cget("text") == "保存并更新"

        select(av)
        assert not ui.app.quick_bind.instate(["disabled"])
        select(bv)
        assert ui.app.scanned[bv]["status"] == "found" and ui.app.bindable() == [bv]
        assert not ui.app.quick_bind.instate(["disabled"])
        local = independent.old_files(folder)
        initial = bound()
        ui.click("primary")
        assert ui.modal("publish") and not ui.scope().plan["creates_version"] and not ui.scope().included
        ui.click("cancel")
        assert local == independent.old_files(folder) and initial == bound()
        guards()
        print(
            "revision2: matching unbound Custom leaves primary action stable; no-op preview and cancel write nothing",
            flush=True,
        )

        independent.add(ui, a, "news.example.org")
        ui.click("save")
        assert ui.modal("publish") and set(ui.scope().plan["changed"]) == first
        assert ui.scope().included == first
        ui.row(ui.scope().changes, hop)
        assert ui.scope().included == {av, hy}
        ui.confirm("publish")
        partial = bound()
        assert {k for k in first if initial[k] != partial[k]} == {av, hy}
        assert ui.app.scanned[hop]["status"] == "outdated" and ui.app.scanned[bv]["status"] == "found"
        guards()
        ui.reopen()
        select(av)
        ui.click("primary")
        assert ui.modal("publish") and ui.scope().plan["backlog"] == [hop]
        assert not ui.scope().plan["changed"] and not ui.scope().included
        version = publish.state(folder)
        ui.row(ui.scope().changes, hop)
        assert ui.scope().included == {hop}
        ui.confirm("publish")
        updated = bound()
        assert {k for k in first if partial[k] != updated[k]} == {hop}
        assert version == publish.state(folder) and ui.app.scanned[hop]["status"] == "bound"
        guards()
        print(
            "revision2: A-only rule save rewrote 2 selected copies, deferred hopping across reopen, explicit catch-up only, no new version",
            flush=True,
        )

        ui.tab(2)
        ui.choose("sets", list(ui.app.book.set_ids.values()).index(b))
        ui.row(ui.app.book.tree, ui.app.p["rule_ids"][0])
        assert ui.app.p["rules"][0]["outboundTag"] == "HOME"
        ui.choose("dest", 0)
        ui.confirm()
        assert ui.app.p["rules"][0]["outboundTag"] == "LC"
        assert ui.app.draft.pending() == ({b}, False)
        local = independent.old_files(folder)
        select(av)
        ui.click("primary")
        assert ui.modal("scope") and not ui.scope().chosen
        ui.click("cancel")
        select(bv)
        ui.click("primary")
        assert ui.modal("publish") and ui.scope().plan["changed"] == [bv]
        assert not ui.scope().included and not ui.scope().plan["eligible"]
        ui.click("cancel")
        assert local == independent.old_files(folder) and updated == bound()
        guards()
        ui.click("primary")
        ui.confirm("publish")
        assert not ui.app.draft.dirty and updated == bound()
        generated = publish.current(folder)[0] / "import" / (bv + ".json")
        assert generated.read_bytes() != original
        assert file_json(generated)["routing"]["rules"][0]["outboundTag"] == "LC"
        guards()
        ui.reopen()
        select(bv)
        status = ui.app.scanned[bv]
        assert status["status"] == "unverified" and status["old_match"] and not status["available"]
        assert not ui.app.bindable() and ui.app.quick_bind.instate(["disabled"])
        assert "保留旧版" in ui.app.instructions.get()
        try:
            publish.enroll(folder, bv, external_id, True)
        except Refused:
            pass
        else:
            raise AssertionError("old B copy offered for binding")
        assert updated == bound()
        guards()
        print(
            "revision2: home A did not select pending B; B HOME to LC published locally only, old copy unverified after reopen, stale binding refused",
            flush=True,
        )
        print(
            "revision2: 6 native rows, routing, active profile, runtime, proxy/TUN/DNS fields and 4 Custom identities preserved; no external probes",
            flush=True,
        )
    finally:
        ui.app.close()


if __name__ == "__main__":
    assert os.name == "nt" and os.environ["GITHUB_ACTIONS"] == "true"
    tmp = Path(os.environ["RUNNER_TEMP"]).resolve()
    sys.path.insert(0, str(tmp / "中文 双出口 P3D"))
    root, port, files = interaction.prepare(tmp)
    assert not files
    official.run(root, port, lambda live, pid: exercise(root, pid))
