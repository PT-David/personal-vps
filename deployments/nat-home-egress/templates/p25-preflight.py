"""Abort before listening if the unit lacks cgroup IP filters or its single SOCKS exit."""
import json
from pathlib import Path
from subprocess import check_output, run


def require(ok):
    if not ok:
        raise SystemExit("Check home HY2 prerequisites")


group = Path("/sys/fs/cgroup/system.slice/lc-home-hy2.service")
programs = json.loads(check_output(
    ["/usr/sbin/bpftool", "-j", "cgroup", "show", str(group)], timeout=6))
attached = {item["attach_type"] for item in programs}
require({"cgroup_inet_ingress", "cgroup_inet_egress"} <= attached)
folder = Path("/etc/lc-home-hy2")
data = json.loads((folder / "server.json").read_bytes())
require(set(data) == {"listen", "auth", "tls", "congestion", "outbounds"})
require(data["auth"]["type"] == "password" and len(data["auth"]["password"]) >= 32)
require(data["tls"]["sniGuard"] == "strict")
out, = data["outbounds"]
require(out["type"] == "socks5")
bridge = json.loads(Path("/etc/lc-home-egress/bridge.json").read_bytes())
inbound, = bridge["inbounds"]
require(inbound["listen"] == "127.0.0.1" and inbound["protocol"] == "socks")
require(inbound["settings"]["auth"] == "password" and inbound["settings"]["udp"] is True)
account, = inbound["settings"]["accounts"]
require(out["socks5"] == {"addr": f"127.0.0.1:{inbound['port']}",
                           "username": account["user"], "password": account["pass"]})
check = ["/usr/bin/openssl", "x509", "-in", str(folder / "server.crt"), "-noout", "-checkend"]
require(run(check + ["0"], capture_output=True, timeout=5).returncode == 0)
if run(check + [str(30 * 86400)], capture_output=True, timeout=5).returncode:
    import sys
    print("Renew home HY2 certificate and distribute the new pin", file=sys.stderr)
