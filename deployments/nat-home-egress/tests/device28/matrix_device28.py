"""Controlled-lab reference vectors. Read only four pinned public, synthetic handoff files."""

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
TRIAL = "2ec5b1172a11698006852168fa14ac48763d5e38d8e94847983dcdcfc386a527"
TRIALS = (TRIAL, "7d802c5c1a0ab844184aa6e37448c27c3fe1276f22b0383656e0c296fbd94896")
PINS = {
    "ordinary.json": "f493b8fcfab538a0c4bbb755b04102c6655e3ea8d9c026e412b4fb14013aab5e",
    "static-custom.json": "1e30b695f91093ac0648ab5ee3dc97bba8a83d73ef4fa7313c0f2e0670fadf9d",
    "01-original.json": "b40538f13c480c57b385cd2ca05ebc933acc890a9ce9411d6702bbacce2517a5",
    "02-update-A.json": "420867abfea9ddd4c52f155f1f2cd78417888d558dcc696b2365d20c0caf6c67",
}
ORIGINAL, UPDATE = PINS["01-original.json"], PINS["02-update-A.json"]
LANES = ("workbench", "fixed", "exchange")
PROTOCOLS = ("VLESS", "HY2", "HY2-hop", "four")
EARLY = ("permission-denied", "initialization-failed")
LATE = ("reload-failed", "unexpected-exit", "watchdog-expired")
FAULTS = EARLY + LATE
COEXIST = ("native", "change-A", "restore-A", "reload", "stop-A", "A-unavailable", "stop-PPM")
FIELDS = ("adapter", "ip", "routes4", "routes6", "dns", "proxy", "firewall", "wfp", "protections")
MOVED = {"adapter", "ip", "routes4", "routes6", "dns", "wfp"}
BLOCKED = {"denied", "failed", "closed"}


class Rejected(ValueError):
    """Only report field classes. Never print field values supplied by an operator."""


def require(test, why):
    if not test:
        raise Rejected(why)


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def inputs():
    verified = {}
    for name, checksum in PINS.items():
        path = HERE / "inputs" / name
        require(path.is_file() and not path.is_symlink() and path.stat().st_size < 16_384, "缺少固定输入")
        data = path.read_bytes()
        require(sha(data) == checksum, "历史输入摘要不符")
        verified[name] = json.loads(data)
    switches = verified["ordinary.json"]
    require(
        [s["selection"] for s in switches] == [*PROTOCOLS[:3], "VLESS"]
        and all(
            s["oldExitToNewCreationMs"] >= 0
            and s["bothListenersSameInstance"]
            and s["sameParentOnlyMain"]
            and s["activeBytesMatch"]
            and not (s["nativeConfig"] or s["guiTun"] or s["xrayTunSeen"])
            for s in switches
        ),
        "普通版来源不一致",
    )
    for protocol in PROTOCOLS[:3]:
        results = verified["static-custom.json"][protocol]
        require(
            all(
                r["bytesEqual"]
                and r["sameId"]
                and r["port"] in (None, 0)
                and not r["front"]
                and (r["native"] == 1) == (r["shape"] == "native")
                for r in results
            )
            and {r["enabled"] for r in results if r["enabled"] != bool(r["native"])} == {True, False},
            "单记录路径缺少原库对照",
        )
    initial = verified["01-original.json"]
    updated = verified["02-update-A.json"]

    # Only evaluate these hash-pinned, one-rule fixtures. This is not a PPM implementation.
    def routes(doc, mid):
        combo = next(c for c in doc["combinations"] if c["id"] == mid)
        p = next(s["policy"] for s in doc["ruleSets"] if s["id"] == combo["ruleSetId"])
        (rule,) = p["rules"]
        require(rule["enabled"] and rule["domain"] == ["full:example.org"], "方案测试条件变化")
        return rule["outboundTag"], p["default"]

    original = routes(initial, "d" * 32), routes(initial, "e" * 32)
    changed = routes(updated, "d" * 32)
    require(original == (("HOME", "LC"), ("LC", "HOME")) and changed == ("LC", "HOME"), "方案出口变化")
    return original[0], original[1], changed


def cases(lane):
    return PROTOCOLS + FAULTS if lane == "workbench" else (lane,)


