"""Single IPv4 echo using the Windows IP Helper API."""
import ctypes as c
import ipaddress
import struct

from windows_native import function


def classify_reply(count, buffer, last_error):
    if count:
        # Address, Status and RoundTripTime have the same layout in both reply ABIs.
        _, status, measured_ms = struct.unpack_from("<III", buffer)
    else:
        status, measured_ms = last_error, None
    if count and status == 0:
        return {"status": "ok", "rtt_ms": measured_ms, "icmp_code": 0, "icmp_evidence": "echo_reply"}
    if status == 11010:  # IP_REQ_TIMED_OUT
        return {"status": "no_reply", "icmp_code": status, "icmp_evidence": "no_reply"}
    return {"status": "failed", "icmp_code": status, "error": f"IP Helper {status}",
            "icmp_evidence": "icmp_error_reply" if count else "api_error"}


def echo_ipv4(address, timeout_ms=800):
    """Call only for a single, known IPv4 endpoint; no options or DNS lookup."""
    ip = ipaddress.ip_address(address)
    if ip.version != 4:
        return {"status": "not_applicable"}
    try:
        api = c.WinDLL("iphlpapi.dll", use_last_error=True, winmode=0x0800)
        open_handle = function(api, "IcmpCreateFile", [], c.c_void_p)
        close_handle = function(api, "IcmpCloseHandle", [c.c_void_p], c.c_int)
        send = function(api, "IcmpSendEcho", [c.c_void_p, c.c_uint32, c.c_void_p, c.c_uint16,
                                              c.c_void_p, c.c_void_p, c.c_uint32, c.c_uint32])
        reply = c.create_string_buffer(128)
        data = c.create_string_buffer(b"NetLab")
        handle = open_handle()
    except (AttributeError, OSError) as error:
        return {"status": "unavailable", "error": type(error).__name__, "icmp_evidence": "api_error"}
    if handle is None or handle == c.c_void_p(-1).value:
        code = c.get_last_error()
        return {"status": "unavailable", "error": f"IP Helper {code}", "icmp_code": code, "icmp_evidence": "api_error"}
    try:
        c.set_last_error(0)
        count = send(handle, int.from_bytes(ip.packed, "little"), data, len(data) - 1,
                     None, reply, len(reply), timeout_ms)
        return classify_reply(count, reply, c.get_last_error())
    finally:
        close_handle(handle)
