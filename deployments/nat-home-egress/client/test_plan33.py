"""#33 receiver-independent contract and compatibility diagnostics."""

import unittest
from copy import deepcopy

import policy
from common import Refused, packed
from test_workbench import site

A, B, AH, FOUR = (n * 32 for n in "de9f")
SA, SB, SF = (n * 32 for n in "bc8")
PROJECT = "a" * 32


def key(n):
    return f"{n:032x}"


def catalog():
    return dict(
        format="ppm-node-catalog",
        version=1,
        catalogId=key(100),
        revision=1,
        nodes=[
            dict(nodeId=key(n), name="同名线路", kind=k, identityId=key(n + 200))
            for n, k in [
                (1, "VLESS"),
                (4, "VLESS"),
                (5, "HY2-hop"),
                (6, "HY2-hop"),
                (7, "VLESS"),
                (8, "HY2"),
                (9, "HY2"),
                (10, "VLESS"),
                (11, "VLESS"),
                (12, "VLESS"),
                (13, "VLESS"),
            ]
        ],
    )


def simple():
    # Input to the strict wire reader tests only. Deliverables use the real generated projects.
    book = policy.project()
    book["rules"] = [site("example.org", "HOME")]
    return dict(
        format="ppm-offline-plan",
        version=1,
        projectId=PROJECT,
        ruleSets=[dict(id=SA, name="组b", revision=1, policy=policy.export_rules(book))],
        combinations=[
            dict(
                id=A,
                name="同名",
                revision=1,
                ruleSetId=SA,
                ruleSetRevision=1,
                bindings={tag: dict(nodeId=key(n), kind="VLESS") for tag, n in (("LC", 1), ("HOME", 4))},
            )
        ],
    )


def encoded(value):
    return packed(value).encode()


