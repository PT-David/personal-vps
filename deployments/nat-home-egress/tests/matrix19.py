"""Run read-only route planning checks against a pinned archive with sockets disabled.

From client/ run python -I -B -X utf8 ../tests/matrix19.py trials/Workbench-r8.zip
All domains used for decisions are strings. No name is resolved and no core is invoked.
"""

import hashlib
import itertools
import sys
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

TRIALS = {
    "Workbench-r8.7.zip": "cb6c186d2d5d3399b3f2e444d9a1ebf0116f92ee795e352e46340e7497666b44",
    "Workbench-r8.6.zip": "2ec5b1172a11698006852168fa14ac48763d5e38d8e94847983dcdcfc386a527",
    "Workbench-r8.5.zip": "5de7a63a23020c575751ac3a5f73055ff3286ad561349b64785d9746c0d009f7",
    "Workbench-r8.4.1.zip": "5cd7b2a9fa958f289c8a5acb9549c5e856b33a0a9d0de878d745733079252b81",
    "Workbench-r8.4.zip": "4f0a46930eae55e7961be8f87b0bb36f0c39f257ec5ff192038b320524438986",
    "Workbench-r8.3.zip": "d375cde4b421d3cddd08c40fb2d1faf45cfceb6162ef979c197ef2fbbfcc030d",
    "Workbench-r8.2.zip": "42875f7540b3016ba94b3fcda4a77b3c462796279878225eb88388770a820f70",
    "Workbench-r8.zip": "7ec612594a4b4cbdfc23c8d175b50c5ad54bd2c4e9a0cac8694d81999ae45271",
    "Workbench-r8.1.zip": "3d5cf378024dab26a1ba69858f0a326316e1517c01c3194ec80e0560964628ca",
}
JAPAN, USA = "x_" + "1" * 32, "x_" + "2" * 32
TAGS = ("HOME", "LC", JAPAN, USA)
INBOUNDS = {"socks", "socks2"}


def exact(domain, tag):
    return dict(enabled=True, ruleType=1, outboundTag=tag, domain=["full:" + domain])


def station_coverage(policy, probes):
    """Include zero, one, legacy-only and more custom exits than available stations."""
    extra = {"x_" + str(i) * 32: f"测试出口 {i}" for i in range(1, 8)}
    tags = ("LC", "HOME", *extra)
    checks = 0
    for mask in range(1 << len(tags)):
        explicit = {k for i, k in enumerate(tags) if mask & (1 << i)}
        rules = [
            dict(exact(f"site{i}.example.org", tag), enabled=tag in explicit)
            for i, tag in enumerate(tags)
        ]
        # DNS-only rows must not create extra station requests.
        rules.extend(dict(exact(f"dns{i}.example.org", k), ruleType=2) for i, k in enumerate(tags))
        rules.extend([exact("direct.example.org", "direct"), exact("deny.example.org", "block")])
        for default in ("direct", "block", *tags):
            view = dict(policy.project(), rules=rules, default=default, exits=extra)
            expected = explicit | ({default} if default in tags else set())
            assigned = probes.targets(view)
            assert assigned.keys() == expected
            assert probes.targets(dict(view, rules=rules[::-1])) == assigned
            for k in {"LC", "HOME"} & expected:
                assert assigned[k] == probes.LEGACY[k]
            custom = [assigned[k] for k in extra.keys() & expected if assigned[k]]
            assert len(custom) == len(set(custom)) == min(len(extra.keys() & expected), 5)
            assert set(custom) <= set(probes.EXTRA)
            checks += 1
    assert checks == 5632
    print("matrix19", checks, "exit subsets and defaults, no extra, disabled or DNS-only destinations")


