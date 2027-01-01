"""Opt-in read-only inspection of one ordinary/native pair. No secret or process ID in the result."""

from pathlib import Path

import compose
import inbound_check as evidence
import inbounds
import native_tun
import network_state
import publish
import sampling
from sampling import stopped
import sources
import variants
from common import Refused, digest, file_json, require
from inbounds import UNKNOWN

RETURN = evidence.RETURN
ENTER = "仅限可恢复的隔离机。暂停请求，记录普通基线。开启原生 TUN 并确认权限，再次检查。"
READY = "仅限隔离机。确认权限与防护，选对应的 TUN 版并重载。"
MISSING = "未配对。先回普通版并关 TUN，按需在组合详情增加 TUN 版，单独导入并绑定。"
STOP = "暂勿切换"
NO_SWITCH = "仅核对已生成版本。请先处理这两版的草稿。"
ONE = "单核心核对未通过。请检查前置进程、其他同源核心或进程权限，保留普通版。"
PORT = "主次监听归属不全或进程已变化。请等待重载、检查权限和端口冲突。"
CHANGED = "核对期间文件、绑定、网卡或进程有变化，请等待重载完成再核对。"
REVIEW = "请返回普通版，在 TUN 版「组合详情」重新核对设置、来源和防护。"
SAMPLING = sampling.IDLE


def sampling_guard(loc, child=None, cancel=None):
    """Absence of an observed listener is insufficient. Require a complete, idle observation."""
    import verify_windows as verify

    sampling.check_cancel(cancel)
    try:
        data = Path(loc["data"])
        app = sources.app_settings(data)
        live = file_json(sources.live_path(data))
        require(inbounds.tun_mode(app) == "未启用" and not native_tun.kind(live), SAMPLING)
        expected = inbounds.expectation(app)
        first = app["Inbound"][0]["LocalPort"]
        wanted = {first + {"socks": 0, "socks2": 1, "socks3": 2}[tag] for tag in expected}
        require(live["inbounds"] and type(first) is int, SAMPLING)
        for entry in live["inbounds"]:
            require(entry["protocol"] in ("mixed", "socks", "http"), SAMPLING)
            wanted.add(entry["port"])
        require(all(type(p) is int and 0 < p < 65536 for p in wanted), SAMPLING)
        system = native_tun.families()
        require(system.device is False and not system.competing, SAMPLING)
        require(not any(port in wanted for _, port, _ in verify.rows()), SAMPLING)
        require(stopped(loc, child) is True, SAMPLING)
    except Exception:
        raise sampling.Interrupted(SAMPLING) from None
    sampling.check_cancel(cancel)
    return wanted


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


