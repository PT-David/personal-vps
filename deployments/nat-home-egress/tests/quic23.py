"""Optional regeneration of a synthetic QUIC v1 Initial (aioquic 1.3.0).

This creates bytes in memory only. It does not open a socket, reuse a session
or use a real server. Fresh connections use random connection IDs and keys;
the shipped fixture makes replay identical on both test platforms.
"""

import base64
import hashlib
import sys
from pathlib import Path


def generate():
    from aioquic.quic.configuration import QuicConfiguration
    from aioquic.quic.connection import QuicConnection

    config = QuicConfiguration(is_client=True, server_name="choose-b.test", alpn_protocols=["h3"])
    conn = QuicConnection(configuration=config)
    peer = ("192.0.2.87", 443)
    conn.connect(peer, now=0)
    ((packet, dest),) = conn.datagrams_to_send(now=0)
    assert dest == peer and len(packet) == 1200
    return packet


if __name__ == "__main__":
    payload = generate()
    with Path(sys.argv[1]).open("xb") as out:
        out.write(base64.b64encode(payload) + b"\n")
    print(hashlib.sha256(payload).hexdigest())