def exercise(path):
    import editor
    import egress
    import matcher
    import policy
    import probes

    for module in (editor, egress, matcher, policy, probes):
        assert Path(module.__file__).parent == path

    station_coverage(policy, probes)

    def positions(view, assignment):
        branches = policy.indexed_rules(view["rules"], {k: k for k in egress.labels(view, True)}, INBOUNDS)
        found, conflicts = probes.proof(branches, assignment)
        for tag, position in found.items():
            assert branches[position - 1][1] == dict(
                type="field", domain=["full:" + assignment[tag]], outboundTag=tag
            )
        return found, conflicts

    business = dict(zip(("a.test", "b.test", "c.test", "d.test"), TAGS))
    sample = dict(policy.project(), exits={JAPAN: "日本", USA: "美国"})
    sample["rules"] = [exact(host, tag) for host, tag in business.items()]
    assignment = probes.targets(sample)
    assert set(assignment) == set(TAGS) and len(set(assignment.values())) == 4
    cases = repairs = preflights = 0
    for order in itertools.permutations(TAGS):
        for default in (*TAGS, "direct", "block"):
            view = deepcopy(sample)
            view["default"] = default
            # A business row for each tag precedes every check. No "first two" assumption.
            view["rules"].extend(exact(assignment[k], k) for k in order)
            positions_expected = {k: i for i, k in enumerate(order, 5)}
            assert probes.targets(view) == assignment
            assert positions(view, assignment) == (positions_expected, {})
            for host, expected in {**business, "other.test": default}.items():
                result = matcher.analyze(view, host, 443, "tcp")
                assert result.tag == expected
                assert result.number == (None if host == "other.test" else list(business).index(host) + 1)
            cases += 1
            for tag in TAGS:
                first = exact(assignment[tag], "direct" if cases % 2 else "block")
                blocked = editor.prepare(dict(deepcopy(view), rules=[first, *deepcopy(view["rules"])]))
                before = deepcopy(blocked)
                found, conflicts = positions(blocked, assignment)
                assert set(found) == set(TAGS) - {tag}
                assert conflicts == {tag: (1, first["outboundTag"])}
                checks = editor.probe_checks(blocked, found, assignment)
                assert [k for k, v in checks.items() if v["action"] != "keep"] == [tag]
                draft, _ = editor.probe_draft(blocked, checks, INBOUNDS)
                assert blocked == before and draft["default"] == default
                assert positions(draft, assignment)[0].keys() == assignment.keys()
                assert draft["rules"][0] == exact(assignment[tag], tag)
                assert draft["rules"][1] == first
                unchanged = [r for r in before["rules"] if r != draft["rules"][0]]
                assert draft["rules"][1:] == unchanged
                assert (
                    set(draft["rule_ids"]) == set(before["rule_ids"])
                    and draft["origins"] == before["origins"]
                )
                repairs += 1

        for prefix, permitted in (
            (dict(network="udp"), True),
            (dict(port="1-442,444-65535"), True),
            (dict(inboundTag=["socks2"]), True),
            (dict(domain=["full:unrelated.test"]), True),
            (dict(domain=["geosite:private"]), False),
            (dict(domain=["regexp:.*"]), False),
            (dict(ip=["192.0.2.0/24"]), False),
            (dict(process=["local-test"]), False),
            (dict(protocol=["tls"]), False),
            (dict(port="443"), False),
        ):
            earlier = dict(enabled=True, outboundTag="block", **prefix)
            candidate = dict(sample, rules=[earlier, *(exact(assignment[k], k) for k in order)])
            good, conflicts = positions(candidate, assignment)
            assert len(good) == (4 if permitted else 0)
            assert len(conflicts) == (0 if permitted else 4)
            preflights += 1
    assert (cases, repairs, preflights) == (144, 576, 240)
    print(
        "matrix19",
        cases,
        "order/default combinations,",
        repairs,
        "single-exit shadow repairs,",
        preflights,
        "earlier predicates",
    )
    print(
        "matrix19 pure offline planning, four sites and default, original rules and origin records untouched"
    )


if __name__ == "__main__":
    assert not sys.flags.optimize and sys.flags.isolated
    path = Path(sys.argv[1]).resolve(strict=True)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == TRIALS[path.name]
    sys.path.insert(0, str(path))
    with (
        patch("socket.socket.connect", side_effect=AssertionError),
        patch("socket.getaddrinfo", side_effect=AssertionError),
        patch("subprocess.Popen", side_effect=AssertionError),
    ):
        exercise(path)
