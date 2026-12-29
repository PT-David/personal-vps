"""Issue 18, synthetic data only. Run in a clean GitHub Windows runner or under Xvfb.

Windows imports two Custom files with the pinned WPF app and observes each
selected record, executable, mixed listener and full runtime file. A separate
real Xray replays that file's routing with isolated SOCKS receivers. No request
to a website, production server, resolver or user profile is part of this test.
"""

import gc
import os
import select
import socket
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import desktop
import independent
import interaction
import official
import stage2

LOCAL = stage2.LOCAL
NAMES = {"daily": "日常 · 混合线路", "tcp": "TCP 备用 · 全 VLESS"}
DOMAINS = tuple(f"{c}.example.org" for c in "abcd")
MISSES = ("other.example.org", "sub.a.example.org")


def extra(project, tag, alias, port, app):
    """Create a fresh, entirely fictional standalone identity in memory."""
    import nodes
    import test_modes

    row = dict(test_modes.profile(1), Port=port)
    return nodes.put(project, nodes.candidate(nodes.from_profile(row, app), tag, alias), confirmed=True)


def build(root):
    import books
    import egress
    import nodes
    import policy
    import sources

    p = policy.project()
    p["location"] = sources.location(root, root)
    egress.rename(p, "HOME", "台湾家宽")
    jp, us = egress.add(p, "日本"), egress.add(p, "美国")
    app = sources.app_settings(root)
    rows = sources.profiles(root, list("12345"))

    def native(key, tag, alias):
        node = nodes.candidate(nodes.from_profile(rows[key], app), tag, alias, key)
        return nodes.put(p, node, confirmed=True)

    japan = extra(p, jp, "日本 VLESS", 32210, app)
    daily = {
        "LC": native("5", "LC", "莱卡云跳跃"),
        "HOME": native("4", "HOME", "台湾家宽固定"),
        jp: japan,
        us: native("3", us, "美国固定"),
    }
    backup = {
        "LC": native("1", "LC", "莱卡云 VLESS"),
        "HOME": native("2", "HOME", "台湾家宽 VLESS"),
        jp: japan,
        us: extra(p, us, "美国 VLESS", 32220, app),
    }
    p["rules"] = [
        stage2.rule(tag, domain=["full:" + host])
        for host, tag in zip(DOMAINS, ("HOME", "LC", jp, us), strict=True)
    ]
    project = books.upgrade(p, root.parent / "出口组合")
    (sid,) = project["rule_sets"]
    project["rule_sets"][sid]["name"] = "A"
    ids = dict(a=sid, jp=jp, us=us)
    for key, selected in (("daily", daily), ("tcp", backup)):
        ids[key] = policy.put_mode(project, NAMES[key], selected, rule_set=sid)
    return books.check(project), ids


def check_routes(cfg, cases, reject=None):
    """Preserve rule order, routing fields and first outbound; replace even direct with a sink."""
    import test_modes

    assert cfg["routing"]["domainStrategy"] == "AsIs"
    assert [i["tag"] for i in cfg["inbounds"]] == ["socks"]
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        log = Path(tmp) / "access.log"
        sinks = {}
        exits = []
        for outbound in cfg["outbounds"]:
            tag = outbound["tag"]
            if tag == "block":
                assert outbound["protocol"] == "blackhole"
                exits.append(outbound)
                continue
            sinks[tag] = stage2.listen(stack)
            server = dict(address=LOCAL, port=sinks[tag].getsockname()[1])
            exits.append(dict(tag=tag, protocol="socks", settings=dict(servers=[server])))
        assert "direct" in sinks
        entry = LOCAL, test_modes.free()
        confined = dict(
            routing=deepcopy(cfg["routing"]),
            inbounds=[
                dict(tag="socks", listen=LOCAL, port=entry[1], protocol="mixed", settings=dict(udp=True))
            ],
            outbounds=exits,
            log=dict(loglevel="warning", access=str(log)),
        )
        with test_modes.process(confined) as child, patch.object(stage2, "REFUSE", reject):
            for host, tag, _ in cases:
                assert child.poll() is None
                stage2.probe(entry, sinks, host, 443, "tcp", tag)
            assert not select.select(list(sinks.values()), [], [], 0.15)[0]
            assert child.poll() is None
        accepted = [r for r in log.read_text(encoding="utf8").splitlines() if " accepted " in r]
        assert len(accepted) == len(cases)
        for host, tag, number in cases:
            arrow = ">>" if number is None else "->"
            assert sum(f"tcp:{host}:443 [socks {arrow} {tag}]" in r for r in accepted) == 1


