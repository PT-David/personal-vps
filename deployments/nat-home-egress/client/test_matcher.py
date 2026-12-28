"""Offline tests using only reserved example names and addresses."""

import unittest
from copy import deepcopy
from unittest.mock import patch

import editor
import matcher
import policy
from common import Refused


def view(*rows, default="LC", strategy="AsIs"):
    data = policy.project()
    data.update(rules=list(rows), default=default, domainStrategy=strategy)
    return editor.prepare(data)


def rule(tag="HOME", **fields):
    return {**dict(enabled=True, outboundTag=tag), **fields}


class Match(unittest.TestCase):
    def run_case(self, p, target, expected, port=443, net="tcp"):
        original = deepcopy(p)
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError),
            patch("socket.socket", side_effect=AssertionError),
        ):
            r = matcher.analyze(p, target, port, net)
            msg = r.describe(p, None)
        self.assertEqual((r.number, r.tag), expected, msg)
        self.assertEqual(p, original)
        self.assertEqual(r.row_id, p["rule_ids"][r.number - 1] if r.number else None)
        return msg

    def test_examples_and_first_branch_wins(self):
        a = view(rule(domain=["full:example.org"]))
        b = view(rule("LC", domain=["full:example.org"]), default="HOME")
        for p, yes, no in ((a, "HOME", "LC"), (b, "LC", "HOME")):
            self.run_case(p, "EXAMPLE.ORG.", (1, yes))
            for t in ("www.example.org", "example.net"):
                self.assertIn("默认", self.run_case(p, t, (None, no)))
        c = view(rule("LC", domain=["domain:example.org"]), rule(domain=["full:a.example.org"]))
        self.run_case(c, "a.example.org", (1, "LC"))
        self.run_case(c, "badexample.org", (None, "LC"))
        editor.move_rule(c, c["rule_ids"][1], 0)
        self.run_case(c, "a.example.org", (1, "HOME"))

    def test_combined_row_is_not_intersection(self):
        p = view(
            rule("block", enabled=False, port="443"),
            rule("direct", ruleType=2, domain=["full:example.org"]),
            rule(
                "HOME",
                domain=["#comment", "full:example.org"],
                ip=["192.0.2.1"],
                process=["app.exe"],
                port="443,1000-2000",
                network="tcp",
            ),
            rule("block", network="udp", port="443"),
            rule("LC", port="0-65535"),
            rule("direct", domain=["full:example.org"]),
        )
        self.run_case(p, "example.org", (3, "HOME"), "1000")
        self.run_case(p, "192.0.2.1", (3, "HOME"), 2000)
        self.run_case(p, "192.0.2.1", (5, "LC"), 2001)
        self.run_case(p, "example.org", (4, "block"), 443, "udp")
        msg = self.run_case(p, "192.0.2.2", (3, None))
        for word in ("进程", "第 5 条", "兜底", "仅 DNS", "停用"):
            self.assertIn(word, msg)
        self.assertEqual(
            policy.compile_rules(p["rules"], {tag: tag for tag in editor.EXITS}, set()),
            [r for _, r in policy.indexed_rules(p["rules"], {tag: tag for tag in editor.EXITS}, set())],
        )

    def test_cidrs_and_invalid_targets(self):
        p = view(rule("direct", ip=["192.0.2.0/24"]), rule("block", ip=["2001:db8::/32"]))
        for t in ("192.0.2.0", "192.0.2.255"):
            self.run_case(p, t, (1, "direct"))
        for t in ("2001:db8::", "2001:db8:ffff:ffff:ffff:ffff:ffff:ffff"):
            self.run_case(p, t, (2, "block"))
        for t in ("192.0.3.0", "192.0.1.255", "2001:db9::", "2001:db7::"):
            self.run_case(p, t, (None, "LC"))
        for t in (
            "",
            "-bad.example",
            "bad-.test",
            "a..test",
            "0.0.0.256",
            "127.01.0.1",
            "192.0.2.1/32",
            "192.0.2.1.",
            "::1%lo",
            "2001:db8::/32",
            "https://example.org/",
            ".",
            "a" * 64 + ".test",
            None,
        ):
            with self.assertRaises(Refused, msg=str(t)):
                matcher.analyze(p, t)
        for port in (0, "1-2", True, 65536, "1.2", "2" * 5000, None):
            self.assertRaises(Refused, matcher.analyze, p, "example.org", port)
        for net in ("", "tcp,udp", "wrong", None):
            self.assertRaises(Refused, matcher.analyze, p, "example.org", 443, net)

    def test_uncertainty_and_exclusion(self):
        p = view(
            rule("direct", ip=["geoip:private"]),
            rule("block", domain=["geosite:ads"]),
            rule("HOME", domain=["full:example.org"], protocol=["tls"], inboundTag=["mixed"]),
            rule("LC", domain=["full:example.org"]),
            default="block",
        )
        msg = self.run_case(p, "example.org", (1, None))
        for word in ("实际", "IP", "地理", "入站", "协议", "第 4 条", "若", "莱卡云", "可能"):
            self.assertIn(word, msg)
        self.assertNotIn("已经直连", msg)
        self.run_case(p, "192.0.2.1", (1, None))
        p["rules"][0]["network"] = "udp"
        self.run_case(p, "example.org", (2, None))
        p["rules"][1]["domain"] = ["regexp:never-evaluate", "keyword:EXAMPLE"]
        self.run_case(p, "example.org", (2, "block"))
        p["rules"][1]["domain"] = ["regexp:never-evaluate"]
        self.run_case(p, "example.org", (2, None))
        p["rules"][1]["enabled"] = False
        self.run_case(p, "example.org", (3, None))

    def test_bad_input_stops_even_after_certain_rule(self):
        for p in (
            view(),
            view(rule(enabled=False, port="80")),
            view(rule("direct", ruleType=2, domain=["full:example.org"])),
            {"rules": None},
            {"default": "bad", "rules": []},
            *[
                view(rule(network="tcp"), row)
                for row in (
                    rule(port="85-5"),
                    rule(ip=["192.0.2.0/42"]),
                    rule(domain=["full:"]),
                    rule(domain=["#"]),
                    rule(network="unknown"),
                    rule("unrecognized", process=["x"]),
                )
            ],
        ):
            with self.assertRaises(Refused):
                matcher.analyze(p, "example.org")
