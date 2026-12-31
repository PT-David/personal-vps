"""Opt-in read-only inspection of one ordinary/native pair. No secret or process ID in the result."""

import os
from pathlib import Path

import inbound_check as evidence
import inbounds
import native_tun
import publish
import sources
import variants
from common import Refused, digest, file_json, require
from inbounds import UNKNOWN

RETURN = "选已核对的普通版，重启服务并关 TUN。复查主次监听、网卡、DNS 和路由。"
ENTER = "仅限可恢复的隔离机。确认无其他 TUN，先开启原生模式并确认权限，再选 TUN 版。重载后重新核对。"
STOP = "暂勿切换"
NO_SWITCH = "仅核对已生成版本。请先处理这两版的草稿。"
ONE = "单核心核对未通过。请检查前置进程、其他同源核心或进程权限，保留普通版。"
PORT = "主次监听归属不全或进程已变化。请等待重载、检查权限和端口冲突。"
CHANGED = "核对期间文件、绑定、网卡或进程有变化，请等待重载完成再核对。"
REVIEW = "请返回普通版，在 TUN 版「组合详情」重新核对设置、来源和防护。"
SAMPLING = "单核心保护已停止独立取样。请先恢复普通版、关闭 TUN 并退出 v2rayN，核对残留进程后再取样。"

# A negative witness is required for manual stand-alone samples of paired projects.
# Do not enumerate unrelated traffic, read config files of other apps or stop anything.
STOPPED = r"""
$items=Get-CimInstance Win32_Process -Filter "Name='xray.exe' OR Name='v2rayN.exe' OR Name='sing-box.exe' OR Name='sing-box-client.exe'"
foreach($c in $items) {
    if (!$c.ExecutablePath -or $c.Name -eq 'v2rayN.exe' -or
        $c.ExecutablePath -eq $env:P3_CORE -or
        $c.ExecutablePath.StartsWith($env:P3_BIN,[StringComparison]::OrdinalIgnoreCase)) {return}
}
'stopped'
"""


def stopped(loc):
    if os.name != "nt":
        return False
    data = Path(loc["data"])
    result = sources.windows_query(
        STOPPED,
        "核对独立取样条件",
        P3_CORE=loc["core"],
        P3_BIN=str(data / "bin") + os.sep,
    )
    return result == "stopped"


def sampling_guard(loc):
    data = Path(loc["data"])
    system = native_tun.families()
    require(
        inbounds.tun_mode(sources.app_settings(data)) == "未启用"
        and not native_tun.kind(file_json(sources.live_path(data)))
        and system.device is False
        and not system.competing
        and evidence.attempt(lambda: stopped(loc), False),
        SAMPLING,
    )


def entries(cfg):
    def read():
        if not cfg["inbounds"] or not any(
            i.get("tag") == "socks" for i in cfg["inbounds"]
        ):
            return UNKNOWN
        return "TUN 版" if native_tun.kind(cfg) else "普通版"

    return evidence.attempt(read, UNKNOWN)


def instance(loc, cfg, seen):
    """The first observation precedes CIM. Check all ports again, with the primary last."""
    import verify_windows as verify

    front = evidence.attempt(lambda: evidence.frontend(loc, seen), UNKNOWN)
    ports = {}
    for entry in cfg["inbounds"]:
        tag = entry.get("tag")
        if tag == "tun":
            continue
        port = entry.get("port")
        require(
            tag in inbounds.NAMES
            and tag not in ports
            and type(port) is int
            and 0 < port < 65536
            and port not in ports.values(),
            PORT,
        )
        ports[tag] = port
    require(ports.get("socks") == seen["port"], PORT)
    correct = 0
    for tag in sorted(ports, key=lambda k: k == "socks"):
        actual = evidence.attempt(lambda: verify.listener(ports[tag], loc["core"], 1))
        if (
            actual
            and actual[1:] == (seen["pid"], seen["stamp"])
            and (tag != "socks" or actual[0] == seen["address"])
        ):
            correct += 1
    return front, correct, len(ports)


def require_instance(loc, cfg, seen):
    front, correct, total = instance(loc, cfg, seen)
    require(front == evidence.CLEAN, ONE)
    require(total and correct == total, PORT)
    root = Path(loc["data"])
    require(
        sources.app_settings(root).get("IndexId") == seen["index"]
        and digest(file_json(sources.live_path(root))) == seen["file"] == digest(cfg),
        CHANGED,
    )


def label(scan):
    status = scan["status"]
    return {
        "bound": "副本一致",
        "outdated": "副本待写入",
        "deferred": "待重新核对",
        "drift": "绑定异常",
        "found": "尚未绑定",
    }.get(status, "未确认绑定")


