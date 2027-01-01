"""#36 stock Windows desktop and real HY2. Only a fresh hosted fixture, never launch a TUN file."""

from contextlib import ExitStack, contextmanager
from copy import deepcopy
import gc
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import desktop
import hy36
import independent
import interaction
import official
import sniff23
import switch32


def operation(pid, action):
    assert action in ("Reload", "TrayExit")
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    # Use exactly the WPF command, not OS changes or calls to the app's internal services.
    result = subprocess.run(
        [str(shell), "-NoProfile", "-STA", "-NonInteractive", "-File", str(HERE / "clipboard.ps1"),
         "-AppId", str(pid), "-Activate", switch32.LABELS[1], "-Operation", action],
        capture_output=True, timeout=42,
    )
    rc = result.returncode
    if action == "TrayExit":
        cause = {0: "menu-exit", 3: "no-shell-tray", 4: "no-unique-visible-icon",
                 5: "icon-not-at-point", 6: "menu-not-found"}.get(rc)
        if cause:
            diagnostic = re.search(rb"tray-state (\d+ \d+ \d+ -?\d+)", result.stdout)
            if diagnostic:
                return cause + " " + diagnostic[1].decode("ascii")
            return cause
    lines = re.findall(r"clipboard\.ps1:(\d+)", result.stderr.decode(errors="ignore"))
    assert rc == 0, (action, "WPF operation unavailable", rc, lines)
    return True


@contextmanager
def screen(folder, mid, out):
    ui = desktop.Driver(folder, out)
    try:
        ui.tab(0)
        ui.app.paint_home(mid)
        ui.wait()
        yield ui
    finally:
        ui.app.close()
        del ui
        gc.collect()


def open_verification(ui, mid):
    ui.tab(3)
    app = ui.app
    app.pick.set(next(k for k, value in app.mode_choices.items() if value == mid))
    app.change_target()
    app.network()
    ui.wait()
    assert ui.modal("network")
    return ui.scope()


def verify_switch(folder, mid, out):
    import publish
    import verify_windows as verify
    from common import Refused

    with screen(folder, mid, out) as ui:
        ui.click("check")
        assert ui.app.codes[mid] == "ready"
        assert not ui.app.switch_status["label"]
        ui.snap("01-hy2-home")
        ui.click("mode_info")
        ui.click("audit_pair")
        assert ui.modal("pair_check") and len(ui.scope().result["pair"]) == 1
        assert ui.scope().result["machine"]["record"], ui.scope().result["machine"]["problem"]
        ui.snap("02-unpaired")
        ui.click("remember_plain")
        assert "已记录" in ui.scope().result["machine"]["delta"]
        ui.click("repeat_audit")
        assert "未见变化" in ui.scope().result["machine"]["delta"]
        ui.snap("03-baseline")
        ui.click("ok")
        open_verification(ui, mid)
        with patch.object(verify, "reference", side_effect=AssertionError("second traffic core")) as second:
            ui.click("baseline")
            assert "单核心" in ui.scope().detail.get(), ui.scope().detail.get()
            second.assert_not_called()
        ui.snap("04-sampling-stopped")
        ui.click("cancel")
    assert len(publish.managed(folder)) == 3
    with patch.object(verify, "query", side_effect=AssertionError("public endpoint")):
        try:
            verify.establish(folder, mid)
        except Refused as e:
            assert "单核心" in str(e)
        else:
            raise AssertionError("unexpected baseline")


@contextmanager
def unavailable_copy(path):
    """Make just this disposable Custom temporarily unreadable, with no ACL or data change."""
    import ctypes as ct
    from ctypes import wintypes as wt

    path = path.resolve(strict=True)
    base = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    assert path.is_relative_to(base) and path.parent.name == "guiConfigs"
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wt.HANDLE
    kernel.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID,
                                   wt.DWORD, wt.DWORD, wt.HANDLE]
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    # GENERIC_READ, share nothing, OPEN_EXISTING. CloseHandle restores access.
    handle = kernel.CreateFileW(str(path), 0x80000000, 0, None, 3, 0, None)
    assert handle not in (None, wt.HANDLE(-1).value)
    try:
        try:
            path.read_bytes()
        except PermissionError as e:
            # The Python CRT open can expose EACCES without the underlying Win32 code.
            assert e.errno == 13 and getattr(e, "winerror", None) in (None, 32)
        else:
            raise AssertionError("expected a sharing violation")
        yield
    finally:
        assert kernel.CloseHandle(handle)