def phases(case):
    begin = ("before", "ordinary")
    end = ("return", "off", "after")
    if case in EARLY:
        active = (case,)
    elif case in LATE:
        active = ("armed", "native", case)
    elif case in PROTOCOLS:
        active = ("armed", "native", "reload")
    else:
        active = ("armed", *COEXIST)
    return begin + active + end


def native(phase):
    return phase in COEXIST


def ppm_ports(phase, lane):
    if lane == "workbench" or not native(phase) or phase == "stop-PPM":
        return ()
    return ("B",) if phase == "stop-A" else ("A", "B")


def requests(case, phase, plans):
    """Expected data-plane witnesses. Every row is one new connection unless labeled prior."""

    # endpoint is an anonymous target group, not a real address. 1 deliberately reuses a single IPv4.
    def flow(label, entry, request, action, *, target, addr=1, dns="none", old=False):
        return dict(
            case=label,
            entry=entry,
            input=request,
            destination=target,
            decision=action,
            addressGroup=addr,
            dns=dns,
            old=old,
        )

    if phase == "ordinary":
        yield flow("control-A", "main", "domain", "rule", dns="controlled", target="LC")
        yield flow("control-B", "secondary", "domain", "rule", dns="controlled", target="HOME")
        if case == "four":
            for label in ("JAPAN", "USA"):
                yield flow("control-" + label, "main", "domain", "rule", dns="controlled", target=label)
        return
    if phase == "off":
        yield flow("restored", "main", "domain", "rule", dns="controlled", target="LC")
        return
    if not native(phase):
        return
    # All application C requests below must be no-proxy and traced to the native interface.
    if case in PROTOCOLS + FAULTS:
        if phase == "reload":
            yield flow("old-stream", "device", "tls-sni", "closed", target="none", old=True)
            yield flow("fresh-after-reload", "device", "tls-sni", "rule", target="HOME")
            return
        for label, name, decision, target in (
            ("default-sni", "tls-sni", "default", "LC"),
            ("specified-sni", "tls-sni", "rule", "HOME"),
            ("refused-sni", "tls-sni", "denied", "none"),
            ("http", "http-host", "rule", "HOME"),
            ("numeric", "no-name", "default", "LC"),
            ("udp443", "udp443", "denied", "none"),
            ("udp-control", "udp-other", "rule", "HOME"),
            ("quic-control", "h3-other", "rule", "HOME"),
        ):
            yield flow(label, "device", name, decision, target=target)
        yield flow("v6-name", "device", "tls-sni", "rule", addr=2, target="HOME")
        yield flow("v6-ip", "device", "no-name", "rule", addr=2, target="HOME")
        yield flow("app-resolved", "device", "tls-sni", "rule", dns="controlled", target="HOME")
        yield flow("dns-failure", "device", "dns", "failed", dns="failed", target="none")
        if case == "four":
            for label in ("JAPAN", "USA"):
                yield flow("specified-" + label, "device", "tls-sni", "rule", target=label)
        return
    other = phase in ("reload", "stop-A", "A-unavailable", "stop-PPM")
    yield flow("third-app", "device", "tls-sni", "rule", target="LC" if other else "HOME")
    for role in ("A", "B"):
        port = "ppm-" + role
        unavailable = phase == "stop-PPM" or (role == "A" and phase in ("stop-A", "A-unavailable"))
        if unavailable:
            yield flow(role + "-failure", port, "domain", "failed", target="none")
            continue
        changed = role == "A" and phase == "change-A"
        if case == "fixed":
            target = "JAPAN" if changed else ("LC" if role == "A" else "HOME")
            yield flow(role + "-fixed", port, "no-name", "fixed", target=target)
        else:
            pair = plans[2 if changed else 0] if role == "A" else plans[1]
            yield flow(role + "-org", port, "domain", "rule", target=pair[0], dns="controlled")
            yield flow(role + "-net", port, "domain", "default", target=pair[1], dns="controlled")
            yield flow(role + "-numeric", port, "no-name", "denied", target="none")
            yield flow(role + "-visible", port, "tls-sni", "rule", target=pair[0])
        if phase in ("change-A", "reload"):
            # Keep the B connection intact when only A changes. A can close, or stay on
            # its old path. A new A request is always checked independently above.
            current = "no-name" if case == "fixed" else "domain"
            original = (
                ("LC" if role == "A" else "HOME")
                if case == "fixed"
                else plans[0 if role == "A" else 1][0]
            )
            yield flow(role + "-previous", port, current, "prior", target=original, old=True)
