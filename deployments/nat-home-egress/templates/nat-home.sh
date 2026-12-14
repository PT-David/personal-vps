#!/usr/bin/env bash
# 无参数时只验证 HOME 账号和免交互提权。连接参数仅取自私有 JSON。
set +x
set -euo pipefail
umask 077
export LC_ALL=C
unset NAT_BOOTSTRAP_PASSWORD NAT_SSH_PRIVATE_KEY
d=$(mktemp -d /tmp/nat-home.XXXXXXXX)
cleanup() {
    rm -f -- "$d"/{config,verify,connect.py} "$d"/{nat-home,lc}.{key,pin,known_hosts}
    rmdir -- "$d"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

/usr/bin/python3 -I - "$d" <<'PY'
import base64
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys

directory = Path(sys.argv[1])
identities = {"lc": "tw_vps_1", "nat-home": "tw_nat_1"}


def required(name):
    value = os.environ.pop(name, "")
    if not value.strip():
        sys.exit(f"Missing {name}")
    return value


def unique_object(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError
    return result


def valid_host(alias, host):
    if not isinstance(host, str) or len(host) > 253:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        labels = host.split(".")
        if len(labels) < 2 or not re.search(r"[A-Za-z]", labels[-1]):
            return False
        if not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", x)
                   for x in labels):
            return False
        # Only a full MagicDNS name may replace the LC Tailscale IPv4 address.
        return alias == "nat-home" or (len(labels) >= 4 and host.lower().endswith(".ts.net"))
    return (alias == "lc" and address.version == 4 and address.packed[0] == 100
            and 64 <= address.packed[1] <= 127)


def validate(alias, entry):
    if not isinstance(entry, dict) or set(entry) != {"HostName", "Port", "User", "HostKeySHA256"}:
        raise ValueError
    if not valid_host(alias, entry["HostName"]):
        raise ValueError
    port, user, pin = entry["Port"], entry["User"], entry["HostKeySHA256"]
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError
    if not isinstance(user, str) or not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", user):
        raise ValueError
    if alias == "nat-home" and user != "codex-pilot":
        raise ValueError
    if not isinstance(pin, str) or not re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}", pin):
        raise ValueError
    digest = base64.b64decode(pin[7:] + "=", validate=True)
    if base64.b64encode(digest).decode().rstrip("=") != pin[7:]:
        raise ValueError


try:
    profile = json.loads(required("VPS_SSH_PROFILE"), object_pairs_hook=unique_object)
    if not isinstance(profile, dict) or profile.keys() != identities.keys():
        raise ValueError
    for alias in identities:
        validate(alias, profile[alias])
    if profile["lc"]["HostKeySHA256"] == profile["nat-home"]["HostKeySHA256"]:
        raise ValueError
except (ValueError, RecursionError):
    sys.exit("Invalid VPS_SSH_PROFILE: check both aliases, fields and fingerprints")


def install_key(alias, name):
    # Preserve the vault's original OpenSSH text or its single base64 wrapper.
    path = directory / (alias + ".key")
    try:
        raw = required(name).strip().encode("ascii")
        header = b"-----BEGIN OPENSSH PRIVATE KEY-----"
        if not raw.startswith(header):
            raw = base64.b64decode(b"".join(raw.split()), validate=True).strip()
        raw = raw.replace(b"\r\n", b"\n")
        if not raw.startswith(header + b"\n") or not raw.endswith(b"-----END OPENSSH PRIVATE KEY-----"):
            raise ValueError
        path.write_bytes(raw + b"\n")
        pub = subprocess.run(["ssh-keygen", "-y", "-P", "", "-f", path],
                             stdin=subprocess.DEVNULL, capture_output=True, check=True,
                             env={"PATH": "/usr/bin:/bin"}).stdout.split()
        if len(pub) < 2 or pub[0] != b"ssh-ed25519":
            raise ValueError
        return pub[1]
    except (ValueError, subprocess.CalledProcessError):
        sys.exit(f"Invalid Ed25519 key in {name}")


