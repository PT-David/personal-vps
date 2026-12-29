"""Issue #19. WPF Custom loading on Windows CI; simulated selection on Linux.

No curl or real exit. Use the actual active routing and check the real selection
and PID; all test packets instead go to an isolated copy of Xray on loopback.
Only fictional names and documentation addresses can appear in the screenshots.
"""

import gc
import os
import time
from contextlib import ExitStack
from ipaddress import IPv4Address
from pathlib import Path
from unittest.mock import patch

import desktop
import independent
import multi18


def view(driver, mid, lab, ids, second):
    import verification_ui
    import verify_windows as verify
    from common import packed

    app = driver.app
    driver.tab(3)
    app.pick.set(app.draft.saved["modes"][mid]["name"])
    app.change_target()
    driver.click("test")
    win = driver.scope()
    assert win.state_info["code"] == "ready" and len(win.targets) == 4
    assert not app.reference and not app.tests and not lab.records
    assert list(win.state_info["rule_positions"].values()) == [5, 6, 7, 8]

    def snap(name):
        if os.name == "nt":
            driver.snap(name)

    driver.click("baseline")
    baseline = app.reference
    assert baseline.values == lab.address and not win.accept.instate(["disabled"])
    if not second:
        lab.fail[ids["jp"]] = "refuse"
        driver.click("ok")
        assert app.validation["outcome"] == "部分完成"
        assert app.validation["comparison"] == {
            k: (verify.FAILED if k == ids["jp"] else verify.MATCH) for k in lab.targets
        }
        assert not lab.ready(0.1)
        snap("win-partial")
        win.rows.buttons[ids["jp"]].invoke()
        driver.wait()
        assert "c.example.org" in driver.scope().contents.get("1.0", "end")
        snap("win-impact")
        driver.click("ok")
        lab.fail.clear()
        lab.address[ids["jp"]] = lab.address[ids["us"]]
        driver.click("ok")
        assert app.validation["outcome"] == "无法区分"
        snap("win-shared")
        lab.address[ids["jp"]] = baseline.values[ids["jp"]]
        lab.address["HOME"] = IPv4Address("203.0.113.24")
        driver.click("ok")
        assert app.validation["outcome"] == "不一致" and app.reference is baseline
        assert app.reference.values["HOME"] != lab.address["HOME"]
        snap("win-changed")
        lab.address["HOME"] = baseline.values["HOME"]
    driver.click("ok")
    assert app.validation["outcome"] == "通过"
    assert all(win.ips["comparison"][k].get() == str(lab.address[k]) for k in lab.targets)
    safe = packed(verification_ui.redacted(app))
    assert all(str(v) not in safe for v in (*lab.address.values(), *lab.targets, *lab.targets.values()))
    assert not lab.ready(0.1)
    if second:
        snap("win-backup")
    else:
        win.selection.set(multi18.NAMES["tcp"])
        win.changed()
        driver.wait()
        assert win.state_info["code"] == "other"
        assert win.accept.instate(["disabled"]) and not app.reference and not app.tests
        assert not any(v.get() for group in win.ips.values() for v in group.values())
        snap("win-switch")
    driver.click("cancel")
    return baseline


def exercise(root, files, pid):
    import books
    import editor
    import probes
    import publish
    import sources
    import test_receivers19
    import verify_windows as verify
    from common import atomic, file_json, Refused
    from test_workbench import site, snapshot

    folder = root.parent / "核验工作台"
    evidence = Path(os.environ["RUNNER_TEMP"]) / "evidence19" if pid else root.parent / "evidence19"
    evidence.mkdir(exist_ok=True)
    original = desktop.snapshot(root)
    before = independent.protected(root)
    project, ids = multi18.build(root)
    rule_set = books.view(project, ids["a"])
    targets = probes.targets(rule_set)
    for k, v in targets.items():
        editor.edit_rule(rule_set, site(v, k), kind="合成检测站")
    project = books.from_view(project, ids["a"], rule_set)
    assert publish.save(project, folder)["published"]
    multi18.bind(root, folder, pid, files, ids)
    assert desktop.snapshot(root) == original
    saved = snapshot(folder)
    copies = {mid: publish.bound_file(folder, mid).read_bytes() for mid in project["modes"]}
    old = None
    last = None
    count = 0
    for key in ("daily", "tcp"):
        mid = ids[key]
        with ExitStack() as stack:
            if pid:
                multi18.activate(pid, multi18.NAMES[key])
                seen = independent.observe(folder, mid)
                assert seen["index"] == publish.managed(folder)[mid]["id"]
                assert last != (seen["pid"], seen["stamp"])
                last = seen["pid"], seen["stamp"]
            else:
                app = sources.app_settings(root)
                atomic(
                    root / "guiConfigs/guiNConfig.json",
                    dict(app, IndexId=publish.managed(folder)[mid]["id"]),
                )
                atomic(sources.live_path(root), file_json(publish.bound_file(folder, mid)))
                fake = ("127.0.0.1", 150, int((time.time() + 11644473640) * 1e7))
                stack.enter_context(patch.object(verify, "listener", return_value=fake))
            live = file_json(sources.live_path(root))
            assert live == file_json(publish.bound_file(folder, mid))
            running = desktop.snapshot(root)
            lab = test_receivers19.Receivers(stack, live, targets)
            if old:
                try:
                    verify.compare(folder, mid, old)
                except Refused:
                    pass
                else:
                    raise AssertionError("other combination reused")
                assert not lab.records
            driver = desktop.Driver(folder, evidence)
            try:
                old = view(driver, mid, lab, ids, key == "tcp")
            finally:
                driver.app.close()
            del driver
            gc.collect()
            count += len(lab.records)
            lab.records.clear()
            if key == "daily":
                lab.verify_routes(folder, mid, ids["jp"], ids["us"])
                count += len(lab.records)
                print(
                    "verify19 39 local observations: success, timeout, rejection, missing, shared IPs, dynamic",
                    flush=True,
                )
            for name, dest in zip("abcde", ("HOME", "LC", ids["jp"], ids["us"], "LC"), strict=True):
                assert (
                    lab.exchange(lab.entry, dest, name + ".example.org", "combination") == lab.address[dest]
                )
                count += 1
            assert not lab.ready(0.15)
            assert copies == {k: publish.bound_file(folder, k).read_bytes() for k in copies}
            assert desktop.snapshot(root) == running and snapshot(folder) == saved
            independent.same_settings(before, independent.protected(root), "verify19", native=bool(pid))
            print(
                "verify19",
                key,
                "real WPF owner + file" if pid else "simulated owner + file",
                "positions 5-8, 4 observations, ABCD and default, unchanged bindings and settings",
                flush=True,
            )
    assert count == 77
    print(
        "verify19 77 loopback observations, including 10 business/default requests, no delivery to direct",
        flush=True,
    )


if __name__ == "__main__":
    multi18.main(exercise)
