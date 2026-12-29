"""Windows CI only. Fresh portable v2rayN, synthetic profiles, loopback endpoints.

Vary Hysteria settings between launches of the disposable client. Compare its
actual Xray file with the adapter before testing the one-copy refresh path.
No changes to a running application's database, original profiles or settings.
"""

import gc
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import uuid
from contextlib import ExitStack, closing
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import desktop
import independent
import official


def cleanup_check(tmp):
    """Hold a real Windows file handle through the first cleanup attempt."""
    import interaction

    with ExitStack() as stack:
        # Release on the first backoff. No timing assumptions or child process.
        with patch.object(interaction, "sleep", side_effect=lambda _: held.close()) as retry:
            with interaction.native_sample(tmp) as folder:
                held = stack.enter_context((folder / "短暂占用.tmp").open("xb"))
        assert retry.call_count == 1 and not folder.exists()
    print("native19 Windows fixture sharing violation: released on retry, directory removed", flush=True)


def main():
    assert not sys.flags.optimize and os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true"
    tmp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    original = Path(os.environ["P3_CORE"]).resolve(strict=True).parents[2]
    trial = (tmp / "中文 双出口 P3D").resolve(strict=True)
    assert (
        trial.is_relative_to(tmp)
        and original.is_relative_to(tmp)
        and not (original / "guiConfigs/guiNDB.db").exists()
    )
    cleanup_check(tmp)
    sys.path.insert(0, str(trial))
    import books
    import nodes
    import policy
    import probes
    import publish
    import sources
    import verify_windows as verify
    from common import file_json, packed
    from test_workbench import site

    evidence = tmp / "evidence19"
    evidence.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(dir=tmp)) / "带宽变化"
    shutil.copytree(original, root, ignore=shutil.ignore_patterns("guiConfigs", "binConfigs"))
    folder = root.parent / "核对三组合"
    port, target = official.fixtures(root, 0, "3", [site("business.example.org", "proxy")])
    loc = sources.location(root, root)
    paths = {"7": target}
    settings = root / "guiConfigs/guiNConfig.json"

    # All writes to the synthetic source DB finish before the first WPF launch.
    with closing(sqlite3.connect(sources.database(root))) as db:
        db.execute(
            "UPDATE ProfileItem SET Finalmask='', ProtoExtra=?, TransportExtra=? WHERE IndexId='3'",
            (packed(dict(UpMbps=-1, DownMbps=-1)), packed(dict(GrpcMode="multi", XhttpMode="auto"))),
        )
        db.execute(
            "UPDATE ProfileItem SET Finalmask='', ProtoExtra=? WHERE IndexId='4'",
            (packed(dict(UpMbps=35, DownMbps=0)),),
        )
        db.execute("UPDATE ProfileItem SET Remarks='固定 HY2' WHERE IndexId='7'")
        for ident, name in (("8", "备用 VLESS"), ("9", "跳跃 HY2")):
            paths[ident] = target.with_name(str(uuid.uuid4()) + ".json")
            official.insert(
                db,
                "ProfileItem",
                dict(
                    IndexId=ident,
                    ConfigType=2,
                    CoreType=2,
                    ConfigVersion=4,
                    Address=paths[ident].name,
                    Port=0,
                    Subid="",
                    Remarks=name,
                    DisplayLog=1,
                    PreSocksPort=0,
                ),
            )
        db.commit()

    def scenario(index, cap, callback):
        # Portable test setup only; the preceding official.run has already closed the process tree.
        cfg = sources.app_settings(root)
        assert cfg["SystemProxyItem"]["SysProxyType"] == 2 and not cfg["TunModeItem"]["EnableTun"]
        cfg["IndexId"] = index
        cfg["HysteriaItem"].update(UpMbps=cap, DownMbps=cap)
        official.write(settings, cfg)
        return official.run(root, port, callback)

    def inactive(live, cap):
        app = sources.app_settings(root)
        row = sources.profiles(root, ["3"])["3"]
        assert app["IndexId"] == "3" and verify.observe(loc)["index"] == "3"
        assert set(json.loads(row["TransportExtra"])) >= {"XhttpMode", "GrpcMode"}
        nodes.check_adapter(loc, [row])
        predicted = nodes.from_profile(row, app)
        actual = live["outbounds"][0]
        official.verify_outbound(actual, predicted)
        stream = actual["streamSettings"]
        assert (
            stream["network"] == "hysteria"
            and not stream.get("xhttpSettings")
            and not stream.get("grpcSettings")
        )
        quic = stream["finalmask"]["quicParams"]
        assert quic.get("congestion") == ("brutal" if cap else "bbr")
        for name in ("brutalUp", "brutalDown"):
            assert quic.get(name) == ("100mbps" if cap else None)
        print(
            "native19 WPF 7.25.6 HY2 residual GrpcMode and XhttpMode, effective pin and mask match;",
            "inherited 100/100 Brutal" if cap else "inherited 0/0 BBR",
            flush=True,
        )

    scenario("3", 100, lambda live, pid: inactive(live, 100))
    app = sources.app_settings(root)
    project = policy.project()
    project.update(location=loc, rules=[site("a.example.org", "HOME"), site("b.example.org", "LC")])
    for k, v in probes.LEGACY.items():
        project["rules"].append(site(v, k))
    for key, row in sources.profiles(root, list("123456")).items():
        entry = nodes.candidate(
            nodes.from_profile(row, app),
            "LC" if int(key) % 2 else "HOME",
            {"3": "日常固定 HY2", "4": "家宽固定 HY2"}.get(key, "合成 " + key),
            key,
        )
        nodes.put(project, entry, confirmed=True)
    fixed, tcp, hop = policy.presets(project)
    ids = {fixed: "7", tcp: "8", hop: "9"}
    for mid, ident in ids.items():
        project["modes"][mid]["name"] = {"7": "固定 HY2", "8": "备用 VLESS", "9": "跳跃 HY2"}[ident]
    project = books.upgrade(project, folder)
    assert not nodes.audit(project)
    assert publish.save(project, folder)["published"]
    current = publish.current(folder)[0]
    for mid, ident in ids.items():
        shutil.copyfile(current / "import" / (mid + ".json"), paths[ident])
    publish.enroll_many(folder, ids, True)
    original_copies = {k: p.read_bytes() for k, p in paths.items()}
    scenario("3", 0, lambda live, pid: inactive(live, 0))

    def refresh(live, pid):
        before = desktop.snapshot(root)
        protected = independent.protected(root)
        assert live == file_json(paths["7"]) and verify.observe(loc)["index"] == "7"
        changes = nodes.audit(project)
        assert len(changes) == 1 and changes[0]["modes"] == [fixed]
        assert set(changes[0]["categories"]) == {"上行带宽（继承全局）", "下行带宽（继承全局）", "拥塞控制"}
        driver = desktop.Driver(folder, evidence)
        try:
            user = driver.app
            user.paint_home(fixed)
            user.check.invoke()
            driver.wait()
            assert user.codes[fixed] == "source"
            driver.snap("win-before")
            user.source_link.invoke()
            driver.wait()
            assert len(driver.scope().table.get_children()) == 1
            driver.snap("win-source")
            driver.click("ok")
            driver.click("cancel")
            assert not user.draft.dirty and desktop.snapshot(root) == before
            driver.click("ok")
            driver.click("ok")
            assert {k: p.read_bytes() for k, p in paths.items()} == original_copies
            assert user.draft.dirty
            user.preview_scope(set(), True)
            driver.wait()
            assert driver.scope().included == {fixed}
            driver.snap("win-one")
            driver.click("ok")
            assert not user.draft.dirty
            assert [k for k, p in paths.items() if p.read_bytes() != original_copies[k]] == ["7"]
            assert verify.inspect_mode(folder, fixed)["code"] == "reload"
            assert desktop.snapshot(root) == before
            independent.same_settings(protected, independent.protected(root), "fixed", native=True)
            print(
                "native19 WPF six source profiles 5 unchanged + 1 inherited, cancel intact, one copy written, reload required",
                flush=True,
            )
        finally:
            driver.app.close()

    with patch.object(verify, "query", side_effect=AssertionError):
        scenario("7", 0, refresh)
    gc.collect()

    def confirm(live, pid):
        assert live == file_json(paths["7"])
        assert verify.inspect_mode(folder, fixed)["code"] == "ready"
        assert not nodes.audit(publish.current(folder)[1])
        before = desktop.snapshot(root)
        # The two addresses below are deliberately simulated. Curl must not run.
        from ipaddress import IPv4Address

        def echo(host, port, domain, auth=""):
            assert domain in probes.LEGACY.values() and host in ("127.0.0.1", "::1")
            return IPv4Address("192.0.2.30" if domain == probes.LEGACY["LC"] else "198.51.100.40")

        with patch.object(verify, "query", side_effect=echo) as mocked:
            driver = desktop.Driver(folder, evidence)
            try:
                user = driver.app
                user.paint_home(fixed)
                user.check.invoke()
                driver.wait()
                assert user.codes[fixed] == "ready"
                driver.snap("win-after")
                driver.tab(3)
                user.pick.set("固定 HY2")
                user.change_target()
                driver.click("test")
                assert not mocked.called and len(driver.scope().tags) == 2
                driver.click("baseline")
                driver.click("ok")
                assert user.validation["outcome"] == "通过" and mocked.call_count == 4
                driver.snap("win-pair")
                driver.click("cancel")
            finally:
                driver.app.close()
        assert desktop.snapshot(root) == before
        print(
            "native19 WPF manual reload matched the bound file, native owner, local temporary cores, two simulated echoes",
            flush=True,
        )

    scenario("7", 0, confirm)
    gc.collect()
    for change in ("port", "interval"):
        unrelated(root, folder, port, ids, (fixed, tcp, hop), evidence, change)


