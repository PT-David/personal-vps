"""Render only explicitly allocated UDP listeners. No ranges, implicit binds or DNS."""
from ipaddress import IPv4Address, IPv4Network


def render_stream(bind, local_ts, backend_ts, groups, destinations, reserved):
    if set(groups) != {"lc", "home"} or set(destinations) != set(groups):
        raise ValueError("two named groups required")
    if len(set(destinations.values())) != 2:
        raise ValueError("distinct backends required")
    ts = IPv4Network("100.64.0.0/10")
    if local_ts == backend_ts or any(IPv4Address(a) not in ts for a in (local_ts, backend_ts)):
        raise ValueError("check private route")
    ip = IPv4Address(bind)
    if ip.is_unspecified or ip.is_loopback or ip.is_multicast:
        raise ValueError("use one verified interface address")
    used = set(reserved)
    lines = ["load_module /usr/lib/nginx/modules/ngx_stream_module.so;", "worker_processes 1;",
             "pid /run/cs-hy2-hop/nginx.pid;", "error_log stderr error;",
             "events { worker_connections 1024; }", "stream {"]
    for key in ("lc", "home"):
        if not 3 <= len(groups[key]) <= 5:
            raise ValueError("unexpected listener count")
        backend = destinations[key]
        if type(backend) is not int or not 1 <= backend <= 65535:
            raise ValueError("invalid backend")
        for port in groups[key]:
            if type(port) is not int or not 1024 <= port <= 65535 or port in used:
                raise ValueError("listener conflict")
            used.add(port)
            lines.extend(["    server {", f"        listen {ip}:{port} udp reuseport;",
                          f"        proxy_bind {local_ts};", f"        proxy_pass {backend_ts}:{backend};",
                          "        proxy_connect_timeout 5s;", "        proxy_timeout 90s;", "    }"])
    return "\n".join(lines + ["}", ""])
