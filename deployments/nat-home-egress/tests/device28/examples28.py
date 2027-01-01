"""Deterministic simulation only. This module cannot collect or certify real observations."""

from copy import deepcopy
import itertools
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import matrix_device28 as matrix  # noqa: E402
import review28 as check  # noqa: E402


def all_set(keys):
    return dict.fromkeys(keys.split(), True)


def synthesize(lane, case, plans, numbers):
    events, frames = [], []
    current, companion = None, None
    ids = itertools.count(1)
    keys = {}
    saved = {}
    order = matrix.phases(case)
    clock = {name: 5000 * (1 + i) for i, name in enumerate(order)}

    def add(role, phase, proto):
        kind, source, ports = {
            "validator": ("validation", "workbench", []),
            "xray": ("service", "v2rayN", [12001, 12002]),
            "ppm": ("independent", "PPM", [23001, 23002]),
        }[role]
        event = dict(
            key=next(ids),
            point=kind,
            role=role,
            protocol=proto,
            parent=source,
            fromMs=clock[phase] - 600,
            untilMs=clock[phase] + 900,
            flow=role != "validator",
            listeners=ports,
        )
        events.append(event)
        return event

    control = add("validator", "ordinary", "syntax")
    control.update(fromMs=clock["before"] + 100, untilMs=clock["ordinary"] - 700)
    for pos, point in enumerate(order):
        now = clock[point]
        use = matrix.native(point)
        if point == "permission-denied":
            pass  # The existing ordinary instance survived a denied request.
        elif point in ("before", "after", *matrix.FAULTS):
            current = None
        elif point in ("ordinary", "native", "reload", "return"):
            protocol = case if case in matrix.PROTOCOLS else "VLESS"
            if lane != "workbench" and point == "reload":
                protocol = "HY2"
            current = add("xray", point, protocol)
        actual = 0
        running = "stopped"
        chosen = 0
        if current:
            actual = current["key"]
            current["untilMs"] = now + 900
            running = "native" if use else "ordinary"
            chosen = keys.setdefault((running, current["protocol"]), 10 + len(keys))
        ppm = None
        roles = matrix.ppm_ports(point, lane)
        if roles:
            if not companion:
                companion = add("ppm", point, "independent")
            companion["untilMs"] = now + 900
            local = {
                role: dict(owner=companion["key"], port=23001 if role == "A" else 23002) for role in roles
            }
            ppm = dict(
                ports=local,
                sameExecutable=True,
                independent=True,
                noTun=True,
                upstreamTrace=True,
                imported=matrix.ORIGINAL if lane == "exchange" else "",
                update=matrix.UPDATE if lane == "exchange" and point == "change-A" else "",
            )
        system = {
            k: "expected-native" if use and k in matrix.MOVED else "baseline" for k in matrix.FIELDS
        }
        rows = []
        previous = saved.copy()
        for claim in matrix.requests(case, point, plans):
            if case in matrix.FAULTS and pos >= order.index(case):
                break
            query = next(numbers)
            entry = claim["entry"]
            negative = claim["decision"] in matrix.BLOCKED
            result = "closed" if claim["decision"] == "closed" else claim["destination"]
            path = entry if entry.startswith("ppm-") else "xray-" + entry
            channel = (
                "PPM"
                if entry.startswith("ppm-")
                else current["protocol"]
                if current["protocol"] != "four"
                else "VLESS"
            )
            hop = not negative and channel == "HY2-hop"
            witness = dict(
                appInstance={"ppm-A": 21, "ppm-B": 22, "device": 23}.get(entry, 24),
                appImage=1 if entry.startswith("ppm-") else 2,
                protocol="none" if negative else channel,
                h3Response=claim["input"] == "h3-other",
                streamSurvivedHop=hop,
                observedHopPorts=2 if hop else 0,
                clientRef=query,
                pathRef=query,
                serverRef=0 if negative else query,
                receiverRef=0 if negative else query,
                dnsRef=query if claim["dns"] != "none" else 0,
                observations=0 if negative else 1,
                path=path,
                received=result,
                echoed=not negative,
                accidentalDirect=False,
                upstreams=int(not negative),
                interfaceOwner=actual if entry == "device" else 0,
                dnsTrace=claim["dns"],
                systemProxy=False,
                secondTun=False,
                duplicate=False,
                windowMs=1200,
            )
            key = (entry, claim["input"])
            if claim["old"]:
                connection = previous[key]
            else:
                connection = query
                if not negative and claim["case"] in (
                    "specified-sni",
                    "A-fixed",
                    "B-fixed",
                    "A-org",
                    "B-org",
                ):
                    saved[key] = query
            rows.append(dict(claim, id=query, connection=connection, evidence=witness))
        frames.append(
            dict(
                point=point,
                ms=now,
                selected=chosen,
                running=running,
                guiTun=point in ("armed", "return") and case not in matrix.EARLY or use,
                bytesMatch=True,
                prePort=None,
                instance=actual,
                owners=[actual, actual] if actual else [],
                adapters=[actual] if use else [],
                coverage="complete-v4-v6" if use else "baseline",
                system=system,
                ppm=ppm,
                receipts=rows,
            )
        )

    failure = clock[case] if case in matrix.FAULTS else 0
    guard = dict(
        failureMs=failure,
        stoppedMs=(failure or clock["off"]) + 70,
        restoredMs=clock["after"],
        deadlineMs=clock["after"] + 5000,
        timeoutHandled=case == "watchdog-expired",
    )
    return dict(
        case=case,
        timeline=events,
        observations=frames,
        guard=guard,
        originals=all_set("threeOrdinary threeBindings networkRestored"),
        elevation="prompt-denied" if case == "permission-denied" else "verified-admin",
        recovery=dict(
            selectOrdinaryMs=clock["return"] - 2000,
            reloadMs=clock["return"] - 1000,
            disableMs=clock["off"] - 1000,
        ),
    )