def unrelated(seed, saved, port, ids, modes, evidence, change):
    """A fresh six-profile fixture per case, prepared before starting its own WPF process."""
    import editor
    import egress
    import nodes
    import publish
    import sources
    import verify_windows as verify
    from common import file_json, packed

    fixed, tcp, hop = modes
    assert change in ("port", "interval")
    tmp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    assert seed.resolve(strict=True).is_relative_to(tmp) and saved.resolve(strict=True).is_relative_to(tmp)
    workspace = Path(tempfile.mkdtemp(dir=tmp))
    root = workspace / "仅备用来源变化"
    folder = workspace / "独立草稿"
    shutil.copytree(seed, root, ignore=shutil.ignore_patterns("guiLogs"))
    p = publish.current(saved)[1]
    p["location"] = sources.location(root, root)
    cfg = sources.app_settings(root)
    assert cfg["IndexId"] == ids[fixed] and cfg["SystemProxyItem"]["SysProxyType"] == 2
    assert not cfg["TunModeItem"]["EnableTun"] and not nodes.audit(p)
    assert publish.save(p, folder)["published"]
    publish.enroll_many(folder, ids, True)
    if change == "interval":
        draft = editor.Draft(folder)
        unused = draft.add_set("未使用的测试规则", copy=True)
        draft.publish(draft.plan({unused}), [], True)
        draft.select(unused)
        draft.drop_set()
        more = deepcopy(draft.p)
        egress.add(more, "备用城市")
        draft.change(more)

    # Only edit this disposable copy. The previous WPF run has exited and this
    # one has never started. Never write the v2rayN database from the workbench.
    with closing(sqlite3.connect(sources.database(root))) as db:
        if change == "port":
            db.execute("UPDATE ProfileItem SET Port=Port+1 WHERE IndexId='1'")
            target, category = tcp, "入口端口"
        else:
            mask = json.loads(db.execute("SELECT Finalmask FROM ProfileItem WHERE IndexId='5'").fetchone()[0])
            mask["udp"][0]["settings"]["interval"] += 1
            db.execute("UPDATE ProfileItem SET Finalmask=? WHERE IndexId='5'", (packed(mask),))
            target, category = hop, "跳跃间隔"
        db.commit()

    def copies():
        paths = [publish.bound_file(folder, mid) for mid in modes]
        return [(f.read_bytes(), f.stat().st_mtime_ns) for f in paths]

    def check(live, pid):
        before = desktop.snapshot(root)
        original = copies()
        grants = publish.managed(folder)
        settings = independent.protected(root)
        assert live == file_json(publish.bound_file(folder, fixed))
        changes = nodes.audit(p)
        assert len(changes) == 1 and changes[0]["categories"] == [category]
        assert changes[0]["modes"] == [target]
        driver = desktop.Driver(folder, evidence)
        try:
            app = driver.app
            app.paint_home(fixed)
            app.check.invoke()
            driver.wait()
            assert app.codes[fixed] == "ready" and app.loaded[fixed] == "已匹配"
            assert app.codes[target] == "other" and app.report["sourceChanges"] == [[category]]
            assert verify.inspect_mode(folder, fixed)["code"] == "ready"
            assert verify.running(folder, fixed)["index"] == ids[fixed]
            driver.snap("win-inactive-" + change)
            app.source_link.invoke()
            driver.wait()
            table = driver.scope().table
            (row,) = table.get_children()
            assert category in str(table.item(row, "values"))
            driver.snap("win-category-" + change)
            driver.click("cancel")
            if change == "interval":
                app.primary.invoke()
                driver.wait()
                scope = driver.scope()
                table = desktop.find(scope, "groups")
                assert "待完成删除" in str(table.item(unused, "values"))
                table.focus_force()
                table.focus(unused)
                driver.wait()
                table.event_generate("<space>")
                driver.wait()
                assert scope.chosen == {unused}
                scope.accept.invoke()
                driver.wait()
                assert driver.modal("confirm")
                driver.snap("win-delete-only")
                driver.scope().accept.invoke()
                driver.wait()
                assert "已完成本地删除" in app.status.get() and app.codes[fixed] == "ready"
                driver.snap("win-delete-receipt")
                reopened = editor.Draft(folder)
                assert unused not in reopened.saved["rule_sets"] and reopened.pending() == (set(), True)
                assert "备用城市" in egress.labels(reopened.project).values()
                assert "备用城市" not in egress.labels(reopened.saved).values()
                assert verify.inspect_mode(folder, fixed)["code"] == "ready"
                # One rule set remains. A new Save would now target the pending
                # shared edit, so reopen and examine the actual project instead.
                driver.reopen()
                driver.tab(2)
                assert unused not in driver.app.draft.project["rule_sets"]
                assert driver.app.draft.pending() == (set(), True)
                driver.snap("win-delete-done")
        finally:
            driver.app.close()
        assert desktop.snapshot(root) == before and copies() == original
        assert publish.managed(folder) == grants and nodes.audit(p) == changes
        independent.same_settings(settings, independent.protected(root), change, native=True)
        print(
            "native19 WPF only inactive",
            change,
            "changed, active fixed HY2 ready, three copies untouched",
            "+ local removal and unrelated draft preserved" if change == "interval" else "",
            flush=True,
        )

    with patch.object(verify, "query", side_effect=AssertionError), patch.object(
        verify, "reference", side_effect=AssertionError
    ):
        official.run(root, port, check)
    gc.collect()


if __name__ == "__main__":
    main()
