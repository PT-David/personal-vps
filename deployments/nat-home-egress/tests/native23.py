"""Windows-only entry checks, using the trial ZIP, temporary profiles and official portable client.

No real adapter is used. Only no-TUN, no-LAN settings may reach official.run.
All conflicting settings and native guards are exercised on stopped, synthetic files.
"""

import gc
import json
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from ipaddress import IPv4Address
from pathlib import Path
from unittest.mock import patch

import desktop
import official
from sniff23 import port_pair


def observations(root, folder, mid, target, evidence):
    import probes
    import sources
    import verify_windows as verify
    from common import file_json

    before = desktop.snapshot(root)
    untouched = target.read_bytes()
    calls = []

    def echo(host, port, domain, auth=""):
        assert host in ("127.0.0.1", "::1") and domain in probes.HOSTS
        calls.append(("one" if auth else "mixed", domain))
        return IPv4Address("192.0.2.10" if domain == probes.LEGACY["LC"] else "198.51.100.20")

    with patch.object(verify, "query", side_effect=echo):
        driver = desktop.Driver(folder, evidence)
        try:
            app = driver.app
            app.paint_home(mid)
            app.check.invoke()
            driver.wait()
            assert app.codes[mid] == "ready" and not calls
            data = app.report["inboundCheck"]
            assert data["generatedMatch"] == data["runtimeMatch"] == "一致"
            assert data["front"] == "未见同源前置进程", data["front"]
            assert data["guiTun"] == "未启用" and data["runtime"]["tun"] == "无"
            for tag in ("socks", "socks2"):
                row = data["runtime"][tag]
                assert row["enabled"] and not row["routeOnly"] and row["protocols"] == ["HTTP", "TLS"]
                assert data["owners"][tag] == "匹配"
            assert file_json(target) == file_json(sources.live_path(root))
            driver.snap("win-home")
            app.entry_link.invoke()
            driver.wait()
            panel = driver.scope()
            assert panel.entries.get_children() == ("socks", "socks2")
            driver.row(panel.entries, "socks2")
            assert "第二入口" in panel.caption.get()
            driver.snap("win-dual")
            driver.click("copy_check")
            report = driver.root.clipboard_get()
            assert json.loads(report)["inboundCheck"] == data
            assert all(
                v not in report for v in (str(root), mid, target.name, "合成入口", "business.example.org")
            )
            driver.click("sniff_faq")
            assert driver.scope() != panel
            driver.scope().destroy()
            driver.wait()
            assert driver.scope() == panel
            driver.click("ok")
            assert not calls
            driver.tab(3)
            app.pick.set(next(k for k, v in app.mode_choices.items() if v == mid))
            app.change_target()
            driver.click("test")
            win = driver.scope()
            assert not calls and win.state_info["rule_positions"].keys() == {"LC"}
            driver.click("baseline")
            assert calls == [("one", probes.LEGACY[k]) for k in ("LC", "HOME")]
            driver.click("ok")
            assert calls[-1] == ("mixed", probes.LEGACY["LC"]) and len(calls) == 3
            assert app.validation["comparison"] == {"LC": verify.MATCH, "HOME": verify.BLOCKED}
            assert app.validation["outcome"] == "部分完成" and not win.ips["comparison"]["HOME"].get()
            driver.snap("win-partial")
            driver.click("cancel")
            assert desktop.snapshot(root) == before and target.read_bytes() == untouched
            print(
                "native23 WPF Custom 2/2 mixed owners, no pre-core sibling, checks 0 requests, "
                "synthetic echoes 2 independent + 1 mixed; earlier direct skipped, 0 fallback",
                flush=True,
            )
        finally:
            driver.app.close()


