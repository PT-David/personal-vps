"""Run read-only route planning checks against a pinned r8 archive with sockets disabled.

From client/ run python -I -B -X utf8 ../tests/matrix19.py trials/Workbench-r8.zip
All domains used for decisions are strings. No name is resolved and no core is invoked.
"""

import hashlib
import itertools
import sys
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

TRIAL = "88b2eab80bac7fc20d20f07af450cc96219dc418934f77d2fea9b2e93050d1f0"
JAPAN, USA = "x_" + "1" * 32, "x_" + "2" * 32
TAGS = ("HOME", "LC", JAPAN, USA)
INBOUNDS = {"socks", "socks2"}


def exact(domain, tag):
    return dict(enabled=True, ruleType=1, outboundTag=tag, domain=["full:" + domain])


def exercise(path):
    import editor
    import egress
    import matcher
    import policy
    import probes

    for module in (editor, egress, matcher, policy, probes):
        assert Path(module.__file__).parent == path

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
    assert hashlib.sha256(path.read_bytes()).hexdigest() == TRIAL
    sys.path.insert(0, str(path))
    with (
        patch("socket.socket.connect", side_effect=AssertionError),
        patch("socket.getaddrinfo", side_effect=AssertionError),
        patch("subprocess.Popen", side_effect=AssertionError),
    ):
        exercise(path)
