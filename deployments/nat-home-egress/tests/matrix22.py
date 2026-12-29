"""Offline #22 oracle for all 7.25.6 core enum choices, without Tk, a display or Xray."""

import hashlib
import itertools
import secrets
import sys
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch


def exercise(archive):
    import hy2_core
    import nodes
    import policy
    from common import Refused, packed

    for module in (nodes, policy, hy2_core):
        assert Path(module.__file__).parent == archive
    options = [None, 1, 2, 4, 13, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 99]
    others = [1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12, 13, 14, 101, 102]
    extras = (
        {},
        dict(GrpcMode="private-g"),
        dict(XhttpMode="private-x"),
        dict(GrpcMode="private-g", XhttpMode="private-x"),
    )
    row = dict(
        ConfigType=7,
        CoreType=2,
        ConfigVersion=4,
        StreamSecurity="tls",
        Address="127.0.0.1",
        Port=12345,
        Sni="fixture.example",
        Remarks="synthetic",
        CertSha=secrets.token_hex(32),
        Password=secrets.token_hex(24),
    )
    app = dict(CoreBasicItem={}, HysteriaItem=dict(UpMbps=0, DownMbps=0))
    native = nodes.from_profile(row, app)
    accepted = refused = 0
    for explicit, protocol, transport in itertools.product(options, options, extras):
        choices = [dict(ConfigType=key, CoreType=24) for key in others]
        if protocol is not None:
            choices.insert(7, dict(ConfigType=7, CoreType=protocol))
        settings = dict(app, CoreTypeItem=choices)
        item = dict(row, CoreType=explicit, TransportExtra=packed(transport))
        previous = deepcopy((item, settings))
        expect = (explicit or protocol or 2) == 2
        evidence = []
        try:
            actual = nodes.from_profile(item, settings, evidence=evidence)
        except hy2_core.Blocked:
            assert not expect
            refused += 1
        else:
            assert expect and actual == native
            accepted += 1
        assert (item, settings) == previous and len(evidence) == 1
        report = packed(evidence[0].safe())
        for key in ("Password", "Sni", "Address", "CertSha", "Remarks"):
            assert item[key] not in report
        assert "private-g" not in report and "private-x" not in report
    assert (accepted, refused) == (72, 952)
    p = policy.project()
    nodes.put(p, nodes.candidate(native, "LC", "甲", "3"), confirmed=True)
    before = packed(p)
    for source, tag, alias, reason in (
        ("3", "LC", "乙", "源节点已导入"),
        ("4", "HOME", "乙", "两个出口使用相同身份"),
        ("4", "LC", "甲", "本地别名重复"),
    ):
        try:
            nodes.put(p, nodes.candidate(native, tag, alias, source), confirmed=True)
        except Refused as exc:
            assert reason in str(exc) and packed(p) == before
        else:
            raise AssertionError("duplicate source, cross-exit identity or duplicate alias accepted")
    print("matrix22 all 1024 cases, 72 Xray, 952 refused, redaction and 3 trust conflicts passed")


if __name__ == "__main__":
    assert sys.flags.isolated and not sys.flags.optimize
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import matrix19

    archive = Path(sys.argv[1]).resolve(strict=True)
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == matrix19.TRIALS[archive.name]
    sys.path.insert(0, str(archive))
    with (
        patch("socket.socket.connect", side_effect=AssertionError),
        patch("socket.getaddrinfo", side_effect=AssertionError),
        patch("subprocess.Popen", side_effect=AssertionError),
    ):
        exercise(archive)