def failed_reload(lab, folder, mid, pid, out, current, loc, check, result):
    import publish
    import sources
    import verify_windows as verify

    # Stock WPF removes its old runtime file before copying the newly saved version.
    # A failed copy should leave the old process alive but no trustworthy runtime.
    runtime = sources.live_path(Path(loc["data"]))
    src = publish.bound_file(folder, mid)
    before = src.read_bytes()
    assert runtime.is_file() and runtime.read_bytes() != before
    with unavailable_copy(src):
        operation(pid, "Reload")
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline and runtime.exists():
            time.sleep(0.1)
        assert not runtime.exists(), "the WPF overwrite was not observed"
        lab.check_client("reload-copy-denied")
    assert src.read_bytes() == before and not runtime.exists()
    for port in lab.ports:
        assert verify.owner(port, loc["core"])[1:] == (current["pid"], current["stamp"])
    check()
    state = verify.inspect_mode(folder, mid)
    assert not state["runtime"] and state["code"] != "ready"
    card = switch32.card(folder, mid, out, "09-reload-denied", "blocked")
    assert not card["canEnter"] and not card["machine"]["record"] and "运行文件" in card["next"]
    result["failedReload"] = dict(sourceShareDenied=True, oldBothPorts=True, oldStreamStillAlive=True,
                                   liveFileAbsent=True, blocked=True, newApplicationRequests=0)
    print("stock36 denied WPF copy: old stream still alive, new checks blocked", flush=True)


def compare_saved(lab, folder, mid, child, pid, out, result):
    """Change exactly one site. Check a held stream, old file, reload and new stream separately."""
    import editor
    import publish
    import sources
    import verify_windows as verify

    _, project, _ = publish.current(folder)
    loc = project["location"]
    config = sources.live_path(Path(loc["data"]))
    snapshot = {k: publish.bound_file(folder, k).read_bytes() for k in project["modes"]}
    bindings = {k: v["id"] for k, v in publish.managed(folder).items()}
    gaps = []
    for n, dest in enumerate(("US", "JP")):
        current = show_loaded(lab, folder, mid)
        with ExitStack() as held, switch32.handle(current) as gap:
            check = held.enter_context(lab.old_stream()) if n == 0 else None
            draft = editor.Draft(folder)
            view = deepcopy(draft.p)
            target = view["rules"][1]
            assert target["domain"] == ["full:a.example.org"]
            editor.edit_rule(view, dict(target, outboundTag=lab.tags[dest]), rid=view["rule_ids"][1])
            draft.change(view)
            plan = draft.plan()
            assert mid in plan["eligible"] and child in plan["changed"]
            saved = draft.publish(plan, [mid], True)
            assert saved["updated"] == [mid]
            for key in snapshot:
                if key != mid:
                    assert publish.bound_file(folder, key).read_bytes() == snapshot[key]
            assert verify.inspect_mode(folder, mid)["code"] == "reload"
            if check:
                check()
                assert config.read_bytes() == snapshot[mid]
                assert publish.scan(folder)[child]["status"] == "outdated"
                with screen(folder, mid, out) as ui:
                    ui.click("check")
                    ui.snap("06-pending")
                    ui.click("mode_info")
                    ui.click("audit_pair")
                    assert not ui.scope().result["canEnter"]
                    ui.snap("07-stale")
                    ui.click("ok")
                failed_reload(lab, folder, mid, pid, out, current, loc, check, result)
            # No active GUI writes by the workbench. Reload only the isolated ordinary copy.
            assert not sources.app_settings(Path(loc["data"]))["TunModeItem"]["EnableTun"]
            operation(pid, "Reload")
            now = independent.observe(folder, mid)
            gaps.append(gap(now))
            show_loaded(lab, folder, mid)
            lab.check_client("reload-" + str(n + 1))
            if check:
                check(True)
            lab.request("new-after-reload-" + str(n + 1), dest, hy36.HOSTS[0])
        assert {k: v["id"] for k, v in publish.managed(folder).items()} == bindings
    assert all(publish.bound_file(folder, k).read_bytes() == raw for k, raw in snapshot.items())
    assert all(row["status"] == "bound" for row in publish.scan(folder).values())
    result["reload"] = dict(changedSite=["JP", "US", "JP"], oldExitBeforeNewMs=gaps,
                            ordinaryRestored=True, untouchedOthers=True, bindingsKept=True)