class Format(unittest.TestCase):
    def test_catalog_scope_and_conflicts(self):
        import ppm_plan as wire

        data = catalog()
        self.assertEqual(wire.catalog(encoded(data)), data)
        for field in ("nodeId", "identityId"):
            other = deepcopy(data)
            other["nodes"][1][field] = other["nodes"][0][field]
            self.assertRaises(Refused, wire.catalog, encoded(other))
        for field, value in (
            ("kind", "unknown"),
            ("password", "abc"),
            ("name", "C:\\temp"),
            ("identityId", "A" * 32),
            ("nodeId", "x"),
            ("nodeId", "1" * 32 + "\n"),
        ):
            other = deepcopy(data)
            other["nodes"][0][field] = value
            self.assertRaises(Refused, wire.catalog, encoded(other))
        self.assertRaises(
            Refused, wire.catalog, encoded(data).replace(b'"version":1', b'"version":1,"version":1')
        )
        for change in [
            dict(version=2),
            dict(revision=True),
            dict(revision=1.0),
            dict(nodes=[]),
            dict(extra=None),
        ]:
            self.assertRaises(Refused, wire.catalog, encoded(dict(data, **change)))

    def test_reject_unsafe_and_noncanonical_wire_fields(self):
        import ppm_plan as wire

        data = simple()
        self.assertEqual(wire.validate(encoded(data)), data)
        raw = encoded(data)
        bad = [
            raw.replace(b'"version":1', b'"version":1,"version":1'),
            raw.replace(b'"revision":1', b'"revision":2,"revision":1'),
            raw + b" " * wire.LIMIT,
            b"{}",
            b"\xff",
            b"[",
            b'{"version":NaN}',
            b"[" * 1500 + b"]" * 1500,
        ]
        for b in bad:
            self.assertRaises(Refused, wire.validate, b)
        for where, key_name, value in (
            ("plan", "version", True),
            ("plan", "version", 2),
            ("plan", "format", "other"),
            ("plan", "projectId", "A" * 32),
            ("plan", "extra", ""),
            ("set", "revision", 1.0),
            ("set", "id", "unknown"),
            ("set", "name", "127.0.0.1"),
            ("mode", "name", "token:secret"),
            ("mode", "revision", 0),
            ("mode", "ruleSetRevision", 2),
            ("mode", "ruleSetId", SB),
            ("mode", "unknown", True),
            ("policy", "schema", True),
            ("policy", "default", "direct"),
            ("policy", "domainStrategy", "IPIfNonMatch"),
            ("policy", "inbounds", []),
            ("rule", "type", "field"),
            ("rule", "enabled", 1),
            ("rule", "domain", ["full:192.0.2.5"]),
            ("rule", "outboundTag", "direct"),
            ("rule", "domain", ["full:http://example.org"]),
            ("rule", "domain", ["domain:*.org"]),
            ("rule", "domain", ["full:one.invalid", "regexp:.*"]),
            ("rule", "ruleType", True),
            ("rule", "ruleType", 0),
            ("rule", "port", "443"),
            ("rule", "remarks", "secret"),
            ("binding", "kind", "hy2"),
            ("binding", "nodeId", "1"),
            ("binding", "password", "secret"),
            ("binding", "nodeId", key(4)),
            ("binding", "kind", []),
        ):
            item = deepcopy(data)
            book = item["ruleSets"][0]
            mode = item["combinations"][0]
            row = book["policy"]["rules"][0]
            obj = {
                "plan": item,
                "set": book,
                "mode": mode,
                "rule": row,
                "policy": book["policy"],
                "binding": mode["bindings"]["LC"],
            }[where]
            obj[key_name] = value
            with self.subTest(where=where, field=key_name):
                self.assertRaises(Refused, wire.validate, encoded(item))
        for part, n in (("ruleSets", 2), ("combinations", 2), ("ruleSets", 65), ("combinations", 129)):
            item = deepcopy(data)
            item[part] *= n
            self.assertRaises(Refused, wire.validate, encoded(item))
        for tag in ("LC", "HOME"):
            item = deepcopy(data)
            del item["combinations"][0]["bindings"][tag]
            self.assertRaises(Refused, wire.validate, encoded(item))

    def test_daily_rules_report_every_row_without_dropping_conditions_or_exposing_values(self):
        import ppm_plan as wire

        p = policy.project()
        p["rules"] = [
            dict(enabled=True, network="udp", port="443", outboundTag="block"),
            dict(enabled=True, ruleType=1, ip=["192.168.0.0/16", "2001:db8::/32"], outboundTag="direct"),
            dict(enabled=True, ruleType=2, domain=["full:dns.example"], outboundTag="LC"),
            dict(enabled=True, ruleType=0, domain=["full:scope.example"], outboundTag="HOME"),
            dict(
                enabled=False,
                ruleType=1,
                process=["private.exe"],
                inboundTag=["socks"],
                protocol=["http"],
                outboundTag="block",
            ),
            site("ok.example", "LC"),
        ]
        before = deepcopy(p)
        _, issues = wire.project_policy(p)
        self.assertEqual([i for i, _ in issues], [1, 2, 3, 4, 5])
        messages = str(issues)
        for what in ("端口", "网络", "IP", "直连", "DNS", "进程", "入口", "协议"):
            self.assertIn(what, messages)
        self.assertNotIn("private.exe", messages)
        self.assertEqual(p, before)

    def test_boundaries_and_disabled_rules(self):
        import ppm_plan as wire

        source = simple()
        plan = dict(source, ruleSets=[], combinations=[])
        for i in range(64):
            sid = key(300 + i)
            book = deepcopy(source["ruleSets"][0])
            book["id"] = sid
            book["policy"]["rules"].insert(
                0, dict(enabled=False, ruleType=1, domain=["domain:example.org"], outboundTag="block")
            )
            plan["ruleSets"].append(book)
            for j in range(2):
                plan["combinations"].append(
                    dict(source["combinations"][0], ruleSetId=sid, id=key(500 + 2 * i + j))
                )
        self.assertEqual(wire.validate(encoded(plan).ljust(wire.LIMIT)), plan)
        self.assertRaises(Refused, wire.validate, encoded(plan).ljust(wire.LIMIT + 1))
        for part in ("ruleSets", "combinations"):
            other = deepcopy(plan)
            other[part].append(dict(other[part][-1], id=key(712)))
            self.assertRaises(Refused, wire.validate, encoded(other))
