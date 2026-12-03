import ctypes as c
import ipaddress
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import windows_native as native
from gateway import select_gateway


def gateway_row(identity, index, *addresses):
    return {"id": identity, "index": index, "gateways": list(addresses)}


def route(index, address):
    return {"index": index, "address": address}


def current_gateways(*rows, routes=()):
    return {"status": "ok", "rows": list(rows),
            "routes": {"status": "ok", "method": "GetIpForwardTable/IPv4", "rows": list(routes)}}


def interface(identity, index, name, scope="physical", kind=71):
    return {"id": identity, "index": index, "name": name, "scope": scope, "type": kind, "rx": 10, "tx": 20}


def current_interfaces(*rows):
    return {"status": "ok", "rows": list(rows), "started_ns": 10, "ended_ns": 11}


WIFI = interface("wifi", 7, "Wi-Fi")
LAN = interface("lan", 5, "Ethernet", kind=6)
TUN = interface("tun", 3, "Tunnel", "virtual", 131)


class GatewaySelectionTests(unittest.TestCase):
    def test_tunnel_first_does_not_override_verified_wifi_default_route(self):
        gateways = current_gateways(gateway_row("tun", 3, "0.0.0.0", "10.1.0.1"),
                                    gateway_row("{WIFI}", 7, "192.168.1.1"),
                                    routes=[route(3, "10.1.0.1"), route(7, "192.168.1.1")])
        result = select_gateway(gateways, current_interfaces(TUN, WIFI))
        self.assertEqual((result["status"], result["reason"], result["address"]),
                         ("selected", "verified_physical_default_route", "192.168.1.1"))
        self.assertEqual(result["interface"], {"id": "wifi", "index": 7, "name": "Wi-Fi"})
        self.assertEqual([(entry["address"], entry["reason"]) for entry in result["candidates"]],
                         [("10.1.0.1", "non_physical_interface"), ("192.168.1.1", "verified_physical_default_route")])

    def test_multiple_physical_default_gateways_are_ambiguous(self):
        gateways = current_gateways(gateway_row("wifi", 7, "192.168.1.1"), gateway_row("lan", 5, "10.4.0.1"),
                                    routes=[route(7, "192.168.1.1"), route(5, "10.4.0.1")])
        result = select_gateway(gateways, current_interfaces(WIFI, LAN))
        self.assertEqual((result["status"], result["reason"], result["address"], result["interface"]),
                         ("unknown", "multiple_physical_default_routes", None, None))
        self.assertEqual({entry["address"] for entry in result["candidates"]}, {"192.168.1.1", "10.4.0.1"})

    def test_only_present_native_default_and_matching_adapter_allow_selection(self):
        rows = (gateway_row("wifi", 7, "192.168.1.1"), gateway_row("lan", 5, "10.4.0.1"))
        cases = (([route(7, "192.168.1.1")], "selected", "192.168.1.1"),
                 ([route(5, "10.4.0.1")], "selected", "10.4.0.1"),
                 ([route(5, "192.168.1.1")], "unknown", None),
                 ([route(7, "192.168.1.1"), route(5, "10.4.0.2")], "unknown", None),
                 ([], "unknown", None))
        for routes, status, address in cases:
            with self.subTest(routes=routes):
                result = select_gateway(current_gateways(*rows, routes=routes), current_interfaces(WIFI, LAN))
                self.assertEqual((result["status"], result["address"]), (status, address))

    def test_interface_index_reuse_does_not_validate_a_stale_gateway(self):
        gateways = current_gateways(gateway_row("old-wifi", 7, "192.168.1.1"), routes=[route(7, "192.168.1.1")])
        result = select_gateway(gateways, current_interfaces(WIFI))
        self.assertEqual((result["status"], result["reason"], result["address"]), ("unknown", "interface_unverified", None))

    def test_ipv6_only_and_invalid_ipv4_destinations_have_no_probe_target(self):
        for addresses in (("fe80::1%7",), ("0.0.0.0", "0.5.6.7", "127.2.0.1", "224.0.0.1",
                                          "255.255.255.255", "192.168.blah", "::ffff:192.168.1.1")):
            with self.subTest(addresses=addresses):
                gateways = current_gateways(gateway_row("wifi", 7, *addresses),
                                            routes=[route(7, address) for address in addresses])
                result = select_gateway(gateways, current_interfaces(WIFI))
                self.assertEqual((result["status"], result["reason"], result["address"], result["candidates"]),
                                 ("not_found", "no_valid_ipv4_gateway", None, []))

    def test_native_tunnel_type_blocks_probe_even_with_hardware_flag(self):
        gateways = current_gateways(gateway_row("tun", 3, "10.1.0.1"), routes=[route(3, "10.1.0.1")])
        result = select_gateway(gateways, current_interfaces({**TUN, "scope": "physical"}))
        self.assertEqual((result["status"], result["reason"], result["address"]),
                         ("not_found", "no_physical_gateway", None))

    def test_missing_or_failed_native_evidence_keeps_candidate_and_reason(self):
        gateways = current_gateways(gateway_row("wifi", 7, "192.168.1.1"))
        failed = {"status": "failed", "system_code": 5, "rows": []}
        cases = (({**gateways, "routes": failed}, current_interfaces(WIFI), "unavailable", "route_query_unavailable"),
                 ({"status": "ok", "rows": gateways["rows"]}, current_interfaces(WIFI), "unknown", "default_route_unverified"),
                 (gateways, failed, "unavailable", "interface_query_unavailable"))
        for gateway_query, counter_query, status, reason in cases:
            with self.subTest(reason=reason):
                result = select_gateway(gateway_query, counter_query)
                self.assertEqual((result["status"], result["reason"], result["address"]), (status, reason, None))
                self.assertEqual([entry["address"] for entry in result["candidates"]], ["192.168.1.1"])
        for query, status, reason in ((failed, "unavailable", "gateway_query_unavailable"),
                                      ({"status": "not_applicable"}, "not_applicable", "platform_not_applicable")):
            result = select_gateway(query, current_interfaces(WIFI))
            self.assertEqual((result["status"], result["reason"], result["address"]), (status, reason, None))


