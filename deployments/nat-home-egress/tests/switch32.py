"""Windows-only WPF life cycle, explicit loopback and switch card. Never activate the TUN file."""

import ctypes as ct
import gc
import json
import os
import select
import socket
import sys
from contextlib import ExitStack, contextmanager
from pathlib import Path

# In isolated mode, allow only the adjacent test drivers before adding the verified ZIP.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import desktop
import independent
import interaction
import official
import sniff23
from stage2 import LOCAL, address, listen, read

LABELS = (independent.AV, "智能｜固定 HY2", "智能｜跳跃 HY2")


def rules():
    from test_workbench import site

    return [
        dict(enabled=True, network="udp", port="443", outboundTag="block"),
        site("reject.invalid", "block"),
        dict(enabled=True, ip=["127.0.0.1/32", "::1/128"], outboundTag="direct"),
        site("ordinary.example", "LC"),
        site("other.example", "HOME"),
        dict(enabled=True, network="tcp,udp", port="1-65535", outboundTag="block"),
    ]


def receive(port, payload, expected):
    """An accepted SOCKS request alone never counts as arrival."""
    with ExitStack() as stack:
        sink = listen(stack)
        with socket.create_connection((LOCAL, port), timeout=5) as client:
            client.sendall(b"\x05\x01\x00")
            assert read(client, 2) == b"\x05\x00"
            client.sendall(b"\x05\x01\x00" + address(LOCAL, sink.getsockname()[1]))
            assert read(client, 3) == b"\x05\x00\x00"
            sniff23.decode(lambda n: read(client, n))
            client.sendall(payload)
            ready = select.select([sink], [], [], 5 if expected else 0.8)[0]
            assert bool(ready) == expected, ("unexpected receiver", expected)
            if ready:
                peer, source = sink.accept()
                with peer:
                    peer.settimeout(4)
                    assert source[0] == LOCAL and read(peer, len(payload)) == payload
                    peer.sendall(b"received")
                    assert read(client, 8) == b"received"
            return "received" if ready else "no arrival"


def probes(port):
    return {
        "noSniIPv4": receive(port, sniff23.hello(None), True),
        "visibleSniBlock": receive(port, sniff23.hello("reject.invalid"), False),
        "hostBlock": receive(
            port, b"GET / HTTP/1.1\r\nHost: reject.invalid\r\n\r\n", False
        ),
        "noHostIPv4": receive(port, b"GET / HTTP/1.0\r\n\r\n", True),
    }


@contextmanager
def handle(seen):
    """Pin the old kernel object before the WPF action. No kill or write access."""
    k = ct.WinDLL("kernel32", use_last_error=True)
    dword, ptr, u64 = ct.c_uint32, ct.c_void_p, ct.c_uint64
    k.OpenProcess.argtypes = [dword, ct.c_int, dword]
    k.OpenProcess.restype = ptr
    k.GetProcessTimes.argtypes = [ptr] + [ct.POINTER(u64)] * 4
    k.CloseHandle.argtypes = [ptr]
    k.WaitForSingleObject.argtypes = [ptr, dword]
    h = k.OpenProcess(0x101000, False, seen["pid"])
    assert h

    def times():
        fields = [u64() for _ in range(4)]
        assert k.GetProcessTimes(h, *(ct.byref(f) for f in fields))
        assert fields[0].value == seen["stamp"]
        return fields[1].value

    try:
        assert times() == 0 and k.WaitForSingleObject(h, 0) == 258

        def gap(new):
            assert k.WaitForSingleObject(h, 2000) == 0
            ended = times()
            assert seen["stamp"] <= ended <= new["stamp"]
            return (new["stamp"] - ended) / 10000

        yield gap
    finally:
        assert k.CloseHandle(h)


