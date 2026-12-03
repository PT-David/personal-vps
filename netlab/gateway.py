"""Select a local IPv4 ICMP target from current Windows interface and route evidence."""
from ipaddress import IPv4Address


# Windows IF_TYPE_SOFTWARE_LOOPBACK, IF_TYPE_PROP_VIRTUAL and IF_TYPE_TUNNEL.
NON_PHYSICAL_TYPES = {24, 53, 131}
VERIFIED = "verified_physical_default_route"


def valid_ipv4(value):
    if not isinstance(value, str):
        return None
    try:
        address = IPv4Address(value)
    except ValueError:
        return None
    if address.packed[0] == 0 or address.is_loopback or address.is_multicast or address.is_reserved:
        return None
    return str(address)


def interface_id(row):
    value = row.get("id")
    return value.strip("{}").lower() if isinstance(value, str) else ""


def interface_scope(row):
    scope = row.get("scope")
    kind = row.get("type")
    if scope in ("virtual", "loopback") or type(kind) is int and kind in NON_PHYSICAL_TYPES:
        return "non_physical"
    if scope == "physical" and type(kind) is int and kind > 0:
        return "physical"
    return None


def select_gateway(gateways_query, counters_query):
    """Require a unique indirect IPv4 default hop on an active hardware interface."""
    candidates = []

    def result(status, reason, selected=None):
        return {"status": status, "reason": reason, "address": selected["address"] if selected else None,
                "interface": selected["interface"] if selected else None, "candidates": candidates}

    gateway_status = gateways_query.get("status")
    if gateway_status == "not_applicable":
        return result("not_applicable", "platform_not_applicable")
    if gateway_status != "ok":
        return result("unavailable", "gateway_query_unavailable")

    counters_available = counters_query.get("status") == "ok"
    interfaces = counters_query.get("rows", []) if counters_available else []
    by_index = {row["index"]: row for row in interfaces if row.get("index")}
    routing = gateways_query.get("routes") or {}
    routes_available = routing.get("status") == "ok" and isinstance(routing.get("rows"), list)
    routes = routing["rows"] if routes_available else []
    defaults = {(row["index"], address) for row in routes
                if row.get("index") and (address := valid_ipv4(row.get("address")))}

    seen = set()
    for adapter in gateways_query.get("rows", []):
        identity, index = interface_id(adapter), adapter.get("index")
        link = by_index.get(index, {})
        # Indexes can be reused, so the snapshots must also agree on adapter identity.
        scope = interface_scope(link) if identity and identity == interface_id(link) else None
        for value in adapter.get("gateways", []):
            address = valid_ipv4(value)
            key = identity, index, address
            if address is None or key in seen:
                continue
            seen.add(key)
            if scope == "physical":
                reason = VERIFIED if (index, address) in defaults else "default_route_unverified"
            elif scope == "non_physical":
                reason = "non_physical_interface"
            else:
                reason = "interface_unverified"
            interface = {"id": identity or None, "index": index, "name": link.get("name") if scope else None}
            candidates.append({"address": address, "interface": interface, "reason": reason})

    if not candidates:
        return result("not_found", "no_valid_ipv4_gateway")
    if not counters_available:
        return result("unavailable", "interface_query_unavailable")
    if all(item["reason"] == "non_physical_interface" for item in candidates):
        return result("not_found", "no_physical_gateway")
    if routing and not routes_available:
        return result("unavailable", "route_query_unavailable")

    verified = [item for item in candidates if item["reason"] == VERIFIED]
    if len(verified) > 1:
        return result("unknown", "multiple_physical_default_routes")
    if verified:
        selected = verified[0]
        pair = selected["interface"]["index"], selected["address"]
        # Other default hops must be accounted for as non-physical before choosing one.
        if all((index, address) == pair or interface_scope(by_index.get(index, {})) == "non_physical"
               for index, address in defaults):
            return result("selected", VERIFIED, selected)
    if any(item["reason"] == "interface_unverified" for item in candidates):
        return result("unknown", "interface_unverified")
    return result("unknown", "default_route_unverified")