def closed_fixtures(evidence):
    from common import atomic, file_json, packed
    from test_inbound23 import Protection
    from test_workbench import snapshot
    import verify_windows as verify

    for native in (False, True):
        fx = Protection()
        try:
            fx.setUp()
            fx.entry_options = dict(tun=native)
            fx.build(dual=True)
            if native:
                # Test the Windows-only dependency without starting the core.
                invalid = file_json(fx.copies[fx.ah])
                tun = next(i for i in invalid["inbounds"] if i["tag"] == "tun")
                assert set(tun["settings"]["autoSystemWfpBlockLeak"]) == {"dns", "misconfigtun"}
                del tun["settings"]["dns"]
                result = subprocess.run(
                    [os.environ["P3_CORE"], "run", "-test", "-c", "stdin:"],
                    input=packed(invalid).encode(),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=45,
                )
                assert result.returncode == 23 and b"needs dns to be set" in result.stdout, result.returncode
                print(
                    "native23 Windows Xray -test with strict DNS passed; removing only DNS list rejected (23)",
                    flush=True,
                )
            fx.simulate()
            # File-only fixture with no listener. No adapter or live client is ever launched here.
            appfile = fx.root / "guiConfigs/guiNConfig.json"
            fx.app["TunModeItem"]["EnableTun"] = not native
            atomic(appfile, fx.app)
            before = snapshot(fx.root.parent)
            with patch.object(verify, "observe", side_effect=PermissionError):
                driver = desktop.Driver(fx.folder, evidence)
                app = driver.app
                try:
                    app.paint_home(fx.ah)
                    app.check.invoke()
                    driver.wait()
                    assert "开关与文件不一致" in app.report["inboundCheck"]["summary"]
                    assert app.codes[fx.ah] != "ready"
                    app.entry_link.invoke()
                    driver.wait()
                    assert driver.scope().entries.selection() == ("tun",)
                    driver.snap("win-reverse" if native else "win-mismatch")
                    driver.click("ok")
                    assert not fx.sampled and not fx.asked
                finally:
                    app.close()
            assert snapshot(fx.root.parent) == before
            if not native:
                continue
            # Original 5 guards unchanged. Process and echo results simulated on this page only.
            fx.app["TunModeItem"]["EnableTun"] = True
            atomic(appfile, fx.app)
            before = snapshot(fx.root.parent)
            driver = desktop.Driver(fx.folder, evidence)
            app = driver.app
            try:
                app.paint_home(fx.ah)
                driver.tab(3)
                app.pick.set(next(k for k, v in app.mode_choices.items() if v == fx.ah))
                app.change_target()
                driver.click("test")
                win = driver.scope()
                assert not win.state_info["rule_positions"] and len(win.state_info["protected"]) == 4
                driver.click("baseline")
                assert not fx.asked and len(fx.sampled) == 4 and win.accept.instate(["disabled"])
                assert not win.rule_btn.winfo_viewable()
                driver.snap("win-protected")
                win.rows.impact("HOME")
                driver.wait()
                assert driver.modal("exit_detail")
                driver.snap("win-reason")
                assert not fx.asked
            finally:
                app.close()
            assert snapshot(fx.root.parent) == before
            print(
                "native23 closed fixtures off/on and on/off mismatch; native 4 independent, "
                "0 mixed, no repair prompt, original files unchanged",
                flush=True,
            )
        finally:
            assert fx.doCleanups()
            gc.collect()


def mock_precore():
    """Exercise the production PowerShell predicate over synthetic process rows, never raw user commands."""
    import inbound_check
    import sources

    table = r"""
function Get-CimInstance($ClassName,$Filter) {
    if ($Filter -eq 'ProcessId=123') {return [pscustomobject]@{ProcessId=123;ExecutablePath='core';ParentProcessId=45;CreationDate=2}}
    if ($Filter -eq 'ProcessId=45') {return [pscustomobject]@{ProcessId=45;ExecutablePath='app';CreationDate=1}}
    if ($Filter -eq 'ParentProcessId=45') {
        return [pscustomobject]@{Name='sing-box.exe';ExecutablePath='mock';ProcessId=56;CreationDate=3;CommandLine=$env:SYNTHETIC}
    }
}
"""
    for number, (arguments, expected) in enumerate(
        (
            ("mock run -c configPre.json --disable-color", "seen"),
            ('mock run -c "D:\\Test Files\\configPre.json"', "seen"),
            ("mock run -c configPre.json.old", "none"),
            ("mock run -c config.json", "none"),
            ("", ""),
        ),
        1,
    ):
        answer = sources.windows_query(
            table + inbound_check.SIBLINGS,
            "离线前置进程判断",
            P3_PID="123",
            P3_CORE="core",
            P3_GUI="app",
            P3_PRE=r"D:\Test Files\configPre.json",
            SYNTHETIC=arguments,
        )
        assert answer == expected, ("mock_precore", number, expected, answer)
    print("native23 local PowerShell sibling predicate 5 synthetic cases passed", flush=True)