def dial(cfg, host, tag, kind):
    """Independently observe a transport's first bytes. Never complete a handshake."""
    import test_modes

    # No resolver or freedom outbound. Only the selected synthetic transport
    # is enabled. Substitute reserved loopback ports, including the hop list.
    with ExitStack() as stack:
        tcp = kind == "VLESS"
        sinks = [
            stage2.listen(stack, socket.SOCK_STREAM if tcp else socket.SOCK_DGRAM)
            for _ in range(4 if kind == "HY2-hop" else 1)
        ]
        ports = [s.getsockname()[1] for s in sinks]
        exits = []
        for outbound in cfg["outbounds"]:
            if outbound["tag"] != tag:
                exits.append(dict(protocol="blackhole", tag=outbound["tag"]))
                continue
            local = deepcopy(outbound)
            local["settings"].update(address=LOCAL, port=ports[0])
            if kind == "HY2-hop":
                (mask,) = local["streamSettings"]["finalmask"]["udp"]
                mask["settings"]["remotePorts"] = ",".join(map(str, ports))
            exits.append(local)
        port = test_modes.free()
        confined = dict(
            routing=deepcopy(cfg["routing"]),
            inbounds=[dict(tag="socks", listen=LOCAL, port=port, protocol="mixed")],
            outbounds=exits,
            log=dict(loglevel="warning"),
        )
        with test_modes.process(confined), socket.socket() as client:
            client.settimeout(5)
            client.connect((LOCAL, port))
            client.sendall(b"\x05\x01\x00")
            assert stage2.read(client, 2) == b"\x05\x00"
            client.sendall(b"\x05\x01\x00" + stage2.address(host, 443) + b"synthetic")
            ready = select.select(sinks, [], [], 5)[0]
            assert ready, "no connection attempt at the isolated fixture"
            if tcp:
                server, source = ready[0].accept()
                with server:
                    server.settimeout(4)
                    header = stage2.read(server, 6)
                    assert header[:2] == b"\x16\x03" and header[5] == 1, "expected TLS ClientHello"
            else:
                data, source = ready[0].recvfrom(4096)
                assert len(data) >= 1200 and data[0] & 0xC0 == 0xC0, "expected QUIC Initial"
            assert source[0] == LOCAL


def destinations(project, mid, cfg, cases, expected):
    """Independent expected values. Verify tag, first row, protocol, hopping and record."""
    import books
    import matcher
    from common import packed

    view = books.for_mode(project, mid)
    selected = project["modes"][mid]["selected"]
    assert selected.keys() == expected.keys()
    outs = {v["tag"]: v for v in cfg["outbounds"]}
    assert set(outs) == {*expected, "direct", "block"} and len(outs) == len(cfg["outbounds"])
    assert outs["direct"]["protocol"] == "freedom" and outs["block"]["protocol"] == "blackhole"
    assert all(r["outboundTag"] in outs for r in cfg["routing"]["rules"])
    assert cfg["outbounds"][0]["tag"] == view["default"]
    for tag, kind in expected.items():
        out = outs[tag]
        donor = project["nodes"][selected[tag]]
        assert donor["exit"] == tag and donor["kind"] == kind
        assert out["settings"] == donor["outbound"]["settings"]
        assert out["protocol"] == ("vless" if kind == "VLESS" else "hysteria")
        assert ("udphop" in packed(out)) == (kind == "HY2-hop")
        assert out["streamSettings"].get("finalmask") == donor["outbound"]["streamSettings"].get("finalmask")
    for host, tag, number in cases:
        result = matcher.analyze(view, host, port=443, net="tcp")
        assert (result.tag, result.number) == (tag, number)
        assert result.row_id == (view["rule_ids"][number - 1] if number else None)
    check_routes(cfg, cases)


def activate(pid, label):
    """Use only the WPF context menu in this CI fixture, never a direct database switch."""
    assert os.name == "nt" and os.environ["GITHUB_ACTIONS"] == "true" and label in NAMES.values()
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
    assert not result.returncode, "WPF Set as active failed for disposable profile"


def bind(root, folder, pid, files, ids):
    import publish

    mapping = {
        ids[key]: independent.manual_import(folder, root, ids[key], pid, None if pid else files[index])
        for index, key in enumerate(NAMES)
    }
    assert len(set(mapping.values())) == 2
    ui = desktop.Driver(folder, root.parent)
    try:
        ui.click("bind")
        ui.confirm("bind")
        assert all(record["status"] == "bound" for record in ui.app.scanned.values())
        assert {mid: rec["id"] for mid, rec in publish.managed(folder).items()} == mapping
    finally:
        ui.app.close()
    del ui
    gc.collect()
    print("multi18 two independent Custom files, no pre-SOCKS; both bound, workbench closed", flush=True)


