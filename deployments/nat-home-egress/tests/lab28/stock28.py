"""Hosted Windows only. Operate a brand-new WPF tree with three ordinary Custom items and an inactive fourth."""

from contextlib import ExitStack, closing
import gc
import os
from pathlib import Path
import secrets
import shutil
import socket
import sqlite3
import subprocess
import time
from unittest.mock import patch

import books
import desktop
import editor
import independent
import native_tun
import nodes
import official
import policy
import publish
import sources
import variants
import verify_windows as verify
import win27
from common import file_json
from matrix28 import Ledger
from receivers28 import LOCAL, Lab
from sniff23 import port_pair
from test_workbench import site, snapshot


class Fixture:
    def __init__(self, dest, observer, workspace):
        self.observer = observer
        self.dest = dest
        tmp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
        original = Path(os.environ["P3_CORE"]).resolve(strict=True).parents[2]
        assert original.is_relative_to(tmp) and not (original / "guiConfigs").exists()
        self.root = workspace.resolve(strict=True) / "全新测试 WPF"
        assert self.root.is_relative_to(tmp) and not self.root.exists()
        shutil.copytree(original, self.root, ignore=shutil.ignore_patterns("guiConfigs", "binConfigs"))
        _, files = desktop.prepare_synthetic(self.root)
        assert not files
        self.folder = self.root.parent / "组合快照"
        with ExitStack() as hold:
            self.initial_port = port_pair(hold)
        self.current = None
        self.before = None
        self.modes = {}
        self.count = 0

    @staticmethod
    def free_group(port):
        if port > 65528:
            return False
        with ExitStack() as hold:
            try:
                for offset in (0, 1, 2, 3, 4, 5, 6, 7):
                    for transport in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
                        f = hold.enter_context(socket.socket(type=transport))
                        f.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                        f.bind((LOCAL, port + offset))
            except OSError:
                return False
            return True

    def populate(self, lab):
        # Prior to the first launch only. The six-row template was created in this private copy.
        with closing(sqlite3.connect(sources.database(self.root))) as db:
            for i, (protocol, label) in enumerate(
                [("VLESS", "A"), ("VLESS", "B"), ("HY2", "A"), ("HY2", "B")], 1
            ):
                source = lab.profiles[protocol, label]
                assert source["Address"] == LOCAL
                fields = ("Address", "Port", "Sni", "Password", "PublicKey", "ShortId", "CertSha", "Finalmask")
                setters = ",".join(key + "=?" for key in fields)
                updated = db.execute(
                    "UPDATE ProfileItem SET " + setters + " WHERE IndexId=?",
                    tuple(source[k] for k in fields) + (str(i),),
                )
                assert updated.rowcount == 1
            db.commit()

    def select(self, kind):
        config = sources.app_settings(self.root)
        assert config["SystemProxyItem"]["SysProxyType"] == 2 and not config["TunModeItem"]["EnableTun"]
        config["TunModeItem"].update(
            EnableLegacyProtect=False, StrictRoute=True, AutoRoute=True, Mtu=1400, EnableIPv6Address=False
        )
        config["Inbound"][0].update(
            LocalPort=self.port,
            SecondLocalPortEnabled=True,
            AllowLANConn=False,
            SniffingEnabled=True,
            RouteOnly=False,
            DestOverride=["http", "tls"],
        )
        config["SpeedTestItem"]["SpeedPingTestUrl"] = f"https://{LOCAL}:{self.health}/"
        # Keep the ordinary release fixture's native resolver settings.
        if kind is None:
            assert config["SimpleDNSItem"]["DirectDNS"] == "localhost"
        if kind is not None:
            assert kind in ("HY2", "VLESS")
            mid = self.modes[kind]
            config["IndexId"] = publish.managed(self.folder)[mid]["id"]
            assert not native_tun.kind(file_json(publish.bound_file(self.folder, mid)))
            self.current = mid
        # Only between runs in an isolated WPF installation. Never select the TUN file.
        official.write(self.root / "guiConfigs/guiNConfig.json", config)

    def seed(self, live, pid):
        assert all(i["protocol"] == "mixed" and i["listen"] == LOCAL for i in live["inbounds"])
        self.original = desktop.snapshot(self.root)[:2]
        config = sources.app_settings(self.root)
        state = policy.project()
        state.update(
            location=sources.location(self.root, self.root),
            rules=[
                dict(enabled=True, network="udp", port="443", outboundTag="block"),
                dict(enabled=True, ip=["192.168.0.0/16"], outboundTag="direct"),
                site("a.routes.test", "LC"),
                site("b.routes.test", "HOME"),
                site("deny.routes.test", "block"),
            ],
        )
        for key, row in sources.profiles(self.root, list("123456")).items():
            node = nodes.candidate(
                nodes.from_profile(row, config), "LC" if int(key) % 2 else "HOME", "示例 " + key, key
            )
            nodes.put(state, node, confirmed=True)
        ids = policy.presets(state)
        assert len(ids) == 3
        project = books.upgrade(state, self.folder)
        next(iter(project["rule_sets"].values()))["name"] = "日常"
        assert publish.save(project, self.folder)["published"]
        grants = {mid: independent.manual_import(self.folder, self.root, mid, pid) for mid in ids}
        publish.enroll_many(self.folder, grants, True)
        self.modes = {state["modes"][mid]["name"].split(" ")[1]: mid for mid in ids}
        assert set(self.modes) == {"VLESS", "HY2", "HY2-hop"}
        self.before = win27.inventory(self.folder)
        self.count = 3
        self.inventory()

    def inventory(self):
        current = win27.inventory(self.folder)
        assert len(current[0]) == len(current[1]) == self.count
        for i in (0, 1):
            assert all(current[i][k] == v for k, v in self.before[i].items())
        if self.count == 4:
            assert current == self.four
        assert desktop.snapshot(self.root)[:2] == self.original
        app = sources.app_settings(self.root)
        assert app["SystemProxyItem"]["SysProxyType"] == 2 and not app["TunModeItem"]["EnableTun"]
        active = self.current and app["IndexId"] == publish.managed(self.folder)[self.current]["id"]
        assert not self.current or active
        return dict(
            ordinary_unchanged=3,
            bindings_unchanged=self.count,
            source_rows_unchanged=6,
            routing_unchanged=True,
            gui_tun=False,
            selection=next((kind for kind, mid in self.modes.items() if mid == self.current), "seed"),
        )

    def matching(self):
        data = self.inventory()
        verified = verify.running(self.folder, self.current)
        assert verified["index"] == publish.managed(self.folder)[self.current]["id"]
        data.update(runtime="ordinary-copy-and-owner-match")
        return data

    def denied(self):
        # Simulate filesystem permission denial at the final pointer, not UAC.
        draft = editor.Draft(self.folder)
        work, plan = variants.prepare(draft, self.current)
        saved = snapshot(self.folder / "versions")
        marker = (self.folder / "current.json").read_bytes()
        real = publish.atomic
        called = []

        def action(path, data):
            if path == self.folder / "current.json":
                called.append(True)
                raise PermissionError("simulated")
            return real(path, data)

        try:
            with patch.object(publish, "atomic", side_effect=action):
                work.publish(plan, [], True)
        except PermissionError:
            assert called
        else:
            raise AssertionError("unexpected commit")
        assert (
            marker == (self.folder / "current.json").read_bytes() and snapshot(self.folder / "versions") == saved
        )
        self.observer.check("simulated-permission-denied", gui=1, xray=3, inventory=self.matching)

    def baseline(self, servers):
        lab = Lab(servers)
        self.health = lab.reserve_probe(servers)
        self.health_views = []

        def record_probes(label):
            grouped = {k: sum(e[0] == k for e in lab.probe_events) for k in ("local", "proxied")}
            grouped["client_hellos"] = sum(e[1] for e in lab.probe_events)
            self.health_views.append(dict(stage=label, **grouped))
            print(
                "stock28",
                label,
                "WPF availability",
                grouped,
                "application connections and receipts",
                len(lab.starts),
                len(lab.records),
                flush=True,
            )

        for protocol in ("VLESS", "HY2"):
            lab.endpoints(servers, ("A", "B"), protocol)
        log = Ledger(lab, self.dest / "ordinary.json")
        # Windows may allocate sequential ephemeral ports to the UDP/TCP monitors.
        # Request ordinary sockets only after all protocol receivers have bound theirs.
        print("stock28 early reservation still free", self.free_group(self.initial_port), flush=True)
        self.port = next((v for _ in range(48) if self.free_group(v := 18000 + secrets.randbelow(12000))), None)
        assert self.port and self.free_group(self.port)
        self.populate(lab)
        self.select(None)
        try:
            official.run(self.root, self.port, self.seed)
        except AssertionError:
            self.diagnose_start()
            raise
        record_probes("seed")
        self.observer.check("three-imported", xray=2, inventory=self.inventory)
        for kind in ("VLESS", "HY2"):
            self.select(kind)

            def ready(live, pid):
                assert all(i["protocol"] == "mixed" and i["listen"] == LOCAL for i in live["inbounds"])
                assert live["routing"]["domainStrategy"] == "AsIs"
                assert all(
                    o["settings"]["address"] == LOCAL
                    for o in live["outbounds"]
                    if o["protocol"] in ("vless", "hysteria")
                )
                self.observer.check("stock-" + kind, gui=1, xray=3, inventory=self.matching)
                # No change to the active runtime. Here the original ordinary Custom handles SOCKS.
                # Receipt only. Do not infer a core log or a domain decision for this subtest.
                log.select(kind, "wpf", self.port, {}, None)
                log.bypass_while_running()
                log.tcp("specified-a", "a", "A", "receiver-only")
                log.tcp("specified-b", "b", "B", "receiver-only")
                log.tcp("other-sni", "other", "A", "receiver-only")
                log.tcp("sni-denied", "deny", "block", "receiver-only")
                if kind == "HY2":
                    self.denied()
                    child = win27.exercise(self.root, self.folder, self.current, pid, self.dest)
                    assert child not in self.modes.values() and native_tun.kind(
                        file_json(publish.bound_file(self.folder, child))
                    )
                    self.four = win27.inventory(self.folder)
                    self.count = 4
                    self.observer.check("workbench-normal-close", gui=1, xray=3, inventory=self.matching)
                    log.tcp("ordinary-still-active", "b", "B", "receiver-only")

            official.run(self.root, self.port, ready)
            record_probes(kind)
            self.observer.check("stock-forced-exit-" + kind, xray=2, inventory=self.inventory)
        log.finish()

    def diagnose_start(self):
        # Classify only. Do not print configurations, paths, key material or raw errors.
        file = sources.live_path(self.root)
        if file.exists():
            live = file_json(file)
            ports = [i for i in live.get("inbounds", []) if i.get("port") == self.port]
            print("stock28 runtime has requested mixed port", bool(ports), flush=True)
            assert all(i.get("protocol") != "tun" for i in live["inbounds"])
            check = subprocess.run(
                [str(self.root / "bin/xray/xray.exe"), "run", "-test", "-c", str(file)],
                cwd=file.parent,
                capture_output=True,
                timeout=12,
            )
            output = (check.stdout + check.stderr).lower()
            labels = [
                k.decode()
                for k in (
                    b"dns",
                    b"invalid",
                    b"inbound",
                    b"routing",
                    b"reality",
                    b"vless",
                    b"outbound",
                    b"geosite",
                    b"geoip",
                    b"cannot",
                    b"tag",
                    b"failed",
                    b"configuration ok",
                )
                if k in output
            ]
            print("stock28 runtime syntax result", check.returncode, labels, flush=True)

    def failed_restart(self):
        """A real WPF retry on its own occupied loopback port. No other listeners are stopped."""
        runtime = sources.live_path(self.root)
        assert runtime.resolve().is_relative_to(self.root)
        # File.Copy preserves last-write time. Preserve the disposable old file separately.
        runtime.rename(self.root.parent / "prior-runtime.json")
        with socket.socket() as reserved:
            reserved.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            # Use the ordinary secondary port. No prior TCP client used it.
            assert any(
                i["port"] == self.port + 1
                for i in file_json(self.root.parent / "prior-runtime.json")["inbounds"]
            )
            reserved.bind((LOCAL, self.port + 1))
            with subprocess.Popen(
                [str(self.root / "v2rayN.exe")],
                cwd=self.root,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ) as app:
                try:
                    end = time.monotonic() + 35
                    while time.monotonic() < end:
                        if app.poll() is not None:
                            raise AssertionError("WPF closed before conflict check")
                        if runtime.exists() and runtime.stat().st_size > 0:
                            break
                        time.sleep(0.2)
                    else:
                        raise AssertionError("no WPF runtime reload")
                    time.sleep(3)
                    assert file_json(runtime) == file_json(publish.bound_file(self.folder, self.current))
                    assert verify.inspect_mode(self.folder, self.current)["code"] != "ready"
                    with socket.socket() as probe:
                        probe.settimeout(2)
                        assert probe.connect_ex((LOCAL, self.port)) != 0
                    self.observer.check("stock-reload-bind-failed", gui=1, xray=0, inventory=self.inventory)
                finally:
                    if app.poll() is None:
                        subprocess.run(
                            ["taskkill", "/T", "/F", "/PID", str(app.pid)], capture_output=True, timeout=8
                        )
                        app.wait(8)
        self.observer.check("stock-reload-conflict-released", inventory=self.inventory)

    def returned(self):
        self.select("HY2")

        def ready(live, pid):
            assert all(i["protocol"] == "mixed" and i["listen"] == LOCAL for i in live["inbounds"])
            self.observer.check("stock-returned", gui=1, xray=1, inventory=self.matching)
            ui = desktop.Driver(self.folder, self.dest)
            try:
                ui.app.paint_home(self.current)
                ui.wait()
                ui.snap("ordinary-returned")
            finally:
                ui.app.close()
            del ui
            gc.collect()

        official.run(self.root, self.port, ready)
        self.observer.check("stock-final-exit", inventory=self.inventory)