class NativeGatewayTests(unittest.TestCase):
    def route_table(self, *rows, count=None):
        def row_bytes(destination, mask, gateway, index, kind):
            return (socket.inet_aton(destination) + socket.inet_aton(mask) + bytes(4) + socket.inet_aton(gateway)
                    + struct.pack("<10I", index, kind, 3, 1, 0, 30, 0, 0, 0, 0))

        payload = struct.pack("<I", len(rows) if count is None else count) + b"".join(row_bytes(*row) for row in rows)

        def read(buffer, size, ordered):
            self.assertFalse(ordered)
            length = c.cast(size, c.POINTER(native.U32)).contents
            if length.value < len(payload):
                length.value = len(payload)
                return 122
            c.memmove(buffer, payload, len(payload))
            length.value = len(payload)
            return 0

        class IpHelper:
            pass

        api = IpHelper()
        api.GetIpForwardTable = read
        return api

    def test_native_table_accepts_only_indirect_ipv4_default_route_with_index(self):
        api = self.route_table(("0.0.0.0", "0.0.0.0", "172.19.51.1", 7, 4),
                               ("0.0.0.0", "0.0.0.0", "10.1.0.1", 3, 3),
                               ("0.0.0.0", "128.0.0.0", "10.1.0.1", 3, 4),
                               ("192.0.2.0", "255.255.255.0", "172.19.51.2", 7, 4),
                               ("0.0.0.0", "0.0.0.0", "172.19.51.3", 7, 2),
                               ("0.0.0.0", "0.0.0.0", "0.0.0.0", 5, 4),
                               ("0.0.0.0", "0.0.0.0", "172.19.51.4", 0, 4))
        self.assertEqual(native.ipv4_default_routes(api),
                         {"status": "ok", "method": "GetIpForwardTable/IPv4", "rows": [route(7, "172.19.51.1")]})

    def test_native_table_declines_count_past_reported_buffer(self):
        result = native.ipv4_default_routes(self.route_table(count=2))
        self.assertEqual((result["status"], result["rows"]), ("unavailable", []))

    def test_adapter_observations_survive_a_route_api_error(self):
        address = c.create_string_buffer(struct.pack("<HH", socket.AF_INET, 0) + socket.inet_aton("192.168.1.1") + bytes(8))
        gateway = native.Gateway()
        gateway.socket = native.SocketAddress(c.addressof(address), 16)
        adapter = native.Adapter()
        adapter.length = c.sizeof(adapter)
        adapter.index = 7
        adapter.name = b"{WIFI}"
        adapter.oper_status = 1
        adapter.gateway = c.pointer(gateway)

        def read(_family, _flags, _reserved, buffer, _size):
            c.memmove(buffer, c.byref(adapter), c.sizeof(adapter))
            return 0

        class IpHelper:
            GetAdaptersAddresses = staticmethod(read)
            GetIpForwardTable = staticmethod(lambda _buffer, _size, _order: 5)

        result = native.gateways(IpHelper(), 0)
        self.assertEqual(result["rows"], [gateway_row("wifi", 7, "192.168.1.1")])
        self.assertEqual((result["routes"]["status"], result["routes"]["system_code"]), ("failed", 5))

    @unittest.skipUnless(sys.platform == "win32" and c.sizeof(c.c_void_p) == 8, "requires 64-bit Windows")
    def test_real_windows_read_only_sample(self):
        def reference_defaults():
            command = Path(os.environ["SystemRoot"]) / "System32" / "route.exe"
            result = subprocess.run([str(command), "PRINT", "-4"], capture_output=True, timeout=10, check=True)
            addresses = set()
            for line in result.stdout.decode("ascii", errors="replace").splitlines():
                fields = line.split()
                if len(fields) == 5 and fields[:2] == ["0.0.0.0", "0.0.0.0"]:
                    try:
                        address = ipaddress.IPv4Address(fields[2])
                    except ipaddress.AddressValueError:
                        continue
                    if not address.is_unspecified:
                        addresses.add(str(address))
            return addresses

        reference = reference_defaults()
        gateways = native.read_native("gateways", 0, lambda _: 10)
        counters = native.read_native("counters", 0, lambda _: 10)
        stable_routes = reference & reference_defaults()
        self.assertEqual((gateways["status"], counters["status"]), ("ok", "ok"))
        native_routes = gateways["routes"]
        self.assertEqual(native_routes["status"], "ok")
        actual = {item["address"] for item in native_routes["rows"]}
        self.assertTrue(stable_routes <= actual, "native decoder missed an active default next hop")
        sampled = select_gateway(gateways, counters)
        if sampled["status"] == "selected":
            selected = sampled["interface"]
            self.assertTrue(route(selected["index"], sampled["address"]) in native_routes["rows"],
                            "selected interface and next hop must match the native routing table")
            self.assertTrue(any(item["id"] == selected["id"] and item["index"] == selected["index"]
                                and item["scope"] == "physical" for item in counters["rows"]))
        else:
            self.assertIn(sampled["status"], {"unknown", "not_found"})
            self.assertIsNone(sampled["address"])
        print(f"Windows IPv4 gateway sample recorded {len(actual)} native default next hops, "
              f"{len(stable_routes)} independently observed, selection {sampled['status']} ({sampled['reason']}).")
