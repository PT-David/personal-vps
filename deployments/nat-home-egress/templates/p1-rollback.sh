#!/bin/sh
# HOME 首装回退。保留私有材料和禁用账户以便恢复。先确认服务仍属于 P1。
set -eu
umask 077
test "$(id -u)" = 0
svc=home-egress
test -f /etc/init.d/home-egress
test -f /etc/home-egress/server.json
test -f /etc/home-egress/lc.json
test "$(sha256sum /opt/home-egress/xray | cut -d' ' -f1)" = "$XRAY_SHA256"
test "$(sha256sum /etc/init.d/home-egress | cut -d' ' -f1)" = "$INIT_SHA256"
if test -L /etc/runlevels/default/home-egress; then
    rc-update del "$svc" default
fi
if rc-service "$svc" status >/dev/null 2>&1; then
    rc-service "$svc" stop
fi
if pidof xray >/dev/null || test -e /run/home-egress.pid; then
    echo "Check service state before moving files" >&2
    exit 1
fi
backup=$(mktemp -d /root/home-egress-recovery.XXXXXX)
mv /etc/init.d/home-egress "$backup/init"
mv /etc/home-egress "$backup/config"
mv /opt/home-egress "$backup/bin"
test -d "$backup/config" && test -x "$backup/bin/xray"
echo "Disabled. Root-only recovery directory retained in /root."
