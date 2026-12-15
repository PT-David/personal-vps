"""Offline renderer for one LC service and one independent CS stream."""
from ipaddress import IPv4Address, IPv4Network
from secrets import token_urlsafe


def check_port(port):
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("expected a verified unprivileged port")
    return port


def tail(address):
    ip = IPv4Address(address)
    if ip not in IPv4Network("100.64.0.0/10"):
        raise ValueError("expected Tailscale IPv4")
    return str(ip)


def server(bridge, lc, port, credentials="/run/credentials/lc-home-hy2.service"):
    """Use once with the existing local bridge, inside the trusted LC session."""
    inbound, = bridge["inbounds"]
    settings = inbound["settings"]
    if (inbound["protocol"] != "socks" or inbound["listen"] != "127.0.0.1"
            or settings.get("ip") != "127.0.0.1" or settings.get("udp") is not True
            or settings.get("auth") != "password"):
        raise ValueError("unexpected local SOCKS5 service")
    if [item["protocol"] for item in bridge["outbounds"]] != ["blackhole", "vless"]:
        raise ValueError("unexpected egress path")
    account, = settings["accounts"]
    if not account["user"] or not account["pass"]:
        raise ValueError("missing local credentials")
    return {
        "listen": f"{tail(lc)}:{check_port(port)}",
        "tls": {"cert": credentials + "/server.crt", "key": credentials + "/server.key",
                "sniGuard": "strict"},
        "auth": {"type": "password", "password": token_urlsafe(32)},
        "congestion": {"type": "bbr"},
        "outbounds": [{
            "name": "home", "type": "socks5",
            "socks5": {"addr": f"127.0.0.1:{check_port(inbound['port'])}",
                       "username": account["user"], "password": account["pass"]},
        }],
    }


def stream(cs_bind, public_port, cs_ts, lc_ts, backend_port):
    bind = IPv4Address(cs_bind)
    if bind.is_unspecified or bind.is_loopback or bind.is_multicast or tail(cs_ts) == tail(lc_ts):
        raise ValueError("expected distinct local interface and peer addresses")
    return f"""load_module /usr/lib/nginx/modules/ngx_stream_module.so;
worker_processes 1;
pid /run/cs-home-hy2/nginx.pid;
error_log stderr error;
events {{ worker_connections 512; }}
stream {{
    server {{
        listen {bind}:{check_port(public_port)} udp reuseport;
        proxy_bind {tail(cs_ts)};
        proxy_pass {tail(lc_ts)}:{check_port(backend_port)};
        proxy_connect_timeout 5s;
        proxy_timeout 300s;
    }}
}}
"""