def switch(root, folder, pid, ids, phase, order, default, fourth, previous=None):
    import compose
    import publish
    import sources
    from common import digest, file_json

    _, project, info = publish.current(folder)
    active = independent.protected(root)
    stable = independent.old_files(folder)
    generated = compose.generate(project)
    copies = {mid: publish.bound_file(folder, mid).read_bytes() for mid in generated}
    assert set(generated) == {ids["daily"], ids["tcp"]}
    assert all(m["rule_set"] == ids["a"] for m in project["modes"].values())
    cases = [
        (host, tag, i) for i, (host, tag) in enumerate(zip(DOMAINS, ("HOME", "LC", ids["jp"], fourth)), 1)
    ] + [(host, default, None) for host in MISSES]
    for key in order:
        mid = ids[key]
        cfg = file_json(publish.bound_file(folder, mid))
        if pid:
            activate(pid, NAMES[key])
            seen = independent.observe(folder, mid)
            assert seen["index"] == publish.managed(folder)[mid]["id"]
            identity = seen["pid"], seen["stamp"]
            assert previous != identity
            previous = identity
            loaded = file_json(sources.live_path(root))
            assert loaded == cfg and digest(loaded) == seen["file"] == info["files"][mid]
            cfg = loaded
        assert cfg == generated[mid]
        kinds = {"LC": "HY2-hop", "HOME": "HY2", ids["jp"]: "VLESS", fourth: "HY2"}
        if key == "tcp":
            kinds = {tag: "VLESS" for tag in kinds}
        destinations(project, mid, cfg, cases, kinds)
        assert stable == independent.old_files(folder)
        assert copies == {k: publish.bound_file(folder, k).read_bytes() for k in generated}
        independent.same_settings(active, independent.protected(root), "switch", native=bool(pid))
        print(
            "multi18",
            "WPF active+runtime+listener" if pid else "simulated import",
            phase,
            key,
            "6/6 exact/default targets, selected protocols and Xray loopback receivers passed",
            flush=True,
        )
    return previous


def update(root, folder, ids, fifth=False):
    import editor
    import egress
    import policy
    import sources

    before = desktop.snapshot(root)
    d = editor.Draft(folder)
    p = deepcopy(d.p)
    if fifth:
        app = sources.app_settings(root)
        new = egress.add(p, "美国二线")
        ids["next"] = new
        line = extra(p, new, "美国二线 VLESS", 32230, app)
        import nodes
        import test_modes

        row = dict(test_modes.profile(3), Port=32240)
        fixed = nodes.put(
            p, nodes.candidate(nodes.from_profile(row, app), new, "美国二线固定"), confirmed=True
        )
        editor.edit_rule(p, stage2.rule(new, domain=["full:" + DOMAINS[3]]), p["rule_ids"][3])
        for key, node in (("daily", fixed), ("tcp", line)):
            mid = ids[key]
            selected = dict(p["modes"][mid]["selected"])
            del selected[ids["us"]]
            selected[new] = node
            policy.put_mode(p, NAMES[key], selected, mid)
    else:
        p["default"] = ids["jp"]
    d.change(p)
    plan = d.plan()
    assert set(plan["changed"]) == {ids[key] for key in NAMES}
    d.publish(plan, plan["changed"], True)
    assert not d.dirty and desktop.snapshot(root) == before