keys = {install_key(alias, name) for alias, name in identities.items()}
if len(keys) != len(identities):
    sys.exit("LC and HOME require distinct identities")

config = f"""Host *
    LogLevel QUIET
    BatchMode yes
    StrictHostKeyChecking yes
    HostKeyAlgorithms ssh-ed25519
    FingerprintHash sha256
    GlobalKnownHostsFile none
    KnownHostsCommand /bin/sh {directory}/verify %I %k %t %f %K
    UpdateHostKeys no
    ForwardAgent no
    IdentityAgent none
    IdentitiesOnly yes
    ControlPath none
    PreferredAuthentications publickey
    PasswordAuthentication no
    KbdInteractiveAuthentication no
    ConnectionAttempts 1
    ConnectTimeout 15
"""
for alias, entry in profile.items():
    (directory / (alias + ".pin")).write_text(entry["HostKeySHA256"] + "\n")
    (directory / (alias + ".known_hosts")).touch()
    config += f"""Host {alias}
    HostName {entry['HostName']}
    Port {entry['Port']}
    User {entry['User']}
    HostKeyAlias {alias}
    IdentityFile {directory}/{alias}.key
    UserKnownHostsFile {directory}/{alias}.known_hosts
"""
    if alias == "lc":
        config += f"""    ProxyCommand /usr/bin/python3 -I {directory}/connect.py %h %p
    ProxyUseFdpass yes
"""
    else:
        config += "    ProxyJump lc\n"
(directory / "config").write_text(config)
PY
unset VPS_SSH_PROFILE tw_vps_1 tw_nat_1

# 仅接纳对应别名的已核验主机密钥，ORDER 阶段尚无公钥。
cat > "$d/verify" <<'SH'
set -eu
[ "$1" = HOSTNAME ] || exit 0
cd "${0%/*}"
case "$2" in lc|nat-home) ;; *) exit 1 ;; esac
[ "$3" = ssh-ed25519 ] && [ "$4" = "$(cat "$2.pin")" ] || {
    echo "$2 host key mismatch" >&2
    exit 1
}
printf '%s %s %s\n' "$2" "$3" "$5" > "$2.known_hosts"
cat "$2.known_hosts"
SH

# %h 为已验证的 HostName。通过云环境的 VPN CONNECT 交给 SSH，不监听本地端口。
cat > "$d/connect.py" <<'PY'
import json
import socket
import sys
from urllib.parse import urlsplit

try:
    with open("/etc/codex/network-policy.json") as policy:
        proxy = urlsplit(json.load(policy)["tcp_connect_proxy"])
    if proxy.scheme != "http" or not proxy.hostname or not proxy.port:
        sys.exit("VPN CONNECT configuration unavailable")
    target = sys.argv[1] + ":" + sys.argv[2]
    with socket.create_connection((proxy.hostname, proxy.port), timeout=10) as conn:
        conn.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode("ascii"))
        response = bytearray()
        while not response.endswith(b"\r\n\r\n"):
            chunk = conn.recv(1)
            if not chunk or len(response) >= 16384:
                sys.exit("Invalid VPN response")
            response.extend(chunk)
        if response.split(None, 2)[1:2] != [b"200"]:
            sys.exit("VPN CONNECT rejected")
        conn.setblocking(True)
        with socket.socket(fileno=1) as channel:
            socket.send_fds(channel, [b"\0"], [conn.fileno()])
except (OSError, ValueError, KeyError, TypeError):
    sys.exit("VPN CONNECT unavailable")
PY

if (( $# == 0 )); then
    set -- 'set -eu
        me=$(id -un)
        [ "$me" = codex-pilot ]
        uid=$(doas -n id -u)
        [ "$uid" = 0 ]
        printf "user=%s elevated_uid=%s\n" "$me" "$uid"'
fi
ssh -F "$d/config" -T nat-home "$@"