def audit(draft, mid, *, start=()):
    """Show the separate observations even when selection, switch and file disagree."""
    import verify_windows as verify

    draft._check()
    folder = draft.folder
    directory, project, info = publish.current(folder)
    modes = project["modes"]
    require(mid in modes, "请先生成这一版")
    parent = modes[mid].get("tun_of", mid)
    child = variants.related(project, parent)
    require(parent in modes, "普通版不存在，请重新核对项目")
    loc = project["location"]
    root = Path(loc["data"])
    local = publish.anchors(directory, info)
    captured = _capture(folder, root)
    app, live, records, scan, system = captured
    pair = (parent, child) if child else (parent,)
    index = app.get("IndexId")
    ids = [k for k, r in records.items() if index and r["id"] == index]
    active = ids[0] if len(ids) == 1 and ids[0] in pair else None
    mode = evidence.attempt(lambda: inbounds.tun_mode(app), UNKNOWN)
    kind = entries(live)
    stage = evidence.transition(mode, {"普通版": inbounds.ABSENT, "TUN 版": "有"}.get(kind))
    legacy = not child and entries(local[parent]) == "TUN 版"
    selected = "其他节点或未核实" if not active else (
        "TUN 版" if legacy or active == child else "普通版"
    )
    result = dict(
        state="blocked",
        stage=stage,
        canEnter=False,
        need6=system.global6 is not False or app.get("TunModeItem", {}).get("EnableIPv6Address") is True,
        headline=STOP,
        back={"native": RETURN, "reverse": evidence.REVERSE, "middle": evidence.LEAVE}.get(
            stage, "核对普通版、网卡、路由和 DNS。"
        ),
        pair=[(modes[k]["name"], label(scan[k])) for k in pair],
        active=selected,
        gui=mode,
        runtime=kind,
        ports=UNKNOWN,
        front=UNKNOWN,
        adapter={None: UNKNOWN, False: "未见在用", True: "见在用"}[system.device],
        competing=system.competing,
    )

    def blocked(reason):
        if stage == "middle":
            return dict(result, headline="普通版未接管 · 暂停请求", enter=reason,
                        leave=evidence.LEAVE, next=evidence.directions(reason))
        return dict(result, next=reason)

    if not live or kind == UNKNOWN:
        return blocked("运行文件缺失或入口异常。请检查启动日志并恢复普通版。")
    if stage == "reverse":
        return blocked(evidence.REVERSE)
    if mode not in ("未启用", "原生"):
        return blocked("前置方式或开关无法核实，请先恢复普通版。")
    if not active:
        if scan[parent]["status"] != "bound":
            return blocked("请先核对目标副本的绑定和写入版本，暂勿激活。")
        if legacy:
            return blocked("这是独立原生版。请先核对原有普通节点，暂勿切换。")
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
            if not child:
                return blocked("请核对当前 Custom 的绑定和文件，额外 Socks 端口应留空。")
            return blocked(
                "请分别核对两个独立 Custom 的绑定和文件，额外 Socks 端口应留空。"
            )
    if digest(live) != info["files"][active]:
        return blocked("活动项与运行文件不同。请重启服务并重新核对。")
    result["runtime"] += " · 与活动副本一致"
    try:
        if child:
            require(records[parent]["id"] != records[child]["id"], REVIEW)
            require(not native_tun.kind(local[parent]) and native_tun.kind(local[child]), REVIEW)
            native_tun.compatible(native_tun.for_kind(app, True), system)
        if child or legacy:
            native_tun.verify_build(loc)
        if stage == "middle":
            compose.check_transition(project, pair, app, live, local, system)
        for key in pair:
            if stage != "middle":
                verify.identical(project, info, key, directory=directory)
            publish.bound_file(folder, key)
    except evidence.ERRORS:
        if legacy:
            return blocked("独立原生版未核实。请检查来源和防护，回原有普通节点。")
        return blocked(REVIEW if child else "普通版未核实。请检查来源、入口和绑定副本。")
    try:
        seen = verify.observe(loc)
        require(seen["index"] == index and seen["file"] == digest(live), CHANGED)
        if start:
            require(start == (seen, digest(app), system), CHANGED)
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
    if active == parent and not legacy:
        if stage == "middle":
            if not child:
                return blocked(MISSING)
            return dict(blocked(READY), canEnter=True)
        return dict(
            result, state="ordinary", headline="普通版运行中 · 仅处理代理请求",
            next=ENTER if child else evidence.PROXY_ONLY,
        )
    return dict(
        result,
        state="native",
        headline="TUN 版文件和监听匹配 · 接管未验证",
        next="需在隔离机另验网卡归属、受控收包和退出恢复。发现异常请立即退回。",
    )


def inspect(draft, mid, previous=None, remember=False):
    """On-demand system observation. Session tokens stay outside the diagnostic result."""
    import verify_windows as verify

    project = draft.saved
    parent = project["modes"][mid].get("tun_of", mid)
    loc = project["location"]
    scope = digest([str(draft.folder), loc, parent])
    reference = previous[1] if previous and previous[0] == scope else None
    start = (
        evidence.attempt(lambda: verify.observe(loc)),
        evidence.attempt(lambda: digest(sources.app_settings(Path(loc["data"])))),
        native_tun.families(),
    )
    current = network_state.read()
    result = audit(draft, mid, start=start)
    stage = result["stage"]
    machine = network_state.summary(current, stage, result["need6"], reference)
    machine["record"] = machine["record"] and result["state"] == "ordinary"
    if remember and machine["record"]:
        previous = (scope, current)
        machine["delta"] = "已记录本组普通基线 · 仅本次会话"
    elif remember:
        machine["delta"] = "未记录 · 请先核实普通版和系统状态"
    problem = machine["problem"]
    if problem and result["canEnter"]:
        result.update(canEnter=False, enter=problem, next=evidence.directions(problem))
    elif problem and result["state"] != "blocked":
        result.update(next=problem)
    result["machine"] = machine
    return result, previous
