"""Faults touch only the disposable application and numeric ephemeral loopback ports."""

from contextlib import ExitStack
import os
from pathlib import Path
import socket
import subprocess

from common import packed
from matrix28 import exercise as matrix
from receivers28 import LOCAL, read
from scope28 import Observer, WINDOWS
from sniff23 import port_pair
from test_modes import CORE, process


def prefix_checks():
    """Pure projection of synthetic routes. Never read or change a real routing table here."""
    from native_tun import Families, check_routes, coverage, FULL, PARTIAL, NONE, UNKNOWN
    from common import Refused

    cases = [
        ("both-default", ["0.0.0.0/0", "::/0"], True, True, (FULL, FULL), True),
        ("split-both", ["0.0.0.0/1", "128.0.0.0/1", "::/1", "8000::/1"], True, True, (FULL, FULL), True),
        ("ipv4-only-unrequested", ["0.0.0.0/0"], False, False, (FULL, NONE), True),
        ("ipv4-partial", ["0.0.0.0/1", "::/0"], True, True, (PARTIAL, FULL), False),
        ("ipv6-partial", ["0.0.0.0/0", "2001:db8::/64"], True, True, (FULL, PARTIAL), False),
        ("ipv6-partial-unrequested", ["0.0.0.0/0", "2001:db8::/64"], False, False, (FULL, PARTIAL), False),
        ("ipv6-missing-with-address", ["0.0.0.0/0"], False, True, (FULL, NONE), False),
        ("ipv6-missing-requested", ["0.0.0.0/0"], True, False, (FULL, NONE), False),
        ("unrecognized", ["0.0.0.0/0", "incomplete"], False, False, (UNKNOWN, UNKNOWN), False),
    ]
    rows = []
    for name, routes, flag, global6, kind, ok in cases:
        actual = coverage(routes)
        assert actual == kind
        try:
            check_routes(
                dict(EnableIPv6Address=flag),
                dict(autoSystemRoutingTable=routes),
                Families(True, True, global6, False),
            )
        except Refused:
            accepted = False
        else:
            accepted = True
        assert accepted is ok
        rows.append(
            dict(case=name, explicit6=flag, global6=global6, ipv4=actual[0], ipv6=actual[1], accepted=accepted)
        )
    return rows


def startup_checks(observer, inventory):
    def rejected(payload, *, conflict=False):
        result = subprocess.run(
            [CORE, "run", "-c", "stdin:"],
            input=payload,
            timeout=25,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        assert result.returncode != 0 and b"Failed to start" in result.stdout
        if conflict:
            assert b"failed to listen" in result.stdout.lower()
        return result.returncode

    def handshake():
        with socket.create_connection((LOCAL, port), timeout=3) as conn:
            conn.sendall(b"\x05\x01\x00")
            assert read(conn, 2) == b"\x05\x00"

    startup = rejected(b'{"inbounds":[')
    observer.check("core-init-rejected", inventory=inventory)
    with ExitStack() as held:
        port = port_pair(held)
    cfg = dict(
        log=dict(loglevel="none"),
        inbounds=[dict(protocol="mixed", listen=LOCAL, port=port)],
        outbounds=[dict(protocol="blackhole")],
    )
    with process(cfg) as initial:
        handshake()
        # Two cores may share a port. Reserve a different address without SO_REUSEPORT.
        with socket.socket() as occupied:
            if WINDOWS:
                occupied.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            occupied.bind((LOCAL, 0))
            occupied.listen(1)
            replacement = dict(cfg, inbounds=[dict(cfg["inbounds"][0], port=occupied.getsockname()[1])])
            reload = rejected(packed(replacement).encode("utf8"), conflict=True)
        assert initial.poll() is None
        handshake()
        observer.check("core-replacement-port-conflict", xray=1, inventory=inventory)
    assert initial.returncode is not None
    with socket.socket() as conn:
        conn.settimeout(2)
        assert conn.connect_ex((LOCAL, port)) != 0
    observer.check("core-abrupt-exit", inventory=inventory)
    return dict(
        invalid_start_exit=startup,
        conflicting_start_exit=reload,
        prior_socks_replied=True,
        isolated_process_stop="listener-closed",
    )


def exercise(dest):
    observer = Observer()
    observer.check("worker-before")
    with ExitStack() as stack:
        inventory = None
        if WINDOWS:
            from stock28 import Fixture
            from interaction import native_sample

            workspace = stack.enter_context(native_sample(Path(os.environ["RUNNER_TEMP"])))
            fixture = Fixture(dest, observer, workspace)
            with ExitStack() as servers:
                fixture.baseline(servers)
            inventory = fixture.inventory
            observer.check("ordinary-servers-stopped", inventory=inventory)
            fixture.failed_restart()
        controls = startup_checks(observer, inventory)

        def sample(case):
            # Two different Xray processes, one loopback-only server and one client.
            # The WPF installation remains stopped while these two run.
            observer.check(case, xray=2, inventory=inventory)

        rows = matrix(dest / "receipts.json", sample)
        observer.check("matrix-stopped", inventory=inventory)
        if WINDOWS:
            fixture.returned()
    observer.check("worker-after")
    return dict(
        views=observer.rows,
        core=controls,
        simulated_prefixes=prefix_checks(),
        availability=fixture.health_views if WINDOWS else [],
        device="none",
        wpf_tun_selected=False,
        ipv6="direct-loopback-plus-SOCKS-metadata"
        if any(r["received"] == "bypass-v6" for r in rows)
        else "SOCKS-metadata-only",
        quic="Initial + H3 GET with qh3 2.1.2",
        protocol="26.10.10",
        wpf="7.25.6" if WINDOWS else None,
    )