def show_loaded(lab, folder, mid):
    import native_tun
    import publish
    import single_core
    import sources
    import verify_windows as verify
    from common import file_json

    loc = publish.current(folder)[1]["location"]
    root = Path(loc["data"])
    path = sources.live_path(root)
    cfg = file_json(path)
    print("stock36 checking actual file, GUI and single process", flush=True)
    lab.assert_ordinary(cfg)
    assert not native_tun.kind(cfg)
    app = sources.app_settings(root)
    assert not app["TunModeItem"]["EnableTun"] and app["SystemProxyItem"]["SysProxyType"] == 2
    assert app["CheckUpdateItem"]["SelectedCoreTypes"] == []
    assert native_tun.families().device is False
    seen = verify.running(folder, mid)
    single_core.require_instance(loc, cfg, seen)
    assert publish.bound_file(folder, mid).read_bytes() == path.read_bytes()
    return seen


def idle_checks(loc, folder, mid, out):
    """Exercise genuine Toolhelp, job, TCP ownership and cleanup. No HTTPS query is permitted."""
    import publish
    import sampling
    import single_core
    import verify_windows as verify
    from common import file_json

    single_core.sampling_guard(loc)
    cfg = file_json(publish.bound_file(folder, mid))
    samples = []
    for action in ("success", "cancel"):
        cancel = threading.Event()
        active = []
        identities = set()
        stations = set()

        def local_only(host, port, domain, auth):
            seen = verify.listener(port, loc["core"], 1)
            assert host == "127.0.0.1" and len(auth) and seen[0] == host and not single_core.stopped(loc)
            active.append(port)
            identities.add(seen[1:])
            stations.add(domain)
            if action == "cancel":
                cancel.set()
                limit = time.monotonic() + 6
                while time.monotonic() < limit and not single_core.stopped(loc):
                    time.sleep(0.05)
                assert single_core.stopped(loc), "cleanup did not finish during the request"
            return IPv4Address("192.0.2.56") + len(active)

        with patch.object(verify, "query", side_effect=local_only):
            if action == "success":
                # Repeat the same action as in the live-client rejection. Use the real
                # UI -> inspect_mode -> establish -> guarded reference path for every exit.
                with screen(folder, mid, out) as ui:
                    panel = open_verification(ui, mid)
                    assert not panel.start_btn.instate(["disabled"]), "sample after exit unavailable"
                    ui.click("baseline")
                    reference = ui.app.reference
                    assert reference is not None, "cannot establish after client exit"
                    assert set(reference.values) == set(panel.targets)
                    assert set(reference.values.values()) == {
                        IPv4Address("192.0.2.56") + i for i in range(1, 4)
                    }
                    assert panel.accept.instate(["disabled"]), "comparison requires a live ordinary client"
                    ui.click("cancel")
            else:
                try:
                    verify.reference(loc, cfg, "LC", cancel=cancel)
                except sampling.Interrupted:
                    assert cancel.is_set()
                else:
                    raise AssertionError("cancellation not observed")
        assert len(active) == len(identities) == len(stations) == (3 if action == "success" else 1)
        assert not any(port in active for _, port, _ in verify.rows())
        single_core.sampling_guard(loc)
        samples.append(dict(action=action, coreReaped=True, portReleased=True, publicRequests=0,
                            distinctCores=len(identities), fromPanel=action == "success"))
    # Terminate the sampling *parent* after the Windows listener is confirmed. No cleanup
    # handlers run. Only the kill-on-close job can reap the already configured child.
    proc = subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", str(HERE / "win36.py"), "interrupt-sample", mid],
        env=dict(os.environ, P3_TEST_PROJECT=str(folder)),
        capture_output=True, timeout=40,
    )
    assert proc.returncode == 36 and proc.stdout.strip().isdigit(), ("sample interruption", proc.returncode)
    port = int(proc.stdout.strip())
    end = time.monotonic() + 6
    while time.monotonic() < end and not single_core.stopped(loc):
        time.sleep(0.05)
    single_core.sampling_guard(loc)
    assert not any(p == port for _, p, _ in verify.rows())
    samples.append(dict(action="parent-abrupt-exit", coreReaped=True, portReleased=True, publicRequests=0))
    return samples


