"""Read-only IP Helper calls. NetLab runs each call in a deadline-bound child."""
import sys
import time

ENTRY_NS = time.monotonic_ns()
TRACE_CHILD = __name__ == "__main__" and "--trace" in sys.argv
if TRACE_CHILD:
    print(f'{{"event":"entry","ns":{ENTRY_NS}}}', flush=True)

import ctypes as c
import ipaddress
import json
import socket
from uuid import UUID


U8, U16, U32, U64 = c.c_uint8, c.c_uint16, c.c_uint32, c.c_uint64
PVOID = c.c_void_p
UP = 1
SOFTWARE_LOOPBACK = 24
INDIRECT_ROUTE = 4  # MIB_IPROUTE_TYPE_INDIRECT


class Guid(c.Structure):
    _fields_ = [("data1", U32), ("data2", U16), ("data3", U16), ("data4", U8 * 8)]


class IfRow(c.Structure):
    # Windows SDK MIB_IF_ROW2. Use fixed-width types, including 16-bit WCHAR.
    _fields_ = [
        ("luid", U64), ("index", U32), ("guid", Guid),
        ("alias", U16 * 257), ("description", U16 * 257),
        ("physical_address_length", U32), ("physical_address", U8 * 32),
        ("permanent_address", U8 * 32), ("mtu", U32), ("type", U32), ("tunnel_type", U32),
        ("media_type", U32), ("physical_medium", U32), ("access_type", U32), ("direction_type", U32),
        ("flags", U8), ("oper_status", U32), ("admin_status", U32), ("media_connect_state", U32),
        ("network_guid", Guid), ("connection_type", U32), ("tx_link_speed", U64), ("rx_link_speed", U64),
        ("in_octets", U64), ("in_ucast_packets", U64), ("in_nucast_packets", U64), ("in_discards", U64),
        ("in_errors", U64), ("in_unknown_protocols", U64), ("in_ucast_octets", U64),
        ("in_mcast_octets", U64), ("in_bcast_octets", U64), ("out_octets", U64),
        ("out_ucast_packets", U64), ("out_nucast_packets", U64), ("out_discards", U64),
        ("out_errors", U64), ("out_ucast_octets", U64), ("out_mcast_octets", U64),
        ("out_bcast_octets", U64), ("out_queue_length", U64),
    ]


class IfTable(c.Structure):
    _fields_ = [("count", U32), ("rows", IfRow * 1)]


class SocketAddress(c.Structure):
    _fields_ = [("address", PVOID), ("length", c.c_int)]


class Gateway(c.Structure):
    pass


Gateway._fields_ = [("length", U32), ("reserved", U32), ("next", c.POINTER(Gateway)), ("socket", SocketAddress)]


class Adapter(c.Structure):
    """IP_ADAPTER_ADDRESSES_LH prefix through FirstGatewayAddress."""
    pass


Adapter._fields_ = [
    ("length", U32), ("index", U32), ("next", c.POINTER(Adapter)), ("name", c.c_char_p),
    ("first_unicast", PVOID), ("first_anycast", PVOID), ("first_multicast", PVOID), ("first_dns", PVOID),
    ("dns_suffix", PVOID), ("description", PVOID), ("friendly_name", PVOID),
    ("physical_address", U8 * 8), ("physical_address_length", U32), ("flags", U32),
    ("mtu", U32), ("if_type", U32), ("oper_status", U32), ("ipv6_index", U32),
    ("zone_indices", U32 * 16), ("first_prefix", PVOID), ("tx_speed", U64), ("rx_speed", U64),
    ("first_wins", PVOID), ("gateway", c.POINTER(Gateway)),
]


class TcpRow(c.Structure):
    _fields_ = [("state", U32), ("local_address", U32), ("local_port", U32),
                ("remote_address", U32), ("remote_port", U32), ("pid", U32)]


class TcpTable(c.Structure):
    _fields_ = [("count", U32), ("rows", TcpRow * 1)]