def edge_cases(project, ids):
    """Other synthetic projections never enter the two native Custom records."""
    import books
    import compose
    import editor

    jp = ids["jp"]
    saved = deepcopy(project)
    mid = ids["tcp"]

    def run(tags, default, rows, cases, dns):
        view = deepcopy(books.for_mode(project, mid))
        view.update(default=default, rules=[], rule_ids=[], origins={})
        view["modes"] = {mid: view["modes"][mid]}
        selected = view["modes"][mid]["selected"]
        view["modes"][mid]["selected"] = {tag: selected[tag] for tag in tags}
        for row in rows:
            editor.edit_rule(view, row, index=len(view["rules"]))
        sample = books.from_view(project, ids["a"], view)
        cfg = compose.generate(sample)[mid]
        assert cfg["dns"]["tag"] == "dns-module"
        assert [
            r["outboundTag"] for r in cfg["routing"]["rules"] if r.get("inboundTag") == ["dns-module"]
        ] == [dns]
        destinations(sample, mid, cfg, cases, {tag: "VLESS" for tag in tags})
        return cfg

    a, b, c, _ = DOMAINS
    exact = stage2.rule(jp, domain=["full:" + c])
    suffix = stage2.rule("HOME", domain=["domain:example.org"])
    run(("HOME", jp), jp, [suffix, exact], [(c, "HOME", 1)], jp)
    run(("HOME", jp), jp, [exact, suffix], [(c, jp, 1)], jp)
    print("multi18 no LC: DNS control via explicit Japan proxy; suffix-first and exact-first passed")
    direct = stage2.rule("direct", domain=["full:" + c])
    run(
        ("LC", "HOME"),
        "LC",
        [stage2.rule("HOME", domain=["full:" + a]), stage2.rule("LC", domain=["full:" + b]), direct],
        [(a, "HOME", 1), (b, "LC", 2), (c, "direct", 3), (MISSES[0], "LC", None)],
        "LC",
    )
    print("multi18 legacy two proxies and distinct direct action: all 4 local receivers/targets passed")
    cfg = run(("LC", "HOME", jp), "LC", [exact, direct, suffix], [(c, jp, 1)], "LC")
    check_routes(cfg, [(c, jp, 1)], reject=c)
    print("multi18 Japan refused C: disconnect observed; no direct, default or later-rule receiver")
    baseline = compose.generate(saved)
    for host, tag, kind in [(a, "HOME", "HY2"), (b, "LC", "HY2-hop"), (c, jp, "VLESS")]:
        dial(baseline[ids["daily"]], host, tag, kind)
    dial(baseline[mid], a, "HOME", "VLESS")
    print("multi18 four isolated connection starts: fixed/hopping QUIC, REALITY TLS, HOME switched to TLS")
    assert saved == project


def run(root, files, pid):
    import publish

    folder = root.parent / "出口组合"
    protected = independent.protected(root)
    assert not protected["TunModeItem"]["EnableTun"]
    original = desktop.snapshot(root)
    project, ids = build(root)
    assert publish.save(project, folder)["published"]
    bind(root, folder, pid, files, ids)
    assert desktop.snapshot(root) == original
    edge_cases(project, ids)
    last = switch(root, folder, pid, ids, "LC-default", ("daily", "tcp", "daily"), "LC", ids["us"])
    update(root, folder, ids)
    last = switch(root, folder, pid, ids, "JP-default", ("tcp", "daily"), ids["jp"], ids["us"], last)
    update(root, folder, ids, fifth=True)
    switch(root, folder, pid, ids, "fifth", ("tcp", "daily"), ids["jp"], ids["next"], last)
    assert desktop.snapshot(root)[:2] == original[:2]
    independent.same_settings(protected, independent.protected(root), "complete", native=bool(pid))
    print("multi18 50 routing requests; stable six source profiles, native routing, proxy/TUN/DNS settings")
    print(
        "multi18 loopback routing plus initial TLS/QUIC packets only; no successful upstream handshakes or public checks"
    )


def main(exercise=run):
    assert not sys.flags.optimize
    core = Path(os.environ["P3_CORE"]).resolve(strict=True)
    if os.name == "nt":
        assert os.environ["GITHUB_ACTIONS"] == "true"
        tmp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
        trial = (tmp / "中文 双出口 P3D").resolve(strict=True)
        assert trial.is_relative_to(tmp) and core.is_relative_to(tmp)
        sys.path.insert(0, str(trial))
        tempfile.tempdir = str(tmp)
        root, port, files = interaction.prepare(tmp)
        official.run(root, port, lambda live, pid: exercise(root, files, pid))
    else:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v2rayN 测试"
            root.mkdir()
            (root / "v2rayN.exe").touch()
            destination = root / "bin/xray/xray.exe"
            destination.parent.mkdir(parents=True)
            destination.symlink_to(core)
            port, files = desktop.prepare_synthetic(root)
            (root / "binConfigs").mkdir()
            official.write(
                root / "binConfigs/config.json",
                dict(
                    inbounds=[
                        dict(
                            protocol="mixed",
                            listen=LOCAL,
                            port=port,
                            tag="socks",
                            settings=dict(udp=True),
                            sniffing=dict(enabled=True, destOverride=["http", "tls"], routeOnly=False),
                        )
                    ],
                    log=dict(loglevel="warning"),
                ),
            )
            exercise(root, files, None)


if __name__ == "__main__":
    main()
