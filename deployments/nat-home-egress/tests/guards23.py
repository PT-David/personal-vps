"""#23 five positive controls. Keep the whole prefix; replace all egress with local receivers.

The two input tags are ordinary loopback mixed sockets. Even the socket labelled
'tun' is NOT a virtual interface. The only non-unicast address is a SOCKS field.
No packet goes to the embedded destination, a resolver or any external interface.
"""

import os
import sys
from contextlib import ExitStack
from pathlib import Path

from sniff23 import LOCAL, B, IP, port_pair, send, hello, listen, loopback


def entry(tag, port):
    return dict(protocol="mixed", tag=tag, listen=LOCAL, port=port, settings=dict(udp=True))


def sink(tag, port):
    return dict(protocol="socks", tag=tag, settings=dict(servers=[dict(address=LOCAL, port=port)]))


def run():
    from test_inbound23 import guards

    with ExitStack() as stack:
        slots = stack.enter_context(ExitStack())
        main, relay = port_pair(slots), port_pair(slots)
        sinks = {k: listen(stack) for k in ("A", "B", "direct", "block", "dns")}
        rules = guards() + [dict(domain=["full:" + B], outboundTag="B")]
        primary = dict(
            inbounds=[entry("socks", main), entry("tun", main + 1)],
            outbounds=[sink(k, s.getsockname()[1]) for k, s in sinks.items()],
            routing=dict(domainStrategy="AsIs", rules=rules),
            log=dict(loglevel="warning"),
        )
        # An actual second local Xray is the TCP sender for the process guards only.
        sender = dict(
            inbounds=[entry("relay", relay)], outbounds=[sink("hop", main)], log=dict(loglevel="warning")
        )
        slots.close()
        with loopback(primary) as core, loopback(sender) as other:
            for name, port, host, net, target, expected in (
                ("normal", main, B, "tcp", 443, "B"),
                ("1-udp", main, IP, "udp", 5353, "block"),
                ("2-ip-metadata", main, "224.0.0.1", "tcp", 443, "block"),
                ("3-process-dns", relay, B, "tcp", 53, "dns"),
                ("4-process-direct", relay, B, "tcp", 443, "direct"),
                ("5-tag-dns", main + 1, B, "tcp", 53, "dns"),
            ):
                assert core.poll() is None and other.poll() is None
                kind, hit, received = send(port, sinks, host, hello(B), net, target)
                print("guards23", name, "receiver", hit, "ATYP", kind, flush=True)
                assert hit == expected and received == (kind, host, target), name


if __name__ == "__main__":
    assert not sys.flags.optimize
    core = Path(os.environ["P3_CORE"]).resolve(strict=True)
    client = Path(__file__).resolve().parents[1] / "client"
    if os.name == "nt":
        tmp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
        assert os.environ["GITHUB_ACTIONS"] == "true" and core.is_relative_to(tmp)
        client = (tmp / "中文 双出口 P3D").resolve(strict=True)
        assert client.is_relative_to(tmp)
    sys.path.insert(0, str(client))
    run()