def interrupt_sample(base, mid):
    import publish
    import verify_windows as verify
    from common import file_json

    folder = Path(os.environ["P3_TEST_PROJECT"]).resolve(strict=True)
    assert folder.is_relative_to(base) and folder.name == "单核心"
    loc = publish.current(folder)[1]["location"]
    assert Path(loc["core"]).resolve(strict=True).is_relative_to(base)
    cfg = file_json(publish.bound_file(folder, mid))

    def terminate_parent(host, port, *args):
        assert verify.owner(port, loc["core"])[0] == host == "127.0.0.1"
        print(port, flush=True)
        os._exit(36)

    with patch.object(verify, "query", side_effect=terminate_parent):
        verify.reference(loc, cfg, "LC")
    raise AssertionError("interruption not reached")


def completed_exits(root):
    # Count only the stock completion marker in this previously empty portable root.
    # It follows CoreStop in AppManager.AppExitAsync, and never occurs on test cleanup.
    return sum(path.read_bytes().count(b"AppExitAsync End") for path in (root / "guiLogs").glob("*.txt"))


def system_delta(pre):
    import network_state

    end = network_state.read()
    assert end and end["clients"] == end["cores"] == end["other"] == 0
    assert end["devices"] == 0 and end["protection"] and end["coverage"] == pre["coverage"]
    changed = [k for k in pre["compare"] if pre["compare"][k] != end["compare"][k]]
    print("fixed36 post-close changed system groups", changed, flush=True)
    return changed


