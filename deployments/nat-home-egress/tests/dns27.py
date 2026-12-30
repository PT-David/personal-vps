"""Local DNS answers through Xray. No Windows TUN or public endpoint, no DNS lookup by the test."""

from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
import os
import select
import socket
import struct
import sys

from stage2 import LOCAL, address, read, listen
from sniff23 import decode, port_pair

D = "dns-direct.test"
R = "dns-remote.test"


def packet(name, qid):
    labels = b"".join(bytes([len(word)]) + word.encode("ascii") for word in name.split("."))
    return struct.pack("!6H", qid, 256, 1, 0, 0, 0) + labels + b"\x00\x00\x01\x00\x01"


def test_query(port, receivers, name, qid):
    raw = packet(name, qid)
    with socket.socket() as client, socket.socket(type=socket.SOCK_DGRAM) as udp:
        client.settimeout(4)
        udp.settimeout(4)
        client.connect((LOCAL, port))
        client.sendall(b"\x05\x01\x00")
        assert read(client, 2) == b"\x05\x00"
        udp.bind((LOCAL, 0))
        client.sendall(b"\x05\x03\x00" + address(*udp.getsockname()))
        assert read(client, 3) == b"\x05\x00\x00"
        _, host, relay = decode(lambda n: read(client, n))
        assert host == LOCAL
        udp.sendto(b"\x00\x00\x00" + address(LOCAL, 53) + raw, (host, relay))
        hits = select.select(list(receivers.values()), [], [], 5)[0]
        assert len(hits) == 1
        server = hits[0]
        hit = next(key for key, sock in receivers.items() if sock is server)
        question, peer = server.recvfrom(8192)
        assert peer[0] == LOCAL and question[12 : len(raw)] == raw[12:]
        record = b"\xc0\x00\x00\x01\x00\x01\x00\x00\x00\x21\x00\x04\xc0\x00\x02\x2a"
        server.sendto(question[:2] + struct.pack("!5H", 0x8180, 1, 1, 0, 0) + raw[12:] + record, peer)
        reply, _ = udp.recvfrom(8192)
        assert reply[:3] == b"\0\0\0" and reply[10:12] == raw[:2] and reply.endswith(record[-4:])
        assert not select.select(list(receivers.values()), [], [], 0.1)[0]
        return hit


def generated():
    import sources
    import editor
    from test_variants27 import Options
    from common import file_json

    f = Options()
    f.setUp()
    try:
        f.app["SimpleDNSItem"].update(DirectDNS=LOCAL, RemoteDNS=LOCAL)
        f.activate(f.hy)
        d = f.d
        p = deepcopy(d.p)
        for name, tag in ((D, "direct"), (R, "LC")):
            editor.edit_rule(p, dict(enabled=True, domain=["full:" + name], outboundTag=tag), index=0)
        editor.edit_rule(
            p,
            dict(enabled=True, network="tcp,udp", port="1-65535", outboundTag="HOME"),
            index=len(p["rules"]),
        )
        d.change(p)
        plan = d.plan()
        d.publish(plan, plan["eligible"], True)
        f.activate(f.hy)
        child = f.add()
        cfg = file_json(f.copies[child])
        assert cfg["inbounds"][-1]["protocol"] == "tun"
        assert file_json(sources.live_path(f.root)) == file_json(f.copies[f.hy])
        return cfg
    finally:
        f.doCleanups()


def experiment(config, old):
    from test_modes import process
    from guards23 import entry

    with ExitStack() as stack:
        slots = stack.enter_context(ExitStack())
        port = port_pair(slots)
        sinks = {k: listen(stack, socket.SOCK_DGRAM) for k in ("LC", "HOME", "direct", "block")}
        cfg = deepcopy(config)
        rules = cfg["routing"]["rules"]
        assert rules[5]["inboundTag"] == ["direct-dns-1"]
        assert rules[6]["inboundTag"] == ["dns-module"] and rules[-1]["outboundTag"] == "HOME"
        if old:
            # Negative control equivalent to the old placement. Guards are unchanged in both.
            cfg["routing"]["rules"] = rules[:5] + rules[7:] + rules[5:7]
        cfg["inbounds"] = [entry("tun", port)]
        cfg["outbounds"] = [
            ob
            if ob["tag"] == "dns"
            else dict(
                protocol="freedom",
                tag=ob["tag"],
                settings=dict(redirect=LOCAL + ":" + str(sinks[ob["tag"]].getsockname()[1])),
            )
            for ob in cfg["outbounds"]
        ]
        assert all((s.get("address") if isinstance(s, dict) else s) == LOCAL for s in cfg["dns"]["servers"])
        assert set(cfg["dns"]) == {"servers", "tag"}
        assert [o for o in cfg["outbounds"] if o["protocol"] != "freedom"] == [
            dict(protocol="dns", tag="dns")
        ]
        slots.close()
        with process(cfg) as core:
            for i, name in enumerate((D, R)):
                assert core.poll() is None
                hit = test_query(port, sinks, name, 100 + i)
                print(
                    "dns27",
                    "old" if old else "new",
                    name,
                    hit,
                    "id",
                    100 + i,
                    "A-answer verified",
                    flush=True,
                )
                assert hit == ("HOME" if old else ("direct" if name == D else "LC"))


if __name__ == "__main__":
    assert not sys.flags.optimize and os.environ["P3_CORE"]
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))
    fixture = generated()
    for previous in (True, False):
        experiment(fixture, previous)