class IpForwardRow(c.Structure):
    # Windows SDK MIB_IPFORWARDROW, including all five metric DWORDs.
    _fields_ = [("destination", U32), ("mask", U32), ("policy", U32), ("next_hop", U32),
                ("index", U32), ("type", U32), ("protocol", U32), ("age", U32),
                ("next_hop_as", U32), ("metrics", U32 * 5)]


class IpForwardTable(c.Structure):
    _fields_ = [("count", U32), ("rows", IpForwardRow * 1)]


class NativeError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def function(api, name, args, result=U32):
    call = getattr(api, name)
    call.argtypes = args
    call.restype = result
    return call


def counters(api, _port, mark=None):
    get_table = function(api, "GetIfTable2", [c.POINTER(c.POINTER(IfTable))])
    free = function(api, "FreeMibTable", [PVOID], None)
    pointer = c.POINTER(IfTable)()
    started = mark("api_begin") if mark else time.monotonic_ns()
    code = get_table(c.byref(pointer))
    ended = mark("api_end") if mark else time.monotonic_ns()
    if code:
        raise NativeError(code)
    try:
        count = pointer.contents.count
        if count > 65_536:
            raise ValueError("invalid interface count")
        rows = (IfRow * count).from_address(c.addressof(pointer.contents) + IfTable.rows.offset)
        result = []
        for row in rows:
            if row.oper_status != UP:
                continue
            guid = UUID(bytes_le=bytes(row.guid))
            name = bytes(row.alias).decode("utf-16-le", errors="replace").partition("\0")[0]
            scope = "loopback" if row.type == SOFTWARE_LOOPBACK else ("physical" if row.flags & 1 else "virtual")
            result.append({"id": str(guid) if guid.int else f"luid:{row.luid}",
                           "name": name, "index": row.index, "type": row.type,
                           "scope": scope, "rx": row.in_octets, "tx": row.out_octets})
        return {"rows": result, "started_ns": started, "ended_ns": ended}
    finally:
        free(pointer)


def socket_address(address):
    if not address.address or address.length < 8:
        return None
    raw = c.string_at(address.address, min(address.length, 28))
    family = int.from_bytes(raw[:2], "little")
    if family == socket.AF_INET:
        return str(ipaddress.IPv4Address(raw[4:8]))
    if family != socket.AF_INET6 or len(raw) < 28:
        return None
    scope = int.from_bytes(raw[24:28], "little")
    return str(ipaddress.IPv6Address(raw[8:24])) + (f"%{scope}" if scope else "")


def ipv4_default_routes(api):
    result = {"status": "ok", "method": "GetIpForwardTable/IPv4", "rows": []}
    try:
        get = function(api, "GetIpForwardTable", [PVOID, c.POINTER(U32), c.c_int])
        size = U32(16_384)
        code = 122  # ERROR_INSUFFICIENT_BUFFER
        for _ in range(3):
            if not 0 < size.value <= 4 * 1024 * 1024:
                break
            buffer = c.create_string_buffer(size.value)
            code = get(buffer, c.byref(size), False)
            if code != 122:
                break
        if code == 232:  # ERROR_NO_DATA
            return result
        if code:
            return {**result, "status": "failed", "reason": "ip_helper_error", "system_code": code}
        table_bytes = min(c.sizeof(buffer), size.value)
        offset = IpForwardTable.rows.offset
        if table_bytes < offset:
            raise ValueError("invalid route table header")
        count = U32.from_buffer(buffer).value
        if offset + count * c.sizeof(IpForwardRow) > table_bytes:
            raise ValueError("invalid route table size")
        rows = (IpForwardRow * count).from_buffer(buffer, offset)
        # Default destinations have a /0 prefix. Indirect routes have an explicit next hop.
        result["rows"] = [{"index": row.index, "address": socket.inet_ntoa(row.next_hop.to_bytes(4, "little"))}
                          for row in rows if row.destination == row.mask == 0 and row.type == INDIRECT_ROUTE
                          and row.index and row.next_hop]
        return result
    except (OSError, AttributeError, ValueError) as error:
        return {**result, "status": "unavailable", "reason": type(error).__name__,
                "system_code": getattr(error, "winerror", None)}