def wpf(root, port, lab, out, result):
    import books
    import native_tun
    import network_state
    import publish
    import single_core
    import sources
    import verify_windows as verify

    folder = root.parent / "单核心"
    loc = sources.location(root, root)
    native_tun.verify_build(loc)
    assert single_core.stopped(loc)
    pre = network_state.read()
    assert pre and not any(pre[k] for k in ("devices", "clients", "cores", "other"))
    assert pre["protection"]
    result.update(before="no TUN or client", protectionServices=True, guiTun=False, deviceTest=False)
    def quiet_phase(phase):
        # An absent explicit proxy is not a failed HY2 route and is never retried directly by A.
        assert not any(p in (port, port + 1) for _, p, _ in verify.rows())
        lab.receipts.append(dict(case=phase, observed="no-mixed-not-sent", client="A"))
        lab.request(phase, "outside4", hy36.LOCAL, site=hy36.HOSTS[0], tls=True, index=None)
        lab.windows_proxy(phase)

    assert completed_exits(root) == 0
    quiet_phase("before")

    def ready(live, pid):
        assert len(live["inbounds"]) == 2 and not native_tun.kind(live)
        baseline = desktop.snapshot(root)
        p = books.upgrade(lab.project(loc), folder)
        next(iter(p["rule_sets"].values()))["name"] = "日常"
        assert publish.save(p, folder)["published"]
        records = {m: independent.manual_import(folder, root, m, pid) for m in lab.ids}
        publish.enroll_many(folder, records, True)
        assert desktop.snapshot(root) == baseline
        mid = lab.ids[1]
        with switch32.handle(verify.observe(loc)) as gap:
            independent.activate(pid, switch32.LABELS[1])
            current = independent.observe(folder, mid)
            result["initialGapMs"] = gap(current)
        show_loaded(lab, folder, mid)
        print("stock36 fixed WPF HY2 active with two same-instance mixed entries", flush=True)
        # Take real protocol receipts on the exact unmodified client file before making any pair.
        lab.check_client("initial")
        lab.web_matrix()
        lab.windows_proxy("ordinary")
        verify_switch(folder, mid, out)
        print("stock36 unpaired sampling denied before spawn", flush=True)
        child = switch32.new_pair(root, folder, mid, pid)
        assert show_loaded(lab, folder, mid) == current
        with patch.object(verify, "reference", side_effect=AssertionError("second traffic core")):
            try:
                verify.establish(folder, mid)
            except verify.Gate as e:
                assert "单核心" in str(e)
            else:
                raise AssertionError("paired active client should block")
        card = switch32.card(folder, child, out, "05-paired", "ordinary")
        assert card["ports"] == "2 / 2 同一进程" and not card["machine"]["problem"]
        result.update(activeSampleRefused=["unpaired", "paired"], activeMixedOwners=2)
        lab.check_client("post-import")
        compare_saved(lab, folder, mid, child, pid, out, result)
        assert desktop.snapshot(root)[:2] == baseline[:2]
        show_loaded(lab, folder, mid)
        result["trayStatus"] = operation(pid, "TrayExit")
        result["trayExit"] = result["trayStatus"] == "menu-exit"
        print("stock36 stock tray status", result["trayStatus"], flush=True)
        print("stock36 tray Exit confirmed", result["trayExit"], flush=True)

    official.run(root, port, ready)
    mid = lab.ids[1]
    assert single_core.stopped(loc)
    result["afterFirstExit"] = system_delta(pre)
    result["cleanExitCount"] = [completed_exits(root)]
    quiet_phase("after-tray-exit" if result["trayExit"] else "after-cleanup")
    result["samples"] = idle_checks(loc, folder, mid, out)
    print("stock36 three Windows sample lifetimes complete after client exit", flush=True)

    def restored(live, pid):
        assert not native_tun.kind(live)
        show_loaded(lab, folder, mid)
        lab.check_client("reopen")
        lab.request("after-reopen", "JP", hy36.HOSTS[0])
        with screen(folder, mid, out) as ui:
            ui.click("check")
            assert ui.app.codes[mid] == "ready"
            ui.snap("08-ordinary-reopened")
        # official.run owns and stops this exact synthetic process tree upon returning.
        result["reopen"] = "same ordinary fixed profile loaded"

    official.run(root, port, restored)
    result["afterForcedExit"] = system_delta(pre)
    result["cleanExitCount"].append(completed_exits(root))
    assert result["cleanExitCount"][0] == result["cleanExitCount"][1]
    quiet_phase("after-interruption")
    single_core.sampling_guard(loc)
    assert not any(p in (port, port + 1) for _, p, _ in verify.rows())
    assert not sources.app_settings(root)["TunModeItem"]["EnableTun"]
    assert sources.app_settings(root)["SystemProxyItem"]["SysProxyType"] == 2
    print("stock36 forced interruption: client gone, ports released, ordinary only", flush=True)

    def after_interruption(live, pid):
        assert not native_tun.kind(live)
        show_loaded(lab, folder, mid)
        lab.check_client("recovery")
        lab.request("recovered-after-interruption", "JP", hy36.HOSTS[0])
        assert all(row["status"] == "bound" for row in publish.scan(folder).values())
        result["recoveredOrdinary"] = True
        result["recoveryExit"] = operation(pid, "TrayExit")
        print("stock36 restarted after interruption", result["recoveryExit"], flush=True)

    official.run(root, port, after_interruption)
    result["afterRecoveryExit"] = system_delta(pre)
    result["cleanExitCount"].append(completed_exits(root))
    print("stock36 client shutdown completions", result["cleanExitCount"], flush=True)
    assert not result["afterRecoveryExit"]
    quiet_phase("after-recovery-exit" if result["recoveryExit"] == "menu-exit" else "after-recovery-cleanup")
    single_core.sampling_guard(loc)