def _capture(folder, root):
    return (
        sources.app_settings(root),
        evidence.attempt(lambda: file_json(sources.live_path(root))),
        publish.managed(folder),
        publish.scan(folder),
        native_tun.families(),
    )


def audit(draft, mid):
    """Show the separate observations even when selection, switch and file disagree."""
    import verify_windows as verify

    draft._check()
    folder = draft.folder
    directory, project, info = publish.current(folder)
    modes = project["modes"]
    require(mid in modes, "请先生成这一版")
    parent = modes[mid].get("tun_of", mid)
    child = variants.related(project, parent)
    require(child and parent in modes, "此组合没有对应的 TUN 版")
    loc = project["location"]
    root = Path(loc["data"])
    local = publish.anchors(directory, info)
    captured = _capture(folder, root)
    app, live, records, scan, system = captured
    pair = (parent, child)
    index = app.get("IndexId")
    ids = [k for k, r in records.items() if index and r["id"] == index]
    active = ids[0] if len(ids) == 1 and ids[0] in pair else None
    mode = evidence.attempt(lambda: inbounds.tun_mode(app), UNKNOWN)
    kind = entries(live)
    result = dict(
        state="blocked",
        headline=STOP,
        back=RETURN,
        pair=[(modes[k]["name"], label(scan[k])) for k in pair],
        active={parent: "普通版", child: "TUN 版"}.get(active, "其他节点或未核实"),
        gui=mode,
        runtime=kind,
        ports=UNKNOWN,
        front=UNKNOWN,
        adapter={None: UNKNOWN, False: "未见在用", True: "见在用"}[system.device],
        competing=system.competing,
    )

    def blocked(reason):
        return dict(result, next=reason)

    if not live or kind == UNKNOWN:
        return blocked("运行文件缺失或入口异常。请检查启动日志并恢复普通版。")
    if mode == "未启用" and kind == "TUN 版":
        return blocked("开关已关，运行文件仍有原生 TUN。请立即回普通版重载。")
    if mode == "原生" and kind == "普通版":
        return blocked("开关已开，普通运行文件无原生 TUN。请先关闭开关，核对选中项。")
    if mode not in ("未启用", "原生"):
        return blocked("前置方式或开关无法核实，请先恢复普通版。")
    if not active:
        return blocked("请在 v2rayN 选中对应的普通版，重启服务后再核对。")
    if system.competing:
        return blocked("可能有其他隧道或重复网卡在用。请停下检查归属，勿删除网卡。")
    if system.device is not (kind == "TUN 版"):
        return blocked("运行文件与网卡状态不符或网卡无法核实。检查权限和退出恢复。")
    if draft.warning or any(draft.mode_dirty(k) for k in pair):
        return blocked(NO_SWITCH)
    for key in pair:
        status = scan[key]["status"]
        if status == "deferred":
            return blocked(REVIEW)
        if status == "outdated":
            return blocked(
                "有副本待写入。在「保存并更新」勾选目标副本，重载后重新核对。"
            )
        if status != "bound":
            return blocked(
                "请分别核对两个独立 Custom 的绑定和文件，额外 Socks 端口应留空。"
            )
    if digest(live) != info["files"][active]:
        return blocked("活动项与运行文件不同。请重启服务并重新核对。")
    result["runtime"] += " · 与活动副本一致"
    try:
        require(records[parent]["id"] != records[child]["id"], REVIEW)
        native_tun.verify_build(loc)
        require(
            not native_tun.kind(local[parent]) and native_tun.kind(local[child]), REVIEW
        )
        for key in pair:
            verify.identical(project, info, key, directory=directory)
            publish.bound_file(folder, key)
    except evidence.ERRORS:
        return blocked(REVIEW)
    try:
        seen = verify.observe(loc)
        require(seen["index"] == index and seen["file"] == digest(live), CHANGED)
        front, correct, total = instance(loc, live, seen)
        result.update(front=front, ports=f"{correct} / {total} 同一进程")
        draft._check()
        if captured != _capture(folder, root):
            return blocked(CHANGED)
        require(front == evidence.CLEAN, ONE)
        require(correct == total and total, PORT)
    except evidence.ERRORS as error:
        return blocked(
            str(error)
            if isinstance(error, Refused) and str(error) in (ONE, PORT, CHANGED)
            else PORT
        )
    if active == parent:
        return dict(
            result, state="ordinary", headline="普通版运行中 · 两份副本一致", next=ENTER
        )
    return dict(
        result,
        state="native",
        headline="TUN 版文件和监听匹配 · 接管未验证",
        next="需在隔离机另验网卡归属、受控收包和退出恢复。发现异常请立即退回。",
    )