def install(root, folder, pid):
    import books
    import nodes
    import policy
    import publish
    import sources

    baseline = desktop.snapshot(root)
    app = sources.app_settings(root)
    p = policy.project()
    p.update(location=sources.location(root, root), rules=rules())
    for key, row in sources.profiles(root, list("123456")).items():
        node = nodes.candidate(
            nodes.from_profile(row, app),
            "LC" if int(key) % 2 else "HOME",
            "样例 " + key,
            key,
        )
        nodes.put(p, node, confirmed=True)
    policy.presets(p)
    ids = [
        next(k for k, v in p["modes"].items() if v["name"] == s)
        for s in ("智能 VLESS", "智能 HY2", "智能 HY2-hop")
    ]
    for mid, name in zip(ids, LABELS, strict=True):
        p["modes"][mid]["name"] = name
    assert publish.save(books.upgrade(p, folder), folder)["published"]
    binds = {mid: independent.manual_import(folder, root, mid, pid) for mid in ids}
    assert desktop.snapshot(root) == baseline
    publish.enroll_many(folder, binds, True)
    return ids


def new_pair(root, folder, parent, pid):
    import editor
    import publish
    import variants

    before = desktop.snapshot(root)
    work, plan = variants.prepare(editor.Draft(folder), parent)
    child = plan["addition"]
    assert plan["changed"] == [child] and not plan["eligible"]
    work.publish(plan, [], True)
    # WPF creates a fresh GUID. The currently active ordinary entry is never edited.
    target = independent.manual_import(folder, root, child, pid)
    assert before == desktop.snapshot(root)
    publish.enroll(folder, child, target, True)
    records = publish.managed(folder)
    assert len(records) == len({r["id"] for r in records.values()}) == 4
    assert records[child]["id"] != before[-1]
    return child


def card(folder, mid, out, name, want):
    ui = desktop.Driver(folder, out)
    try:
        ui.app.paint_home(mid)
        ui.wait()
        ui.app.mode_details()
        ui.wait()
        ui.click("audit_pair")
        assert ui.modal("pair_check")
        data = ui.scope().result
        assert data["state"] == want, data["next"]
        ui.snap(name)
        ui.click("ok")
        return data
    finally:
        ui.app.close()
        del ui
        gc.collect()


def record(root, folder, pid, out):
    import inbound_check
    import native_tun
    import publish
    import single_core
    import sources
    import verify_windows
    from common import file_json

    loc = sources.location(root, root)
    native_tun.verify_build(loc)
    assert not single_core.stopped(loc)
    ordinary = desktop.snapshot(root)
    ids = install(root, folder, pid)
    previous = verify_windows.observe(loc)
    steps = []
    original = None
    for n, k in enumerate((0, 1, 2, 0)):
        assert desktop.snapshot(root)[:2] == ordinary[:2]
        mid = ids[k]
        assert not native_tun.kind(file_json(publish.bound_file(folder, mid)))
        with handle(previous) as gap:
            independent.activate(pid, LABELS[k])
            now = independent.observe(folder, mid)
            elapsed = gap(now)
        print("WPF switch", n, "old exit to new creation ms", elapsed, flush=True)
        path = sources.live_path(root)
        cfg = file_json(path)
        assert path.read_bytes() == publish.bound_file(folder, mid).read_bytes()
        if n == 0:
            original = path.read_bytes()
            child = new_pair(root, folder, mid, pid)
        elif n == 3:
            assert path.read_bytes() == original
        assert not sources.app_settings(root)["TunModeItem"]["EnableTun"]
        assert all(
            i["listen"] == LOCAL and i["protocol"] == "mixed" for i in cfg["inbounds"]
        )
        assert [i["tag"] for i in cfg["inbounds"]] == ["socks", "socks2"]
        assert all(i["sniffing"]["routeOnly"] for i in cfg["inbounds"])
        assert native_tun.families().device is False
        assert not native_tun.families().competing
        assert single_core.instance(loc, cfg, now) == (inbound_check.CLEAN, 2, 2)
        assert verify_windows.running(folder, mid) == now
        before = desktop.snapshot(root)
        proof = card(
            folder, child, out, "wpf-" + str(n), "ordinary" if k == 0 else "blocked"
        )
        assert desktop.snapshot(root) == before
        counts = {i["tag"]: probes(i["port"]) for i in cfg["inbounds"]}
        assert verify_windows.running(folder, mid) == now
        assert single_core.instance(loc, cfg, now) == (inbound_check.CLEAN, 2, 2)
        assert desktop.snapshot(root) == before
        steps.append(
            dict(
                selection=("VLESS", "HY2", "HY2-hop")[k],
                oldExitToNewCreationMs=elapsed,
                activeBytesMatch=True,
                pairedCheck=proof["state"],
                bothListenersSameInstance=True,
                sameParentOnlyMain=True,
                guiTun=False,
                nativeConfig=False,
                xrayTunSeen=False,
                explicitLoopback=counts,
            )
        )
        previous = now
    assert desktop.snapshot(root)[:2] == ordinary[:2]
    return steps