def records():
    plans = matrix.inputs()
    previous = ""
    answer = []
    for lane in matrix.LANES:
        counter = itertools.count(1)
        doc = dict(
            format="isolated-native-evidence",
            version=1,
            origin="simulation",
            run=0,
            os="fictional",
            trial=matrix.TRIAL,
            gui="7.25.6",
            core="26.10.10",
            ppmVersion=None if lane == "workbench" else "preview.6",
            lane=lane,
            previous=previous,
            controls=all_set(check.CHECKS),
            precheck=all_set(check.PRECHECK),
            operations=dict(enter=2, reload=1, **{"return": 3}),
            scenarios=[synthesize(lane, c, plans, counter) for c in matrix.cases(lane)],
        )
        answer.append(doc)
        previous = matrix.sha(check.encode(doc))
    return answer


def faults(good):
    """One change per replay. No invalid fixtures are packaged as positive receipts."""

    def change(label, at, path, value):
        altered = deepcopy(good[at])
        entry = altered
        for k in path[:-1]:
            entry = entry[k]
        entry[path[-1]] = value
        return label, at, altered

    for check_name in check.CHECKS.split():
        yield change("missing-" + check_name, 0, ["controls", check_name], False)
    for check_name in check.PRECHECK.split():
        yield change("missing-" + check_name, 0, ["precheck", check_name], False)
    for k, v in [("trial", "other"), ("core", "wrong"), ("gui", "wrong"), ("version", True), ("run", 10)]:
        yield change("wrong-" + k, 0, [k], v)
    base = ["scenarios", 0]
    ordinary, active = [*base, "observations", 1], [*base, "observations", 3]
    for path, v, why in [
        (["timeline", 0, "flow"], True, "validator-flow"),
        (["timeline", 0, "listeners"], [1], "validator-listen"),
        (["timeline", 1, "parent"], "PPM", "wrong-parent"),
        (["timeline", 1, "role"], "front", "front"),
        (["timeline", 1, "untilMs"], 19500, "overlap"),
        (["timeline", 2, "key"], 2, "reused-identity"),
        (["timeline", 1, "listeners"], [12001, 12001], "port-conflict"),
        (["guard", "deadlineMs"], 1, "late-recovery"),
        (["guard", "restoredMs"], 0, "missing-watchdog"),
        (["recovery", "disableMs"], 9, "switch-off-first"),
        (["recovery", "reloadMs"], 8, "reload-before-ordinary"),
        (["originals", "threeBindings"], False, "binding-drift"),
        (["originals", "threeOrdinary"], False, "copy-drift"),
        (["originals", "networkRestored"], False, "network-drift"),
    ]:
        yield change(why, 0, base + path, v)
    yield change("flag-only", 0, ordinary + ["guiTun"], True)
    for k, v in [
        ("guiTun", False),
        ("bytesMatch", False),
        ("selected", 10),
        ("instance", True),
        ("owners", [3, 2]),
        ("running", "ordinary"),
        ("coverage", "partial-v6"),
        ("adapters", []),
        ("adapters", [3, 4]),
        ("adapters", [99]),
        ("prePort", 8080),
        ("receipts", []),
        ("ms", 123),
    ]:
        yield change("native-" + k + "-" + str(v), 0, active + [k], v)
    for k in matrix.FIELDS:
        yield change("residual-" + k, 0, base + ["observations", -1, "system", k], "expected-native")
    path = active + ["receipts", 1]
    for k, value in [
        ("path", "xray-main"),
        ("received", "LC"),
        ("echoed", False),
        ("clientRef", 0),
        ("pathRef", 12345),
        ("receiverRef", 0),
        ("serverRef", 987),
        ("dnsRef", 1),
        ("observations", 2),
        ("accidentalDirect", True),
        ("upstreams", 2),
        ("interfaceOwner", 2),
        ("dnsTrace", "outside"),
        ("systemProxy", True),
        ("secondTun", True),
        ("duplicate", True),
        ("windowMs", 2),
    ]:
        yield change("traffic-" + k, 0, path + ["evidence", k], value)
    for k, value in [("entry", "main"), ("id", 1), ("connection", 1), ("old", 1), ("addressGroup", 8)]:
        yield change("mismatch-" + k, 0, path + [k], value)
    yield change("negative-receipt", 0, active + ["receipts", 2, "evidence", "receiverRef"], 1)
    yield change("dns-missing", 0, active + ["receipts", 10, "evidence", "dnsRef"], 0)
    yield change("block-received", 0, active + ["receipts", 2, "evidence", "received"], "HOME")
    yield change("false-recovery", 0, ["scenarios", 4, "elevation"], "verified-admin")
    yield change("no-stop", 0, ["scenarios", 6, "guard", "stoppedMs"], 999999)
    yield change("post-fault-requests", 0, ["scenarios", 4, "observations", -2, "receipts"], [{}])
    yield change("watchdog", 0, ["scenarios", 8, "guard", "timeoutHandled"], False)
    yield change("wrong-protocol", 0, path + ["evidence", "protocol"], "HY2")
    yield change(
        "hop-unobserved",
        0,
        ["scenarios", 2, "observations", 3, "receipts", 1, "evidence", "observedHopPorts"],
        1,
    )
    yield change(
        "hop-lost",
        0,
        ["scenarios", 2, "observations", 3, "receipts", 1, "evidence", "streamSurvivedHop"],
        False,
    )
    yield change("not-h3", 0, active + ["receipts", 7, "evidence", "h3Response"], False)
    yield change("apps-aliased", 1, active + ["receipts", 2, "evidence", "appInstance"], 21)
    yield change("ppm-different-image", 1, active + ["receipts", 2, "evidence", "appImage"], 7)
    yield change(
        "changed-B-stream", 1, [*base, "observations", 4, "receipts", 4, "evidence", "received"], "closed"
    )
    yield change(
        "app-identity-changed",
        1,
        [*base, "observations", 4, "receipts", 1, "evidence", "appInstance"],
        99,
    )
    for key in ("independent", "sameExecutable", "noTun", "upstreamTrace"):
        yield change("ppm-" + key, 1, active + ["ppm", key], False)
    for key in ("owner", "port"):
        yield change("ppm-port-" + key, 1, active + ["ppm", "ports", "A", key], 2)
    yield change("ppm-recursed", 1, active + ["receipts", 1, "evidence", "interfaceOwner"], 3)
    yield change("ppm-extra-observation", 0, active + ["ppm"], {})
    yield change("ppm-fixed-depends-on-import", 1, active + ["ppm", "imported"], matrix.ORIGINAL)
    yield change("ppm-plan-different", 2, active + ["ppm", "imported"], matrix.UPDATE)
    yield change("ppm-plan-stale", 2, [*base, "observations", 4, "ppm", "update"], matrix.ORIGINAL)
    yield change("ppm-other-version", 2, ["ppmVersion"], "preview.5")
    yield change(
        "ppm-A-changes-C", 1, [*base, "observations", 4, "receipts", 0, "evidence", "received"], "LC"
    )
    yield change(
        "ppm-A-changes-B", 1, [*base, "observations", 4, "receipts", 3, "evidence", "received"], "LC"
    )
    yield change("ppm-no-previous", 2, ["previous"], "")
    yield change(
        "ppm-upstream-fallback",
        1,
        [*base, "observations", 8, "receipts", 1, "evidence", "received"],
        "LC",
    )


if __name__ == "__main__":
    for doc in records():
        print(doc["lane"], matrix.sha(check.encode(doc)))
