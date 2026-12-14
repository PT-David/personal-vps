#!/usr/bin/env bash
# 无参数时核验账号及提权。也可传入只读命令。使用已有的私有 lc 配置，
# 或在 Codex 的 Tailscale 运行环境中用 LC 私有变量临时创建配置。
set +x
set -euo pipefail
umask 077
export LC_ALL=C
unset NAT_BOOTSTRAP_PASSWORD
export -n NAT_SSH_HOST NAT_SSH_PORT NAT_SSH_HOSTKEY NAT_SSH_PRIVATE_KEY LC_SSH_CONFIG
export -n LC_SSH_HOST LC_SSH_PORT LC_SSH_USER LC_SSH_HOSTKEY tw_vps_1

check_endpoint() {
    [[ $1 =~ ^[A-Za-z0-9][A-Za-z0-9.-]*$ &&
       $2 =~ ^[1-9][0-9]{0,4}$ && $2 -le 65535 &&
       $3 =~ ^SHA256:[a-zA-Z0-9+/]{43}$ ]] || {
        echo '检查主机名、端口和 SHA256 指纹。' >&2
        exit 2
    }
}
check_endpoint "${NAT_SSH_HOST:?}" "${NAT_SSH_PORT:?}" "${NAT_SSH_HOSTKEY:?}"
: "${NAT_SSH_PRIVATE_KEY:?}"
d=$(mktemp -d /tmp/nat-home.XXXXXXXX)
cleanup() {
    rm -f -- "$d"/{id,config,verify,lc.conf,lc.key,connect.py} "$d"/{nat-home,lc}.{pin,known_hosts}
    rmdir -- "$d"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
# 接受从 Windows 复制的多行 OpenSSH 文本。
NAT_SSH_PRIVATE_KEY=${NAT_SSH_PRIVATE_KEY//$'\r'/}
printf '%s\n' "${NAT_SSH_PRIVATE_KEY%$'\n'}" > "$d/id"
unset NAT_SSH_PRIVATE_KEY
ssh-keygen -y -P '' -f "$d/id" >/dev/null 2>&1 || {
    echo '无法解析专用 OpenSSH 私钥。' >&2
    exit 2
}
printf '%s\n' "$NAT_SSH_HOSTKEY" > "$d/nat-home.pin"
: > "$d/nat-home.known_hosts"
# 每次握手只接纳与独立核验指纹一致的公钥。ORDER 阶段尚无公钥。
cat > "$d/verify" <<'SH'
set -eu
[ "$1" = HOSTNAME ] || exit 0
cd "${0%/*}"
case "$2" in lc|nat-home) ;; *) exit 1 ;; esac
[ "$3" = ssh-ed25519 ] && [ "$4" = "$(cat "$2.pin")" ] || {
    echo "$2 主机指纹不匹配，已停止。" >&2
    exit 1
}
printf '%s %s %s\n' "$2" "$3" "$5" > "$2.known_hosts"
cat "$2.known_hosts"
SH

if [[ -n ${LC_SSH_CONFIG:-} ]]; then
    # 用户提供的可信配置需定义 Host lc，含固定的主机公钥与管理身份。
    [[ $LC_SSH_CONFIG =~ ^/[a-zA-Z0-9_./-]+$ && -f $LC_SSH_CONFIG ]] || exit 2
else
    check_endpoint "${LC_SSH_HOST:?}" "${LC_SSH_PORT:?}" "${LC_SSH_HOSTKEY:?}"
    [[ ${LC_SSH_USER:?} =~ ^[a-zA-Z_][a-zA-Z0-9_-]*$ ]] || exit 2
    printf '%s' "${tw_vps_1:?}" | base64 -d > "$d/lc.key"
    printf '%s\n' "$LC_SSH_HOSTKEY" > "$d/lc.pin"
    : > "$d/lc.known_hosts"
    # 使用环境配置的 VPN CONNECT 入口。将连接交给 OpenSSH，不创建监听端口。
    cat > "$d/connect.py" <<'PY'
import json, socket, sys
from urllib.parse import urlsplit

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
        sys.exit("VPN CONNECT failed")
    conn.setblocking(True)
    with socket.socket(fileno=1) as channel:
        socket.send_fds(channel, [b"\0"], [conn.fileno()])
PY
    LC_SSH_CONFIG="$d/lc.conf"
    cat > "$LC_SSH_CONFIG" <<CFG
Host lc
    HostName $LC_SSH_HOST
    Port $LC_SSH_PORT
    User $LC_SSH_USER
    IdentityFile $d/lc.key
    IdentityAgent none
    HostKeyAlias lc
    HostKeyAlgorithms ssh-ed25519
    UserKnownHostsFile $d/lc.known_hosts
    GlobalKnownHostsFile none
    KnownHostsCommand /bin/sh $d/verify %I %k %t %f %K
    ProxyCommand /usr/bin/python3 $d/connect.py %h %p
    ProxyUseFdpass yes
CFG
fi
unset tw_vps_1
cat > "$d/config" <<CFG
Host *
    LogLevel QUIET
    BatchMode yes
    StrictHostKeyChecking yes
    UpdateHostKeys no
    ForwardAgent no
    ControlPath none
    PreferredAuthentications publickey
    PasswordAuthentication no
    KbdInteractiveAuthentication no
    IdentitiesOnly yes
    ConnectTimeout 12
Host nat-home
    HostName $NAT_SSH_HOST
    Port $NAT_SSH_PORT
    User codex-pilot
    ProxyJump lc
    IdentityFile $d/id
    IdentityAgent none
    HostKeyAlias nat-home
    HostKeyAlgorithms ssh-ed25519
    UserKnownHostsFile $d/nat-home.known_hosts
    GlobalKnownHostsFile none
    KnownHostsCommand /bin/sh $d/verify %I %k %t %f %K
Host lc
    Include $LC_SSH_CONFIG
CFG
if (( $# == 0 )); then
    set -- 'set -eu
        me=$(id -un)
        [ "$me" = codex-pilot ]
        if command -v doas >/dev/null; then uid=$(doas -n id -u)
        else uid=$(sudo -n id -u)
        fi
        [ "$uid" = 0 ]
        printf "user=%s elevated_uid=%s\n" "$me" "$uid"'
fi
ssh -F "$d/config" -T nat-home "$@"
