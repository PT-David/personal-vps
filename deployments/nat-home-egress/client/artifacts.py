"""Identity of an individual generated file, independent of the surrounding project snapshot."""

from datetime import datetime

import native_tun
from common import require

BAD = "生成记录和入口不一致，请保留原件并核对历史"


def rule(project, mid):
    mode = project["modes"][mid]
    return project["rule_sets"][mode["rule_set"]]["revision"] if project["schema"] == 4 else 1


def record(project, manifest, version, mid, config):
    if "artifacts" in manifest:
        return manifest["artifacts"][mid]
    return dict(
        version=version, utc=manifest["utc"], revision=rule(project, mid), native=native_tun.kind(config)
    )


def validate(project, info, mid, config):
    import books

    mode = project["modes"][mid]
    if "artifacts" not in info:
        require("tun_of" not in mode, BAD)
        return
    records = info["artifacts"]
    require(isinstance(records, dict) and records.keys() == info["files"].keys(), BAD)
    row = records[mid]
    require(
        set(row) == {"version", "utc", "revision", "native"}
        and books.ID.fullmatch(row["version"])
        and datetime.fromisoformat(row["utc"]).tzinfo is not None
        and type(row["revision"]) is int
        and row["revision"] >= 1
        and row["native"] is native_tun.kind(config),
        BAD,
    )
    if "tun_of" in mode:
        require(row["native"] and records[mode["tun_of"]]["native"] is False, BAD)


def inherit(previous, manifest, version, before, after):
    """Version IDs are immutable origin labels. The complete payload is always in this snapshot."""
    result = {}
    for mid, cfg in after.items():
        result[mid] = (
            record(previous, manifest, version, mid, cfg) if mid in before and before[mid] == cfg else None
        )
    return result


def _dns(configuration):
    # Distinguish an actual change of priority (before/after business rules)
    # from the row-number shift caused by adding a routing-only condition.
    rules = configuration.get("routing", {}).get("rules", [])
    devices = [i for i in configuration.get("inbounds", []) if i["tag"] == "tun"]
    prefix = 5 if devices else 0
    controls = []
    business_seen = False
    for pos, rule in enumerate(rules):
        if pos < prefix:
            if rule.get("outboundTag") == "dns":
                controls.append(("guard", rule))
        elif any(t.startswith("direct-dns") or t == "dns-module" for t in rule.get("inboundTag", [])):
            controls.append(("after" if business_seen else "before", rule))
        else:
            business_seen = True
    return (
        configuration.get("dns"),
        configuration.get("fakedns"),
        [i.get("settings", {}).get("dns") for i in devices],
        controls,
    )


def changes(before, after):
    result = {}
    for mid, cfg in after.items():
        old = before.get(mid)
        previous = old or {}
        new = old is None
        details = dict(
            native=native_tun.kind(cfg),
            added=new,
            entry=previous.get("inbounds") != cfg["inbounds"],
            dns=_dns(previous) != _dns(cfg),
        )
        if details["native"]:
            tun = next(i for i in cfg["inbounds"] if i["tag"] == "tun")
            details["routes"] = native_tun.coverage(tun["settings"].get("autoSystemRoutingTable"))
            details["mtu"] = tun["settings"].get("MTU")
            details["mixed"] = [
                (
                    i["tag"],
                    i.get("sniffing", {}).get("enabled") is True,
                    i.get("sniffing", {}).get("routeOnly") is True,
                )
                for i in cfg["inbounds"]
                if i.get("tag") in ("socks", "socks2")
            ]
        if old:
            require(native_tun.kind(old) == details["native"], "本次操作会改变入口方向，已保留原文件")
        result[mid] = details
    return result
