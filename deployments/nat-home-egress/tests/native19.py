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
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import desktop
import independent
import official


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


if __name__ == "__main__":
    main()
