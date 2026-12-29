"""Pure planning for opt-in HTTPS IPv4 checks. No HTTP, DNS or process access here."""

import re

import egress

# Only these public, literal hostnames can become request destinations. Never trust a
# hostname from an imported rule or an arbitrary profile. A station is optional.
LEGACY = {"LC": "ipv4.icanhazip.com", "HOME": "api.ipify.org"}
EXTRA = ("checkip.amazonaws.com", "v4.ident.me", "ipv4.seeip.org", "api4.ipify.org", "ipv4.ip.sb")
HOSTS = (*LEGACY.values(), *EXTRA)


def targets(view):
    """Assign only business exits used by this rule set, not the whole project library."""
    # Registry dictionary order can change after a canonical JSON round-trip.
    # Keep the familiar two rows, then walk references in the order users see them.
    needed = egress.uses(view)
    used = [k for k in LEGACY if k in needed] + [k for k in needed if k not in LEGACY]
    result = {tag: LEGACY[tag] for tag in used if tag in LEGACY}
    # Preserve an existing assignment even after a later edit changes ID/order.
    for row in view["rules"]:
        tag = row["outboundTag"]
        if tag not in used or tag in result or not row.get("enabled") or row.get("ruleType") == 2:
            continue
        for domain in EXTRA:
            if row.get("domain") == ["full:" + domain] and domain not in result.values():
                result[tag] = domain
                break
    pool = iter(host for host in EXTRA if host not in result.values())
    for tag in sorted(set(used) - result.keys()):
        result[tag] = next(pool, None)
    return {tag: result[tag] for tag in used}


def disjoint(branch, domain):
    """Only skip demonstrably unrelated branches for this SOCKS hostname, TCP/443."""
    if "network" in branch and "tcp" not in branch["network"].split(","):
        return True
    if branch.get("inboundTag") and "socks" not in branch["inboundTag"]:
        return True
    port = branch.get("port")
    if port and re.fullmatch(r"[0-9]{1,5}(-[0-9]{1,5})?(,[0-9]{1,5}(-[0-9]{1,5})?)*", port):
        ranges = [list(map(int, part.split("-"))) for part in port.split(",")]
        if all(0 <= r[0] <= r[-1] <= 65535 and not r[0] <= 443 <= r[-1] for r in ranges):
            return True
    if not branch.get("domain"):
        return False  # Includes IP, process, and opaque conditions.
    for raw in branch["domain"]:
        kind, sep, part = raw.partition(":")
        if not sep:
            kind, part = "keyword", raw
        if kind not in ("full", "domain", "keyword") or not re.fullmatch(r"[a-zA-Z0-9_.-]+", part):
            return False
        part = part.lower().rstrip(".")
        if not part or domain == part:
            return False
        if (kind == "domain" and domain.endswith("." + part)) or (kind == "keyword" and part in domain):
            return False
    return True


def proof(indexed, assigned):
    """Return compiled positions and the first possible blocker with its GUI row number."""
    ready, conflicts = {}, {}
    for tag, domain in assigned.items():
        if not domain:
            continue
        expected = dict(type="field", domain=["full:" + domain], outboundTag=tag)
        for position, (number, branch) in enumerate(indexed, 1):
            if branch == expected:
                ready[tag] = position
                break
            if not disjoint(branch, domain):
                conflicts[tag] = (number, branch["outboundTag"])
                break
    return ready, conflicts
