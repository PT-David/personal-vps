"""Windows-only P3D.4 acceptance. A fresh portable v2rayN per case, never a user instance.

Only the echo request is replaced. The configured smart files, registry, runtime,
listener ownership, temporary reference Xray processes, and Tk interactions are real.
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
from dataclasses import replace
from ipaddress import IPv4Address
from pathlib import Path
from unittest.mock import patch

import desktop
import official


def prepare(root, active, live):
    import compose
    import nodes
    import policy
    import publish
    import sources

    rows = [
        dict(enabled=True, domain=["full:" + name], outboundTag=tag, remarks="已设置 " + tag)
        for tag, name in policy.TARGETS.items()
    ]
    rows += [
        dict(enabled=True, network="udp", port="22340", outboundTag="block"),
        dict(enabled=True, ip=["192.0.2.0/24"], outboundTag="direct"),
        dict(enabled=True, domain=["full:local.example"], outboundTag="HOME"),
        dict(enabled=True, port="1-65535", outboundTag="LC"),
    ]
    if active == "7":
        # Both domains exist and the correct smart node is active, but other rules precede them.
        rows[:4] = rows[2:4] + rows[:2]
    # Seed the disposable database before launch. It is read-only for the duration of each exercise.
    port, target = official.fixtures(
        root, 0, active, [dict(enabled=True, domain=["full:local.example"], outboundTag="proxy")]
    )
    keys = {"7": "智能 VLESS", "8": "智能 HY2", "9": "智能 HY2-hop"}
    paths = {"7": target}
    with closing(sqlite3.connect(sources.database(root))) as db:
        db.execute("UPDATE ProfileItem SET Remarks=? WHERE IndexId='7'", (keys["7"],))
        db.execute("UPDATE ProfileItem SET Remarks=? WHERE IndexId='6'", ("普通家宽跳跃",))
        for ident in ("8", "9"):
            path = target.with_name(str(uuid.uuid4()) + ".json")
            paths[ident] = path
            official.insert(
                db,
                "ProfileItem",
                dict(
                    IndexId=ident,
                    ConfigType=2,
                    CoreType=2,
                    ConfigVersion=4,
                    Address=path.name,
                    Port=0,
                    Subid="",
                    Remarks=keys[ident],
                    DisplayLog=1,
                ),
            )
        db.commit()
    cfg = deepcopy(live)
    cfg["inbounds"][0]["port"] = port
    (root / "binConfigs").mkdir(exist_ok=True)
    official.write(sources.live_path(root), cfg)
    loc = sources.location(root, root)
    folder = root.parent / "工具 验收"
    p = policy.project()
    p.update(location=loc, rules=rows)
    app = sources.app_settings(root)
    assert not app["TunModeItem"]["EnableTun"]
    for index, raw in sources.profiles(root, list("123456")).items():
        node = nodes.candidate(
            nodes.from_profile(raw, app), "LC" if int(index) % 2 else "HOME", raw["Remarks"], index
        )
        nodes.put(p, node, confirmed=True)
    hy, vl, hop = policy.presets(p)
    mids = [vl, hy, hop]
    assert publish.save(p, folder)["published"]
    for mid, index in zip(mids, keys):
        official.write(paths[index], compose.generate(p)[mid])
    publish.enroll_many(folder, dict(zip(mids, keys)), True)
    if active == "7":
        # The approved rule repair below creates the fourth version for the history check.
        for pos in range(2):
            p["rules"][-2]["domain"] = [f"full:new{pos}.example"]
            diff = publish.plan(p, folder)
            publish.update(p, folder, diff, mids, True)
    return port, folder, mids, paths


def repair(driver, calls, paths, copies, mid):
    import verify_windows as verify

    app = driver.app
    previous = deepcopy(app.p)
    driver.click("test")
    win = driver.scope()
    assert win.state_info["code"] == "ready" and not win.state_info["tun"]
    assert not win.state_info["rules_ok"] and not win.state_info["missing"]
    assert not calls
    driver.click("baseline")
    assert app.reference and win.accept.instate(["disabled"])
    assert "第 3 条" in win.rules.get() and "第 4 条" in win.rules.get()
    driver.snap("18-rule-diagnosis")
    driver.click("targets")
    assert driver.modal("repair_rules")
    driver.snap("19-rule-repair")
    driver.click("cancel")
    assert app.reference and not app.draft.dirty and driver.scope() is win
    driver.click("targets")
    driver.click("ok")
    assert app.draft.dirty and app.reference is None
    assert app.p["rule_ids"][:2] == previous["rule_ids"][2:4] and app.p["origins"] == previous["origins"]
    assert all(p.read_bytes() == copies[k] for k, p in paths.items())
    driver.click("save")
    driver.click("ok")
    assert not app.draft.dirty and all(p.read_bytes() != copies[k] for k, p in paths.items())
    info = verify.inspect_mode(app.folder, mid)
    assert info["rules_ok"] and info["code"] == "reload", info["code"]
    assert calls == ["temporary", "temporary"]
    print("P3D4.2 misplaced rules blocked; cancel, reuse, draft, publish and reload gate OK", flush=True)


def retry_cleanup(driver, folder):
    """Hold the actual project open on Windows after the atomic rename, not a mocked unlink."""
    import history

    stage = folder / history.STAGE
    move = Path.rename
    with ExitStack() as handles:

        def opened(path, dest):
            result = move(path, dest)
            if dest == stage:
                handles.enter_context((stage / "project.json").open("rb"))
            return result

        with patch.object(Path, "rename", opened):
            driver.confirm(fail=True)
        assert (folder / history.TICKET).is_file() and driver.modal("error")
        assert {p.name for p in stage.iterdir()} == {"project.json", "manifest.json"}
        driver.snap("20-cleanup-stop")
    driver.click("ok")
    driver.click("history")
    driver.fill("keep", "2")
    driver.click("preview")
    plan = driver.scope().plan
    assert plan["pending_cleanup"] and plan["drop_versions"] == 1 and plan["drop_backups"] == 0
    driver.snap("21-cleanup-retry")
    driver.click("ok")
    driver.confirm()
    assert not stage.exists() and not (folder / history.TICKET).exists()
    assert not history.preview(folder, 2)["pending_cleanup"]
    print(
        "P3D4.3 real Windows file held open after rename: 2/5 JSON files left in cleanup, 3 complete live versions. Release + preview + retry succeeded.",
        flush=True,
    )


def check_export(driver, expected, passed):
    driver.click("redacted")
    data = json.loads(driver.root.clipboard_get())
    network = data["network"]
    row = next(r for r in data["modes"] if r["number"] == network["target"])
    assert row["code"] == network["activity"] == expected
    assert row["loaded"] == (expected == "ready")
    assert (row["egress"] == "符合预期") == passed and (network["result"] == "通过") == passed
    assert "checkedUTC" in data and ("comparedUTC" in network) == passed
    return data


def exercise(root, folder, mids, paths, port, active, evidence, misplaced=False):
    import history
    import policy
    import publish
    import sources
    import verify_windows as verify

    assert verify.observe(sources.location(root, root))["index"] == active
    before = desktop.snapshot(root)
    copies = {k: p.read_bytes() for k, p in paths.items()}
    calls = []
    # RFC 5737 documentation addresses only. The test never contacts the public echo sites.
    echoes = {"LC": IPv4Address("192.0.2.10"), "HOME": IPv4Address("198.51.100.201")}

    def simulated_echo(host, which, domain, auth=""):
        assert host in ("127.0.0.1", "::1") and domain in policy.TARGETS.values()
        if auth:
            assert which != port
            calls.append("temporary")
        else:
            assert which == port
            calls.append("current")
        return echoes["LC" if domain == policy.TARGETS["LC"] else "HOME"]

    # Every test uses a passive stand-in at the curl boundary. Never contact the echo sites.
    with patch.object(verify, "query", side_effect=simulated_echo):
        driver = desktop.Driver(folder, evidence)
        app = driver.app
        try:
            driver.tab(3)
            if misplaced:
                repair(driver, calls, paths, copies, mids[0])
                assert desktop.snapshot(root) == before
                assert all(item["status"] == "bound" for item in publish.scan(folder).values())
                print(
                    "P3D4.2 original rows, selected ID and running file unchanged before restart", flush=True
                )
                return
            if active == "7":
                driver.click("history")
                win = driver.scope()
                assert win.plan["versions"] == 4 and not win.plan["enabled"]
                driver.fill("keep", "2")
                driver.click("preview")
                assert win.plan["drop_versions"] == 2 and win.plan["drop_backups"] == 6
                driver.snap("12-history")
                driver.click("ok")
                retry_cleanup(driver, folder)
                assert not app.busy and len(list((folder / "versions").iterdir())) == 2
                assert history.preview(folder, 2)["free"] == 0
                assert not history.preferences(folder)["enabled"]
                print(
                    "P3D4 storage: manual preview and confirmation; 2 versions + 6 backups removed; repeat 0",
                    flush=True,
                )
            driver.click("diagnose")
            assert len(app.report["modes"]) == 3 and not calls
            driver.click("test")
            win = driver.scope()
            assert driver.modal("network") and win.state_info["mid"] == mids[0]
            assert win.rule_btn.instate(["disabled"]) and not calls
            expected = {"6": "ordinary", "8": "other", "7": "ready"}[active]
            assert win.state_info["code"] == expected, win.state_info["code"]
            assert not win.state_info["tun"]
            driver.click("baseline")
            assert driver.scope() is win and app.reference and calls == ["temporary", "temporary"]
            assert win.state_info["code"] == expected
            for tag, ip in echoes.items():
                assert win.ips["sample"][tag].get() == str(ip)
                assert win.ips["comparison"][tag].get() == ""
            if active != "7":
                assert win.accept.instate(["disabled"])
                driver.snap("13-ordinary" if active == "6" else "14-other")
                try:
                    verify.compare(folder, mids[0], app.reference)
                except verify.Gate as exc:
                    assert exc.code == expected
                else:
                    raise AssertionError("comparison should refuse the wrong activity")
                assert calls == ["temporary", "temporary"]
                print(
                    "P3D4 blocked",
                    expected,
                    "no comparison requests; reference allowed without TUN",
                    flush=True,
                )
            else:
                ref = app.reference
                driver.click("ok")
                assert driver.scope() is win and calls == ["temporary", "temporary", "current", "current"]
                assert "两个出口均符合各自预期" in win.summary.get()
                for tag, ip in echoes.items():
                    assert win.ips["comparison"][tag].get() == str(ip)
                driver.snap("15-compared")
                driver.click("cancel")
                assert "两个出口均符合各自预期" in app.log.get("1.0", "end")
                assert all(app.log.get("1.0", "end").count(str(ip)) == 2 for ip in echoes.values())
                driver.snap("16-result")
                assert not check_export(driver, expected, True)["steps"]
                driver.click("diagnose")
                assert check_export(driver, expected, True)["steps"]
                assert calls == ["temporary", "temporary", "current", "current"]
                print(
                    "P3D4.3 matching local and comparison status; copying both snapshots issued no additional requests",
                    flush=True,
                )
                exported = driver.root.clipboard_get()
                forbidden = [
                    "智能 VLESS",
                    "普通家宽跳跃",
                    *map(str, echoes.values()),
                    str(root),
                    "127.0.",
                    *mids,
                ]
                assert not any(x in exported for x in forbidden)
                driver.click("test")
                win = driver.scope()
                assert "两个出口均符合各自预期" in win.summary.get()
                assert all(win.ips["comparison"][tag].get() == str(ip) for tag, ip in echoes.items())
                driver.choose("target_mode", 1)
                assert not any(v.get() for group in win.ips.values() for v in group.values())
                assert not any(str(ip) in app.log.get("1.0", "end") for ip in echoes.values())
                assert not app.reference and win.accept.instate(["disabled"]) and not app.tests
                try:
                    verify.compare(folder, mids[1], ref)
                except ValueError as exc:
                    assert "组合" in str(exc)
                else:
                    raise AssertionError("mode must invalidate a different baseline")
                driver.choose("target_mode", 0)
                assert not app.reference
                driver.click("baseline")
                app.reference = replace(app.reference, created=app.reference.created - 1802)
                driver.wait(lambda: app.reference is None)
                assert win.accept.instate(["disabled"]) and "30 分钟" in win.summary.get()
                assert not any(v.get() for group in win.ips.values() for v in group.values())
                assert not any(str(ip) in app.log.get("1.0", "end") for ip in echoes.values())
                print(
                    "P3D4.1 IP fields: sample and measured visible locally, redacted, cleared on change and expiry",
                    flush=True,
                )
                driver.snap("17-expired")
                assert calls.count("current") == 2
                print(
                    "P3D4 smart VLESS loaded; no TUN; isolated Xray listeners, simulated echo, panel persistence, expiry, cross-mode and redaction OK",
                    flush=True,
                )
            driver.click("cancel")
            if active != "7":
                assert not check_export(driver, expected, False)["steps"]
                assert calls == ["temporary", "temporary"]
        finally:
            app.close()
    assert desktop.snapshot(root) == before and all(p.read_bytes() == copies[k] for k, p in paths.items())
    assert all(item["status"] == "bound" for item in publish.scan(folder).values())
    print("P3D4 original rows, selected ID, runtime and 3 bound copies unchanged", flush=True)


def main():
    assert os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true"
    tmp = Path(os.environ["RUNNER_TEMP"]).resolve()
    original = Path(os.environ["P3_CORE"]).resolve().parents[2]
    assert original.is_relative_to(tmp) and not (original / "guiConfigs/guiNDB.db").exists()
    sys.path.insert(0, str(tmp / "中文 双出口 P3D"))

    def portable():
        root = Path(tempfile.mkdtemp(dir=tmp)) / "P3D4 测试"
        shutil.copytree(original, root, ignore=shutil.ignore_patterns("guiConfigs", "binConfigs"))
        return root

    seed = portable()
    port, _ = official.fixtures(seed, 0, "1", [dict(enabled=True, network="tcp,udp", outboundTag="proxy")])
    native = official.run(seed, port, lambda live, pid: None)
    evidence = tmp / "evidence"
    evidence.mkdir(exist_ok=True)
    for active in ("6", "8", "7"):
        root = portable()
        port, folder, mids, paths = prepare(root, active, native)
        # Remove only the bootstrap file in the never-started CI fixture. v2rayN must create its own runtime.
        (root / "binConfigs/config.json").unlink()
        if active == "7":
            official.run(
                root,
                port,
                lambda cfg, pid: exercise(root, folder, mids, paths, port, active, evidence, misplaced=True),
            )
            # Start this same portable installation again to load the published copy.
        official.run(
            root, port, lambda cfg, pid: exercise(root, folder, mids, paths, port, active, evidence)
        )


if __name__ == "__main__":
    # Python normally logs Tk destructor failures without making the job fail.
    ignored = []

    def record(failure):
        ignored.append(failure.exc_type.__name__)
        sys.__unraisablehook__(failure)

    with patch.object(sys, "unraisablehook", record):
        main()
        gc.collect()
    assert not ignored, "unraisable exceptions in Windows UI: " + str(ignored)
    print("P3D4 Windows UI shutdown clean", flush=True)