def main():
    assert not sys.flags.optimize and os.name == "nt" and os.environ["GITHUB_ACTIONS"] == "true"
    tmp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    trial = (tmp / "中文 双出口 P3D").resolve(strict=True)
    original = Path(os.environ["P3_CORE"]).resolve(strict=True).parents[2]
    assert trial.is_relative_to(tmp) and original.is_relative_to(tmp)
    assert not (original / "guiConfigs/guiNDB.db").exists()
    sys.path.insert(0, str(trial))
    import books
    import compose
    import nodes
    import policy
    import probes
    import publish
    import sources
    import verify_windows as verify
    from test_workbench import site

    evidence = tmp / "evidence23"
    evidence.mkdir(exist_ok=True)
    mock_precore()
    root = Path(tempfile.mkdtemp(dir=tmp)) / "双入口"
    shutil.copytree(original, root, ignore=shutil.ignore_patterns("guiConfigs", "binConfigs"))
    folder = root.parent / "只读诊断"
    _, target = official.fixtures(root, 0, "1", [site("business.example.org", "proxy")])
    loc = sources.location(root, root)
    with ExitStack() as reservation:
        port = port_pair(reservation)

    def settings(index, *, sniff=True, route=False):
        app = sources.app_settings(root)
        assert app["SystemProxyItem"]["SysProxyType"] == 2 and not app["TunModeItem"]["EnableTun"]
        app["IndexId"] = index
        app["Inbound"][0].update(
            LocalPort=port,
            SecondLocalPortEnabled=True,
            AllowLANConn=False,
            SniffingEnabled=sniff,
            RouteOnly=route,
            DestOverride=["http", "tls"],
        )
        official.write(root / "guiConfigs/guiNConfig.json", app)

    def check(live, pid):
        app = sources.app_settings(root)
        assert verify.observe(loc)["index"] == "1"
        assert [i["tag"] for i in live["inbounds"]] == ["socks", "socks2"]
        assert all(i["listen"] == "127.0.0.1" for i in live["inbounds"])
        assert compose.baseline(root, app)[0]["inbounds"] == live["inbounds"]
        for entry in live["inbounds"]:
            assert app["Inbound"][0]["SniffingEnabled"] is entry["sniffing"]["enabled"] is sniff
            assert app["Inbound"][0]["RouteOnly"] is entry["sniffing"]["routeOnly"] is route
        print(
            "native23 WPF 7.25.6 native no-TUN, both inbounds matched, sniffing",
            sniff,
            "routeOnly",
            route,
            flush=True,
        )

    # Independently load saved choices in the official WPF instance. The last run
    # supplies the ordinary two-listener input for the Custom copy.
    for sniff, route in ((False, False), (True, True), (True, False)):
        settings("1", sniff=sniff, route=route)
        official.run(root, port, check)
    app = sources.app_settings(root)
    project = policy.project()
    project.update(
        location=loc,
        rules=[
            site(probes.LEGACY["HOME"], "direct"),
            site(probes.LEGACY["LC"], "LC"),
            site(probes.LEGACY["HOME"], "HOME"),
            site("business.example.org", "HOME"),
        ],
    )
    for key, row in sources.profiles(root, ["1", "2"]).items():
        node = nodes.candidate(
            nodes.from_profile(row, app), "LC" if key == "1" else "HOME", "合成入口 " + key, key
        )
        nodes.put(project, node, confirmed=True)
    (mid,) = policy.presets(project)
    project["modes"][mid]["name"] = "智能 VLESS"
    project = books.upgrade(project, folder)
    assert publish.save(project, folder)["published"]
    config = publish.current(folder)[0] / "import" / (mid + ".json")
    shutil.copyfile(config, target)
    assert (
        json.loads(target.read_bytes())["inbounds"]
        == json.loads(sources.live_path(root).read_bytes())["inbounds"]
    )
    publish.enroll_many(folder, {mid: "7"}, True)
    settings("7")
    official.run(root, port, lambda live, pid: observations(root, folder, mid, target, evidence))
    gc.collect()
    closed_fixtures(evidence)


if __name__ == "__main__":
    main()
