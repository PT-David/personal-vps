#!/bin/sh
# HOME 专用。只用于第一次安装。由 root 在私有暂存目录执行。
set -eu
umask 077
test "$(id -u)" = 0
test "$(stat -c '%u:%a' .)" = "0:700"
test "$(sha256sum xray | cut -d' ' -f1)" = "$XRAY_SHA256"
for f in server.json lc.json home-egress.initd; do
    test -s "$f" && test ! -L "$f" || exit 1
done
svc=home-egress
conf=/etc/home-egress
bin=/opt/home-egress
init=/etc/init.d/home-egress
for f in "$init" "$bin" "$conf" /etc/runlevels/default/home-egress /run/home-egress.pid; do
    if test -e "$f" || test -L "$f"; then exit 1; fi
done
if id "$svc" >/dev/null 2>&1 || grep -q "^$svc:" /etc/group; then exit 1; fi
created_group=0
created_user=0
undo() {
    if test -x "$init"; then
        if rc-service "$svc" status >/dev/null 2>&1; then
            rc-service "$svc" stop || return 1
        fi
        if test -L /etc/runlevels/default/home-egress; then rc-update del "$svc" default; fi
    fi
    rm -f "$init" "$bin/xray" "$conf/server.json" "$conf/lc.json"
    rmdir "$conf" "$bin" 2>/dev/null || :
    if test "$created_user" = 1; then deluser "$svc"; fi
    if test "$created_group" = 1 && grep -q "^$svc:" /etc/group; then delgroup "$svc"; fi
}
trap undo EXIT
trap 'exit 1' HUP INT TERM
addgroup -S "$svc"
created_group=1
adduser -S -D -H -G "$svc" -s /sbin/nologin "$svc"
created_user=1
mkdir "$bin" "$conf"
cp xray "$bin/xray"
chmod 755 "$bin" "$bin/xray"
cp server.json lc.json "$conf/"
chgrp "$svc" "$conf" "$conf/server.json"
chmod 750 "$conf"
chmod 640 "$conf/server.json"
chmod 600 "$conf/lc.json"
cp home-egress.initd "$init"
chmod 755 "$init"
su -s /bin/sh -c '/opt/home-egress/xray run -test -c /etc/home-egress/server.json' "$svc" >/dev/null 2>&1
echo config-ok
rc-service "$svc" start
sleep 3
rc-service "$svc" status
test "$(awk '/^Uid:/ {print $2}' /proc/$(pidof xray)/status)" = "$(id -u "$svc")"
rc-update add "$svc" default
trap - EXIT
echo installed