def cards(out):
    """Actual Windows dialogs with synthetic file, switch, adapter and process inputs, no activation."""
    import native_tun
    import network_state
    import test_network36
    import test_save30
    import verify_windows as verify

    for state in ("three", "bound"):
        x, child = test_save30.setup(state, "baseline")
        try:
            with patch.object(network_state, "read", return_value=test_network36.table()) as read:
                x.app["TunModeItem"]["EnableTun"] = True
                x.activate(x.hy)
                with patch.object(verify, "owner", return_value=x.seen.return_value), screen(
                    x.folder, x.hy, out
                ) as ui:
                    ui.click("check")
                    assert "未接管" in ui.app.tracked
                    ui.snap("fixture-" + state + "-home")
                    ui.click("mode_info")
                    ui.click("audit_pair")
                    assert ui.scope().result["canEnter"] == bool(child)
                    ui.snap("fixture-" + state + "-middle")
                    ui.click("ok")
                if not child:
                    continue
                x.app["TunModeItem"]["EnableTun"] = False
                x.activate(child)
                x.family.return_value = native_tun.Families(True, True, False, True)
                read.return_value = test_network36.table(devices=1, up=1, prefixes=["0.0.0.0/0"])
                switch32.card(x.folder, child, out, "fixture-off-native", "blocked")
                x.app["TunModeItem"]["EnableTun"] = True
                x.activate(child)
                read.return_value = test_network36.table(devices=1, up=1, prefixes=["192.0.2.0/24"])
                partial = switch32.card(x.folder, child, out, "fixture-partial", "native")
                assert "IPv4" in partial["machine"]["problem"]
                x.app["TunModeItem"]["EnableTun"] = False
                x.activate(x.hy)
                x.family.return_value = native_tun.Families(True, True, False, False)
                x.seen.side_effect = PermissionError()
                read.return_value = None
                switch32.card(x.folder, x.hy, out, "fixture-permission", "blocked")
        finally:
            x.doCleanups()


def main():
    assert os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted" and sys.flags.isolated and __debug__
    base = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    trial = (base / "中文 双出口 P3D").resolve(strict=True)
    assert trial.is_relative_to(base) and Path(os.environ["P3_HYSTERIA"]).resolve().is_relative_to(base)
    sys.path.insert(0, str(trial))
    import ctypes as ct
    import native_tun
    import sources

    if sys.argv[1:2] == ["interrupt-sample"]:
        return interrupt_sample(base, sys.argv[2])
    out = base / "fixed36"
    out.mkdir(exist_ok=False)
    baseline = native_tun.families()
    assert baseline.device is False and not baseline.competing
    cards(out)
    root, _, files = interaction.prepare(base)
    assert root.resolve().is_relative_to(base) and not files
    app = sources.app_settings(root)
    assert app["SystemProxyItem"]["SysProxyType"] == 2 and not app["TunModeItem"]["EnableTun"]
    with ExitStack() as stack:
        lab = hy36.Fixed(stack)
        with ExitStack() as reserve:
            port = sniff23.port_pair(reserve)
        # TaskManager checks for selected core updates one minute after startup.
        # Even these must not be sent to a synthetic route or a public service.
        app["CheckUpdateItem"] = dict(UpdateViaProxy=True, SelectedCoreTypes=[])
        app["TunModeItem"].update(EnableLegacyProtect=False, StrictRoute=True, AutoRoute=True,
                                  Mtu=1400, EnableIPv6Address=False)
        app["Inbound"][0].update(LocalPort=port, SecondLocalPortEnabled=True, AllowLANConn=False,
                                 SniffingEnabled=True, RouteOnly=True, DestOverride=["http", "tls"])
        assert app["SpeedTestItem"]["SpeedPingTestUrl"] == "https://127.0.0.1/"
        official.write(root / "guiConfigs/guiNConfig.json", app)
        result = dict(osBuild=sys.getwindowsversion().build, synthetic=True, receipts=lab.receipts,
                      administrator=bool(ct.WinDLL("shell32").IsUserAnAdmin()))
        try:
            wpf(root, port, lab, out, result)
            assert native_tun.families() == baseline
            # A scoped forced cleanup can protect the fixture, but cannot pass normal shutdown.
            assert result["trayExit"] and result["recoveryExit"] == "menu-exit", "stock Exit unavailable"
            assert result["cleanExitCount"] == [1, 1, 2], "stock CoreStop completion not confirmed"
            assert not result["afterFirstExit"] and not result["afterForcedExit"]
            result["finished"] = True
        finally:
            # Only explicit, synthetic receipt fields. No identities, credentials, paths or raw queries.
            (out / "windows.json").write_text(json.dumps(result, indent=2) + "\n", encoding="ascii")


if __name__ == "__main__":
    main()