def synthetic(out):
    from test_save30 import setup, edit
    import editor
    import native_tun
    import inbound_check

    x, child = setup("bound", "baseline")
    try:
        x.app["TunModeItem"]["EnableTun"] = True
        x.activate(x.hy)
        card(x.folder, child, out, "switch-on-ordinary", "blocked")
        x.app["TunModeItem"]["EnableTun"] = False
        x.activate(child)
        card(x.folder, x.hy, out, "switch-off-native", "blocked")
        x.app["TunModeItem"]["EnableTun"] = True
        x.activate(child)
        x.family.return_value = native_tun.Families(True, True, False, True)
        card(x.folder, child, out, "native-file-fixture", "native")
        x.app["TunModeItem"]["EnableTun"] = False
        x.activate(x.hy)
        x.family.return_value = native_tun.Families(True, True, False, False)
        x.front.return_value = inbound_check.EXTRA
        card(x.folder, child, out, "extra-core", "blocked")
        x.front.return_value = inbound_check.CLEAN
        edit(x.d)
        x.d.publish(x.d.plan(), [x.hy], True)
        x.activate(x.hy)
        x.d = editor.Draft(x.folder)
        data = card(x.folder, child, out, "stale-copy", "blocked")
        assert "待写入" in data["next"]
    finally:
        x.doCleanups()


def main():
    assert (
        os.name == "nt"
        and os.environ.get("GITHUB_ACTIONS") == "true"
        and sys.flags.isolated
        and not sys.flags.optimize
    )
    base = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    trial = (base / "中文 双出口 P3D").resolve(strict=True)
    assert trial.is_relative_to(base)
    sys.path.insert(0, str(trial))
    import native_tun
    import single_core
    import sources

    out = base / "switch32"
    out.mkdir(exist_ok=False)
    root, _, files = interaction.prepare(base)
    assert root.resolve().is_relative_to(base) and not files
    loc = sources.location(root, root)
    before = native_tun.families()
    assert before.device is False and not before.competing
    app = sources.app_settings(root)
    assert (
        app["SystemProxyItem"]["SysProxyType"] == 2
        and not app["TunModeItem"]["EnableTun"]
    )
    with ExitStack() as reserve:
        port = sniff23.port_pair(reserve)
    app["TunModeItem"].update(
        EnableLegacyProtect=False,
        StrictRoute=True,
        AutoRoute=True,
        Mtu=1400,
        EnableIPv6Address=False,
    )
    app["Inbound"][0].update(
        LocalPort=port,
        SecondLocalPortEnabled=True,
        AllowLANConn=False,
        SniffingEnabled=True,
        RouteOnly=True,
        DestOverride=["http", "tls"],
    )
    official.write(root / "guiConfigs/guiNConfig.json", app)
    results = []

    def ready(live, pid):
        assert len(live["inbounds"]) == 2 and all(
            i["protocol"] == "mixed" for i in live["inbounds"]
        )
        results.extend(record(root, root.parent / "单核心", pid, out))

    official.run(root, port, ready)
    assert len(results) == 4
    assert native_tun.families() == before and single_core.stopped(loc)
    assert not sources.app_settings(root)["TunModeItem"]["EnableTun"]
    assert sources.app_settings(root)["SystemProxyItem"]["SysProxyType"] == 2
    with (out / "ordinary.json").open("x", encoding="ascii", newline="\n") as f:
        json.dump(results, f, indent=2)
        f.write("\n")
    print(
        "switch32 stock WPF returned to initial VLESS, 4 nonoverlap checks and 32 loopback observations; no TUN",
        flush=True,
    )
    synthetic(out)
    print("switch32 five additional synthetic cards only, no device", flush=True)


if __name__ == "__main__":
    main()