def gateways(api, _port, mark=None):
    get = function(api, "GetAdaptersAddresses", [U32, U32, PVOID, PVOID, c.POINTER(U32)])
    size = U32(15_000)
    code = 111
    if mark:
        mark("api_begin")
    for _ in range(3):
        if not 0 < size.value <= 4 * 1024 * 1024:
            break
        buffer = c.create_string_buffer(size.value)
        # INCLUDE_GATEWAYS | SKIP_UNICAST | SKIP_ANYCAST | SKIP_MULTICAST | SKIP_DNS_SERVER
        code = get(socket.AF_UNSPEC, 0x80 | 0x0F, None, buffer, c.byref(size))
        if code != 111:
            break
    routes = ipv4_default_routes(api) if code in (0, 232) else None
    if mark:
        mark("api_end")
    if code == 232:  # ERROR_NO_DATA
        return {"rows": [], "routes": routes}
    if code:
        raise NativeError(code)
    pointer = c.cast(buffer, c.POINTER(Adapter))
    result = []
    while pointer:
        row = pointer.contents
        if row.length >= c.sizeof(Adapter) and row.oper_status == UP:
            addresses = []
            gateway = row.gateway
            while gateway:
                entry = gateway.contents
                value = socket_address(entry.socket)
                if value:
                    addresses.append(value)
                gateway = entry.next
            if addresses:
                name = (row.name or b"").decode("ascii", errors="replace").strip("{}").lower()
                result.append({"id": name, "index": row.index or row.ipv6_index, "gateways": addresses})
        pointer = row.next
    return {"rows": result, "routes": routes}


def owners(api, port, mark=None):
    get = function(api, "GetExtendedTcpTable", [PVOID, c.POINTER(U32), c.c_int, U32, U32, U32])
    size = U32(0)
    if mark:
        mark("api_begin")
    code = get(None, c.byref(size), False, socket.AF_INET, 3, 0)  # OWNER_PID_LISTENER
    if code == 0:
        if mark:
            mark("api_end")
        return {"rows": []}
    for _ in range(3):
        if code != 122 or not 0 < size.value <= 8 * 1024 * 1024:
            break
        buffer = c.create_string_buffer(size.value)
        code = get(buffer, c.byref(size), False, socket.AF_INET, 3, 0)
    if mark:
        mark("api_end")
    if code:
        raise NativeError(code)
    count = U32.from_buffer(buffer).value
    if TcpTable.rows.offset + count * c.sizeof(TcpRow) > c.sizeof(buffer):
        raise ValueError("invalid listener table size")
    rows = (TcpRow * count).from_buffer(buffer, TcpTable.rows.offset)
    loopback = int.from_bytes(socket.inet_aton("127.0.0.1"), "little")
    return {"rows": sorted({row.pid for row in rows if row.local_address in (0, loopback)
                            and socket.ntohs(row.local_port & 0xFFFF) == port})}


def read_native(kind, port, mark):
    """Run the verified ABI in the calling process; callers supervise deadlines."""
    try:
        if sys.platform != "win32" or c.sizeof(PVOID) != 8:
            raise ValueError("a 64-bit Windows Python is required for IP Helper queries")
        mark("dll_begin")
        api = c.WinDLL("iphlpapi.dll", winmode=0x0800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
        mark("dll_end")
        result = {"status": "ok", **{"counters": counters, "gateways": gateways, "owners": owners}[kind](api, port, mark)}
        mark("decode_end")
        return result
    except NativeError as error:
        return {"status": "failed", "reason": "ip_helper_error", "system_code": error.code}
    except (OSError, AttributeError, KeyError, ValueError) as error:
        return {"status": "unavailable", "reason": type(error).__name__,
                "system_code": getattr(error, "winerror", None)}


def main():
    def mark(phase):
        stamp = time.monotonic_ns()
        if TRACE_CHILD:
            print(json.dumps({"event": phase, "ns": stamp}), flush=True)
        return stamp

    args = [argument for argument in sys.argv[1:] if argument != "--trace"]
    kind, port = args
    result = read_native(kind, int(port), mark)
    if TRACE_CHILD:
        print(json.dumps({"event": "return", "ns": time.monotonic_ns(), "result": result}), flush=True)
    else:
        print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
