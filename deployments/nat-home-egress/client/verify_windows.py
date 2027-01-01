"""Read-only observations and explicit, session-only egress comparison. No direct retry."""

import ctypes as c
import ipaddress
import os
import secrets
import socket
import struct
import subprocess
import time
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

import books
import egress
import compose
import inbound_check
import inbounds
import nodes
import policy
import probes
import publish
import sampling
import variants
import single_core
import sources
from common import (
    DEFAULT,
    NO_WINDOW,
    Refused,
    digest,
    file_json,
    packed,
    reason,
    require,
    run_local,
)


def rows():
    """GetExtendedTcpTable / TCP_TABLE_OWNER_PID_LISTENER. Include dual-stack owners."""
    api = c.WinDLL("iphlpapi").GetExtendedTcpTable
    result = []
    for family, fmt in ((socket.AF_INET, "<I4sIIII"), (socket.AF_INET6, "<16sII16sIIII")):
        size = c.c_uint32()
        for _ in range(4):
            buf = c.create_string_buffer(max(size.value, 4))
            code = api(buf, c.byref(size), False, family, 3, 0)
            if code != 122:
                break
        require(not code, "进程查询时无法读取 Windows 监听表，请等待网络服务稳定再试")
        (count,) = struct.unpack_from("<I", buf)
        for i in range(count):
            data = struct.unpack_from(fmt, buf, 4 + i * struct.calcsize(fmt))
            address = socket.inet_ntop(family, data[1 if family == socket.AF_INET else 0])
            result.append((address, socket.ntohs(data[2] & 65535), data[-1]))
    return result


def image_of(pid):
    k = c.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = c.c_void_p
    proc = c.c_void_p(k.OpenProcess(0x1000, 0, pid))
    message = "进程查询无法读取监听程序的路径或启动时间。请核对登录会话、实际核心位置和权限，保留防护"
    require(proc.value, message)
    try:
        size = c.c_uint32(32768)
        name = c.create_unicode_buffer(size.value)
        timestamps = [c.c_uint64() for _ in range(4)]
        require(
            k.QueryFullProcessImageNameW(proc, 0, name, c.byref(size))
            and k.GetProcessTimes(proc, *(c.byref(t) for t in timestamps)),
            message,
        )
        return name.value, timestamps[0].value
    finally:
        k.CloseHandle(proc)


def owner(port, core):
    local = {"127.0.0.1": "127.0.0.1", "0.0.0.0": "127.0.0.1", "::1": "::1", "::": "::1"}
    found = [(local[a], p) for a, b, p in rows() if b == port and a in local]
    require(found, "监听查询未找到主 mixed 的本机 TCP 监听。请等待 v2rayN 完成重载并核对端口设置")
    require(len({p for _, p in found}) == 1, "同一 mixed 端口存在多个进程，无法确认。请检查端口冲突")
    host, pid = min(found)
    path, stamp = image_of(pid)
    try:
        require(os.path.samefile(path, core), "监听进程与所选 Xray 文件不同。请从「分别定位」选择实际核心")
    except OSError:
        raise Refused("进程文件身份不可读，请核对当前会话和核心目录的读取权限") from None
    return host, pid, stamp


def listener(port, core, attempts=8):
    last = None
    for n in range(attempts):
        try:
            first = owner(port, core)
            time.sleep(0.12)
            require(first == owner(port, core), "监听进程正在重载，请稍后再试")
            return first
        except Refused as exc:
            last = exc
            if n + 1 < attempts:
                time.sleep(0.28)
    raise last


def observe(loc):
    root = Path(loc["data"])
    app = sources.app_settings(root)
    path = sources.live_path(root)
    live = file_json(path)
    port = compose.mixed(app, live)
    host, pid, stamp = listener(port, loc["core"])
    if stamp / 1e7 - 11644473600 < path.stat().st_mtime - 1:
        raise Gate("reload", "运行文件在进程启动后有变动，请在 v2rayN 重启服务后重新核对")
    require(
        live == file_json(path) and app.get("IndexId") == sources.app_settings(root).get("IndexId"),
        "读取时节点或运行文件发生变化，请等待重载结束",
    )
    return dict(address=host, port=port, pid=pid, stamp=stamp, file=digest(live), index=app.get("IndexId"))


def diagnose(folder=DEFAULT, loc=None):
    return inspect_all(folder, loc)[0]


def inspect_all(folder, loc, *, local=None):
    """Return the diagnostic and a separate, memory-only identity for the observed runtime."""
    runtime = None
    report = dict(schema=3, steps={}, modes=[], network="未请求网络")

    def check(stage, fn):
        try:
            result = fn()
            report["steps"][stage] = "通过"
            return result
        except Exception as exc:
            report["steps"][stage] = reason(exc)
            return None

    snapshot = check("已发布版本", lambda: publish.current(folder))
    if not loc and snapshot:
        loc = snapshot[1]["location"]
    if not loc:
        return report, None
    root = Path(loc["data"])
    check("程序与核心版本", lambda: sources.check_version(loc))
    app = check("全局设置", lambda: sources.app_settings(root))
    if app:
        report["tun"] = inbound_check.attempt(lambda: inbounds.tun_mode(app), inbounds.UNKNOWN)
        report["strictRequested"] = inbound_check.attempt(
            lambda: inbounds.flag(app["TunModeItem"]["EnableTun"]) and inbounds.strict_route(app)
        )
    check("只读节点库", lambda: sources.profiles(root))
    check("全局入站与防护", lambda: compose.baseline(root, sources.app_settings(root)))
    process_code = "process"

    def observed():
        nonlocal process_code
        try:
            return observe(loc)
        except Gate as exc:
            process_code = exc.code
            raise

    seen = check("主 mixed 与进程归属", observed)
    profile = check("读取活动项", lambda: _profile(root))
    if profile and local is not None:
        local.update(kind=profile[2], active=profile[1])
    records = None
    if snapshot and loc == snapshot[1]["location"]:
        directory, p, manifest = snapshot
        if seen:
            runtime = digest((directory.name, seen))
        report["generatedUTC"] = manifest["utc"]
        evidence = []
        changes = check("只读核对源节点", lambda: nodes.audit(p, evidence=evidence))
        if evidence:
            report["hy2Sources"] = [item.safe() for item in evidence]
        if local is not None:
            local["changes"] = changes or []
        report["sourceChanges"] = [item["categories"] for item in changes or ()]
        records = check("绑定记录", lambda: publish.managed(folder))
        if profile and records and local is not None:
            local["related"] = _bound_name(p, records, profile[0], profile[2])
        for n, (mid, h) in enumerate(manifest["files"].items(), 1):
            affected = changes is None or any(mid in item["modes"] for item in changes)
            stage = f"组合 {n} 生成版与防护基线"
            check(stage, lambda: identical(p, manifest, mid, snapshot=affected, directory=directory))
            copies = check(f"组合 {n} 副本", lambda: publish.copies(folder, mid))
            if report["steps"]["程序与核心版本"] == "通过":
                check(f"组合 {n} 语法", lambda: publish.syntax(loc, directory / "import" / (mid + ".json")))
            managed = "未绑定"
            if records and mid in records:
                bound = check(f"组合 {n} 绑定关系", lambda: publish.bound_file(folder, mid))
                managed = ("最新" if records[mid]["hash"] == h else "待更新") if bound else "异常"
                if bound and mid in manifest.get("deferred", {}):
                    managed = "待核对，保留旧版"
            selection = None
            if profile and records is not None:
                index, _, kind = profile
                selection = check(
                    f"组合 {n} 活动项归属", lambda: _selection(folder, p, manifest, mid, index, kind)
                )
            code = selection[1] if selection else "unknown"
            loaded = bool(
                code == "selected"
                and report["steps"].get(f"组合 {n} 语法") == "通过"
                and report["steps"][stage] == "通过"
                and report["steps"]["全局入站与防护"] == "通过"
                and seen
                and copies
                and seen["index"] == profile[0]
                and seen["file"] == h
                and any(x["IndexId"] == seen["index"] for x in copies)
            )
            if code == "selected":
                if not seen:
                    code = process_code
                elif seen["index"] != profile[0]:
                    code = "unknown"
                elif seen["file"] != h:
                    code = "reload"
                else:
                    code = ("source" if affected else "ready") if loaded else "config"
            report["modes"].append(
                dict(
                    number=n,
                    copies=len(copies) if copies is not None else None,
                    managed=managed,
                    loaded=loaded,
                    sourceChanged=affected,
                    code=code,
                    egress="未验证",
                )
            )

    def recheck(port, core):
        # The active verdict relies on a stable main listener, including the
        # address family. Other ports only have an independent evidence row.
        return listener(port, core, 1) if seen and port == seen["port"] else owner(port, core)

    report["inboundCheck"] = inbound_check.inspect(
        folder, loc, app, profile, snapshot, records, seen, recheck,
        all(report["steps"].get(k) == "通过" for k in ("程序与核心版本", "全局入站与防护")),
    )
    data = report["inboundCheck"]
    risk = data["switch"]
    if local is not None:
        local["switch"] = dict(risk, detail=data["action"])
    if snapshot and loc == snapshot[1]["location"]:
        for mid, row in zip(manifest["files"], report["modes"], strict=True):
            if not row["loaded"]:
                continue
            if risk["kind"] in ("middle", "reverse", "pending", "range", "adapter", "conflict", "front"):
                row.update(code="transition", loaded=False)
                report["steps"]["切换检查"] = risk["label"] + "。" + data["action"]
                runtime = None
                continue
            if not (p["modes"][mid].get("tun_of") or variants.related(p, mid)):
                continue
            if data["front"] != inbound_check.CLEAN or data["families"]["competing"] or any(
                data["owners"][tag] != "匹配" for tag in inbounds.NAMES
                if tag != "tun" and data["runtime"][tag] != inbounds.ABSENT
            ):
                row.update(loaded=False, code="process")
                report["steps"]["单核心与主次监听"] = "请在组合详情打开切换检查"
                runtime = None
    if data["changed"]:
        report["steps"]["读取时的一致性"] = report["inboundCheck"]["action"]
        report["tun"] = inbounds.UNKNOWN
        report.pop("strictRequested", None)
        runtime = None
        for row in report["modes"]:
            row.update(loaded=False, code="unknown")
        if local is not None:
            local.clear()
    return report, runtime


def inspect_desktop(folder, loc):
    """Keep the local profile label out of diagnostic and export objects."""
    local = {}
    report, runtime = inspect_all(folder, loc, local=local)
    return report, runtime, local


def identical(project, manifest, mid=None, *, snapshot=False, directory=None):
    expected = manifest["files"] if mid is None else {mid: manifest["files"][mid]}
    require(not (expected.keys() & manifest.get("deferred", {}).keys()), variants.REVIEW)
    saved = publish.anchors(directory, manifest) if directory else None
    generated = compose.generate(project, mid=mid, snapshot=snapshot, anchors=saved)
    require(
        {k: digest(v) for k, v in generated.items()} == expected,
        "节点或全局设置已变，请预览后重新生成",
    )


TTL = 30 * 60


@dataclass(frozen=True)
class Baseline:
    created: float
    values: dict
    mid: str
    version: str
    project: str
    config: str
    targets: dict | None = None

    def remaining(self):
        age = time.monotonic() - self.created
        return max(0, TTL - age) if age >= 0 else 0


class Gate(Refused):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def check_baseline(baseline, mid, root, info):
    require(isinstance(baseline, Baseline), "请先为当前组合联网建立对照")
    require(baseline.mid == mid, "对照属于其他组合。请为当前组合重新建立对照")
    require(baseline.remaining() > 0, "对照已过 30 分钟，请重新建立")
    require(
        baseline.version == root.name
        and baseline.project == info["project"]
        and baseline.config == info["files"].get(mid),
        "本地配置版本已改变，请重新建立对照",
    )
    scope = baseline.targets if baseline.targets is not None else policy.TARGETS
    require(baseline.values and set(baseline.values) <= scope.keys(), "对照缺失，请重新取样")
    for value in baseline.values.values():
        unicast(value)


def unicast(value):
    """Samples and measurements must each describe one IPv4 host. query also checks public scope."""
    require(isinstance(value, ipaddress.IPv4Address) and not value.is_multicast,
            "未得到单一公网 IPv4，无法判断出口")
    return value


def _rule_state(p, config):
    inbounds = {i["tag"] for i in config["inbounds"]} | {"dns-module"}
    targets = probes.targets(p)
    indexed = policy.indexed_rules(p["rules"], {k: k for k in egress.labels(p, True)}, inbounds)
    positions, conflicts = probes.proof(indexed, targets)
    # Generation places TUN guards before business rules. Never assume an
    # earlier opaque guard, IP or process predicate cannot capture this request.
    rules = config["routing"]["rules"]
    with_tun = any(i.get("protocol") == "tun" for i in config["inbounds"])
    prefix = rules[:5] if with_tun else []
    start = len(prefix)
    if with_tun:
        # Only skip the precisely reconstructed, private DNS controls. The five
        # guards still participate in the proof with their native row numbers.
        dns = config.get("dns", {})
        tags = [s["tag"] for s in dns.get("servers", []) if isinstance(s, dict)
                and str(s.get("tag", "")).startswith("direct-dns-")]
        controls = []
        if tags:
            controls.append(dict(type="field", inboundTag=tags, outboundTag="direct"))
        if dns.get("tag") == "dns-module":
            selected = {o["tag"] for o in config["outbounds"] if o["tag"] not in ("block","direct","dns")}
            controls.append(dict(type="field", inboundTag=["dns-module"],
                                 outboundTag=egress.dns_path(p, dict(selected=selected))))
        if rules[start:start+len(controls)] == controls:
            start += len(controls)
    require(
        rules[start : start + len(indexed)] == [r for _, r in indexed],
        "生成文件中的路由与待核对规则不同，未发送请求",
    )
    guard_rows = {}
    for key, domain in targets.items():
        if domain:
            possible = tuple(i for i, g in enumerate(prefix, 1) if not probes.disjoint(g, domain))
            if possible:
                guard_rows[key] = possible
                positions.pop(key, None)
    missing = [
        tag
        for tag, domain in targets.items()
        if domain and not any("full:" + domain in r.get("domain", []) for r in p["rules"])
    ]
    return dict(
        targets=targets,
        rules_ok=bool(targets) and positions.keys() == targets.keys(),
        rule_positions=positions,
        rule_inbounds=sorted(inbounds),
        conflicts=conflicts,
        protected=list(guard_rows),
        guardRows=guard_rows,
        missing=missing,
    )


def _label(value):
    return " ".join(str(value or "未命名").split())[:64]


def _profile(root):
    index = sources.app_settings(root).get("IndexId")
    item = sources.active_profile(root, index)
    if not item:
        return index, "未能读取", "未知"
    kind = "自定义配置" if item["ConfigType"] == 2 else "普通节点"
    return index, _label(item["Remarks"]), kind


def _bound_name(project, records, index, kind):
    """Local hint only. Resolve an alias through a unique binding, never by name."""
    if kind != "自定义配置" or not index:
        return ""
    owners = [k for k, r in records.items() if r["id"] == index]
    if len(owners) != 1:
        return ""
    return project["modes"].get(owners[0], {}).get("name", "")


def _selection(folder, p, info, mid, index, kind):
    """Classify the actual IndexId and GUID copy separately from the live process."""
    records = publish.managed(folder)
    scanned = publish.scan(folder)
    rec = records.get(mid)
    status = scanned[mid]["status"]
    matches = scanned[mid]["matches"]
    expected = p["modes"][mid]["name"]
    if rec:
        desired = sources.active_profile(Path(p["location"]["data"]), rec["id"])
        if desired:
            expected = desired["Remarks"]
    elif len(matches) == 1:
        expected = matches[0]["Remarks"]
    target = _label(expected)
    choose = "请在 v2rayN 将自定义配置「" + target + "」设为活动，重启服务后重新核对"
    if p["modes"][mid].get("tun_of") or (scanned[mid].get("local_stamp") or {}).get("native"):
        choose = "请先在组合详情打开切换检查。原生 TUN 仅限可恢复的隔离机。"
    if status == "drift":
        return target, "drift", "绑定文件缺失或被外部修改。请在设置核对绑定，保留原文件"
    if status == "deferred":
        return target, "deferred", variants.hold_notice(scanned[mid]["deferred"])
    if status == "outdated":
        return target, "outdated", "绑定文件待更新。请点「保存并更新」，勾选目标组合，更新后重启服务"
    if kind == "未知":
        return target, "unknown", "活动项记录缺失或有歧义。请确认定位的安装目录和数据目录，等待 v2rayN 保存"
    if status == "unverified":
        return target, "unverified", "无法确认现有副本。请保留原件，按不同别名导入新版，核实后再绑定。"
    if not matches:
        return target, "missing", "尚未找到目标文件。请按首页提示导入对应的 Xray 自定义配置，再确认绑定"
    if not rec and (len(matches) != 1 or list(info["files"].values()).count(info["files"][mid]) > 1):
        return target, "ambiguous", "有多份内容相同的自定义配置。请先在首页核对并确认绑定。"
    if kind != "自定义配置":
        return target, "ordinary", "当前是普通节点。" + choose
    if any(k != mid and r["id"] == index for k, r in records.items()) or any(
        k != mid
        and info["files"][k] != info["files"][mid]
        and any(x["IndexId"] == index for x in s["matches"])
        for k, s in scanned.items()
    ):
        return target, "other", "当前是另一个智能节点。" + choose
    if rec and rec["id"] != index:
        return target, "wrong_copy", "当前自定义配置不是已绑定的那一份。" + choose
    if not any(x["IndexId"] == index for x in matches):
        return target, "wrong_copy", "当前自定义文件与目标不符。" + choose
    return target, "selected", ""


def _steady(app, current):
    status = inbound_check.transition(inbounds.tun_mode(app), inbound_check.native(current, inbounds.UNKNOWN))
    if status not in ("ordinary", "native"):
        raise Gate("transition", {
            "middle": inbound_check.directions(inbound_check.GUIDE),
            "reverse": inbound_check.REVERSE,
        }.get(status, "无法核实原生模式。请暂停请求，回普通版检查。"))


def _checked_observation(folder, p, info, mid, index, *, passive=False):
    try:
        obs = observe(p["location"])
    except Gate:
        raise
    except Exception as exc:
        raise Gate("process", "无法确认主监听进程。" + reason(exc)) from None
    if index != obs["index"] or obs["file"] != info["files"][mid]:
        raise Gate(
            "reload", "活动项已选中，但运行文件未匹配。请在 v2rayN 点一次「重启服务」，等启动完成后重新核对"
        )
    data = Path(p["location"]["data"])
    app = sources.app_settings(data)
    current = file_json(sources.live_path(data))
    if app.get("IndexId") != index or digest(current) != obs["file"]:
        raise Gate("reload", single_core.CHANGED)
    _steady(app, current)
    if not passive and (p["modes"][mid].get("tun_of") or variants.related(p, mid)):
        try:
            loc = p["location"]
            single_core.require_instance(loc, file_json(sources.live_path(Path(loc["data"]))), obs)
        except inbound_check.ERRORS as exc:
            raise Gate("process",reason(exc)) from None
    return obs


def inspect_mode(folder, mid):
    """Read local labels and preflight evidence for this panel only. Never request a public endpoint."""
    publish.available(folder)
    root, p, info = publish.current(folder)
    require(mid in p["modes"], "目标组合已变化，请重新打开工具")
    loc = p["location"]
    data = Path(loc["data"])
    index, active, kind = _profile(data)
    target, code, detail = _selection(folder, p, info, mid, index, kind)
    cfg = file_json(root / "import" / (mid + ".json"))
    if mid in info.get("deferred", {}):
        return dict(target=target, active=active, related=_bound_name(p, publish.managed(folder), index, kind),
                    source_changed=False, kind=kind, code=code, detail=detail, targets={}, rules_ok=False,
                    rule_positions={}, rule_inbounds=[], conflicts=[], protected=[], guardRows={}, missing=[],
                    runtime=None, version=root.name, mid=mid,
                    tun=bool(sources.app_settings(data).get("TunModeItem", {}).get("EnableTun")))
    rules = _rule_state(books.for_mode(p, mid), cfg)
    affected = False
    runtime = None
    try:
        sources.check_version(loc)
        if code == "selected":
            _steady(sources.app_settings(data), file_json(sources.live_path(data)))
        affected = any(mid in change["modes"] for change in nodes.audit(p))
        identical(p, info, mid, snapshot=affected, directory=root)
        if code == "selected":
            publish.syntax(loc, root / "import" / (mid + ".json"))
            runtime = digest((root.name, _checked_observation(folder, p, info, mid, index)))
            if affected:
                code, detail = "source", "已加载生成版，所用源节点有变化。请查看哪些节点变了，核实后再刷新。"
            else:
                code, detail = "ready", "活动自定义配置、运行文件和监听进程均匹配"
        elif affected:
            code, detail = "config", "目标组合的源节点已变化，请先核对节点。"
    except Gate as exc:
        code, detail = exc.code, reason(exc)
    except Exception as exc:
        code, detail = "config", "本机配置核对未通过。" + reason(exc)
    live = inbound_check.attempt(lambda: file_json(sources.live_path(data)))
    mode = inbound_check.attempt(lambda: inbounds.tun_mode(sources.app_settings(data)), inbounds.UNKNOWN)
    status = inbound_check.transition(mode, inbound_check.native(live, inbounds.UNKNOWN))
    warning = {
        "middle": ("普通版未接管", inbound_check.directions(inbound_check.GUIDE)),
        "reverse": ("仍有 TUN 入口", inbound_check.REVERSE),
        "native": ("接管未验证", "启用原生入口不证明系统接管。请在组合详情核对网卡和路由。"),
        "front": ("前置方式待核对", "暂不支持前置方式，请回普通版核对。"),
    }.get(status, ("", ""))
    return dict(
        switch=dict(kind=status, label=warning[0], detail=warning[1]),
        target=target,
        active=active,
        related=_bound_name(p, publish.managed(folder), index, kind),
        source_changed=affected,
        kind=kind,
        code=code,
        detail=detail,
        **rules,
        runtime=runtime,
        version=root.name,
        mid=mid,
        tun=bool(sources.app_settings(data).get("TunModeItem", {}).get("EnableTun")),
    )


def running(folder, mid):
    publish.available(folder)
    root, p, info = publish.current(folder)
    loc = p["location"]
    sources.check_version(loc)
    data = Path(loc["data"])
    _steady(sources.app_settings(data), file_json(sources.live_path(data)))
    identical(p, info, mid, directory=root)
    index, _, kind = _profile(Path(loc["data"]))
    _, code, detail = _selection(folder, p, info, mid, index, kind)
    if code != "selected":
        raise Gate(code, detail)
    return _checked_observation(folder, p, info, mid, index)


def unchanged(folder, mid, version, runtime):
    """Passive guard for displayed measurements. Never launch a process, write or resolve a name."""
    try:
        publish.available(folder)
        current, project, manifest = publish.current(folder)
        if current.name != version or mid not in manifest["files"]:
            return False
        identical(project, manifest, mid, directory=current)
        loc = project["location"]
        index, _, kind = _profile(Path(loc["data"]))
        _, code, _ = _selection(folder, project, manifest, mid, index, kind)
        if code != "selected":
            return False
        obs = _checked_observation(folder, project, manifest, mid, index, passive=True)
        return digest((version, obs)) == runtime
    except Exception:
        return False


def query(host, port, domain, auth=""):
    require(
        host in ("127.0.0.1", "::1") and type(port) is int and 0 < port < 65536 and domain in probes.HOSTS,
        "仅能通过已核对的回环端口连接指定检测站",
    )
    server = ("[" + host + "]" if ":" in host else host) + ":" + str(port)
    curl = str(Path(os.environ["SystemRoot"]) / "System32/curl.exe")
    data = ('proxy-user = "' + auth + '"\n').encode() if auth else b""
    result = run_local(
        "通过指定 SOCKS 请求出口（无直连重试）",
        [
            curl,
            "-q",
            "--config",
            "-",
            "--silent",
            "--fail",
            "--proto",
            "=https",
            "--max-filesize",
            "256",
            "--noproxy",
            "",
            "--socks5-hostname",
            server,
            "--max-time",
            "16",
            "--retry",
            "0",
            "https://" + domain + "/",
        ],
        20,
        input=data,
        env={k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")},
    )
    try:
        ip = ipaddress.ip_address(result.strip().decode("ascii"))
    except ValueError:
        raise Refused("回显服务未返回单一 IP，请稍后重建对照") from None
    require(unicast(ip).is_global, "未得到公网 IPv4，无法判断出口")
    return ip


def reference(loc, cfg, tag, domain=None, *, cancel=None):
    # All callers, including direct uses outside the panel, share the same start interlock.
    with sampling.exclusive():
        ports = single_core.sampling_guard(loc, cancel=cancel)
        try:
            value = _sample(loc, cfg, tag, domain, cancel, ports)
        except (OSError, subprocess.SubprocessError):
            # OS-level launch, listener table or cleanup failures invalidate the entire run.
            raise sampling.Interrupted(sampling.OWN) from None
        single_core.sampling_guard(loc, cancel=cancel)
        return value


def _loopback_port(excluded=()):
    # Winsock can immediately hand back the just-released mixed port. Keep each rejected
    # allocation bound (never listening) only until the OS selects a different ephemeral port.
    with ExitStack() as stack:
        for _ in range(min(len(excluded) + 1, 16)):
            sock = stack.enter_context(socket.socket())
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            if port not in excluded:
                return port
    raise sampling.Interrupted(sampling.OWN)


def _sample(loc, cfg, tag, domain, cancel, ports):
    # One outbound only. No TUN/system settings or GUI listener changes.
    domain = domain or policy.TARGETS.get(tag)
    require(domain in probes.HOSTS, "此出口尚未分配可用检测站")
    user, password = secrets.token_hex(10), secrets.token_hex(18)
    port = _loopback_port(ports)
    if port in ports:
        raise sampling.Interrupted(sampling.OWN)
    outbound = next((x for x in cfg["outbounds"] if x["tag"] == tag), None)
    require(outbound, "此出口缺少对应线路")
    require(
        not compose.is_domain(outbound["settings"]["address"]),
        "独立对照暂只支持 IP 入口，域名解析需先独立核实",
    )
    sample = dict(
        log=dict(loglevel="none"),
        inbounds=[
            dict(
                listen="127.0.0.1",
                port=port,
                protocol="socks",
                settings=dict(auth="password", accounts=[dict(user=user, **{"pass": password})]),
            )
        ],
        outbounds=[outbound],
        dns=cfg["dns"],
    )
    core = Path(loc["core"])
    single_core.sampling_guard(loc, cancel=cancel)
    with subprocess.Popen(
        [str(core), "run", "-c", "stdin:"],
        stdin=subprocess.PIPE,
        cwd=core.parent,
        env=publish.assets(loc),
        creationflags=NO_WINDOW,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as child, sampling.lifetime(child):
        def check():
            single_core.sampling_guard(loc, child, cancel)
            if child.poll() is not None:
                raise sampling.Interrupted(sampling.OWN)

        with sampling.monitor(child, check):
            child.stdin.write(packed(sample).encode())
            child.stdin.close()
            deadline = time.monotonic() + 6
            while True:
                check()
                if any(p == port for _, p, _ in rows()):
                    break
                if time.monotonic() >= deadline:
                    raise sampling.Interrupted(sampling.OWN)
                time.sleep(0.08)
            try:
                host, pid, stamp = listener(port, core, 1)
                require(pid == child.pid, sampling.OWN)
            except (Refused, OSError):
                raise sampling.Interrupted(sampling.OWN) from None
            check()
            try:
                result = query(host, port, domain, user + ":" + password)
            except (OSError, subprocess.SubprocessError):
                raise Refused("检测站未响应") from None
            try:
                require(owner(port, core) == (host, pid, stamp), sampling.OWN)
            except (Refused, OSError):
                raise sampling.Interrupted(sampling.OWN) from None
            return result


def _source_stamp(loc):
    data = Path(loc["data"])
    path = sources.live_path(data)
    return (sources.app_settings(data).get("IndexId"), path.stat().st_mtime_ns, digest(file_json(path)))


def _stable(folder, root, info, mid, initial):
    publish.available(folder)
    latest, project, manifest = publish.current(folder)
    if not (latest == root and info == manifest):
        raise Gate("config", "核验期间配置版本改变，请重新建立对照")
    if _source_stamp(project["location"]) != initial:
        raise Gate("reload", "活动项或运行文件在核验期间变化，结果作废")
    try:
        identical(project, manifest, mid, directory=latest)
    except Exception:
        raise Gate("config", "源节点或保护设置已变化，结果作废。请重新核对。") from None


MATCH = "与对照一致"
CHANGED = "不一致，需核实"
SAME = "仅凭 IP 无法区分"
FAILED = "比较请求失败"
NO_SAMPLE = "缺少对照"
BLOCKED = "规则未确认"
NO_STATION = "缺检测站"
UNPROVEN = "保护优先，未请求"
NO_PROOF = "此模式无法确认去向，未发送本行比较请求"


def guard_reason(rows):
    labels = {1: "UDP 阻断", 2: "目标 IP 阻断", 3: "进程 DNS", 4: "进程直连", 5: "入口 DNS"}
    return "无法排除" + "、".join(f"第 {i} 条{labels[i]}" for i in rows) + "先命中"


def require_comparable(route):
    if not route["rule_positions"] and route["protected"]:
        raise Refused(NO_PROOF + "。" + guard_reason(route["guardRows"][route["protected"][0]]))
    require(route["rule_positions"], "无法确认回显站的首条命中，请预览检测规则。未发送比较请求")


def repeated(values):
    return {k for k, v in values.items() if list(values.values()).count(v) > 1}


def unavailable(tag, route, baseline):
    """One source of truth for the skipped row and the preflight explanation."""
    if not route["targets"].get(tag):
        return NO_STATION
    if tag in route["protected"]:
        return UNPROVEN
    if baseline and tag not in baseline.values:
        return NO_SAMPLE
    if tag not in route["rule_positions"]:
        return BLOCKED
    return None


def establish(folder, mid, progress=None, *, cancel=None):
    """Only the user-initiated independent sampling path can start a one-line core."""
    try:
        return _establish(folder, mid, progress, cancel)
    except sampling.Interrupted as error:
        raise Gate("process", str(error)) from None


def _establish(folder, mid, progress, cancel):
    sampling.check_cancel(cancel)
    publish.available(folder)
    root, p, info = publish.current(folder)
    require(mid in info["files"], "目标组合已移除，请重新核对")
    loc = p["location"]
    sources.check_version(loc)
    identical(p, info, mid, directory=root)
    config = file_json(root / "import" / (mid + ".json"))
    single_core.sampling_guard(loc, cancel=cancel)
    targets = probes.targets(books.for_mode(p, mid))
    require(targets, "此组合没有需要独立取样的代理出口")
    initial = _source_stamp(loc)
    options = {"cancel": cancel} if cancel is not None else {}

    def check():
        single_core.sampling_guard(loc, cancel=cancel)
        _stable(folder, root, info, mid, initial)

    values = {}
    created = time.monotonic()
    for tag, domain in targets.items():
        if not domain:
            if progress:
                progress(tag, NO_STATION)
            continue
        if progress:
            progress(tag, "正在独立取样")
        check()
        try:
            if policy.TARGETS.get(tag) == domain:
                values[tag] = unicast(reference(loc, config, tag, **options))
            else:
                values[tag] = unicast(reference(loc, config, tag, domain, **options))
        except (Gate, sampling.Interrupted):
            raise
        except (Refused, OSError, ValueError, subprocess.SubprocessError):
            # An unreachable station affects this row only. Never retry with
            # an alternate exit or fall back to a machine-wide proxy.
            if progress:
                progress(tag, "独立取样失败")
        check()
        if progress and tag in values:
            progress(tag, "独立取样成功")
    require(values, "没有取得独立对照。请核实所选线路及回显站后重新取样。")
    if progress:
        for tag in repeated(values):
            progress(tag, "对照 IP 相同")
    single_core.sampling_guard(loc, cancel=cancel)
    return Baseline(created, values, mid, root.name, info["project"], info["files"][mid], targets)


def compare(folder, mid, baseline, progress=None, *, on_ip=None, expected_runtime=None):
    publish.available(folder)
    root, p, info = publish.current(folder)
    check_baseline(baseline, mid, root, info)
    require(mid not in info.get("deferred", {}), variants.REVIEW)
    config = compose.generate(p, mid=mid, anchors=publish.anchors(root, info))[mid]
    route = _rule_state(books.for_mode(p, mid), config)
    targets = route["targets"]
    require(
        (baseline.targets if baseline.targets is not None else policy.TARGETS) == targets,
        "检测目标已改变，请重新建立对照",
    )
    require_comparable(route)
    first = running(folder, mid)
    if expected_runtime is not None and expected_runtime != digest((root.name, first)):
        raise Gate("reload", "核对后监听进程发生变化，请重新核对加载。未发送比较请求")
    initial = _source_stamp(p["location"])
    result, observed = {}, {}

    def check():
        check_baseline(baseline, mid, root, info)
        _stable(folder, root, info, mid, initial)
        # A GUID copy can be replaced even if the live file and PID did not
        # change. Stop before any further request in that case.
        _, code, detail = _selection(folder, p, info, mid, initial[0], "自定义配置")
        if code != "selected":
            raise Gate(code, detail)
        if first != observe(p["location"]):
            raise Gate("reload", "检测期间监听进程变化，结果作废，请重新核对")

    for tag, domain in targets.items():
        skipped = unavailable(tag, route, baseline)
        if skipped:
            result[tag] = skipped
        else:
            if progress:
                progress(tag, "核对当前线路")
            check()
            if progress:
                progress(tag, "正在比较出口")
            try:
                observed[tag] = unicast(query(first["address"], first["port"], domain))
            except (Refused, OSError, ValueError, subprocess.SubprocessError):
                result[tag] = FAILED
            check()
        if progress:
            progress(tag, result.get(tag, "已响应，待复核"))
    if first != running(folder, mid):
        raise Gate("reload", "检测期间发生重载，结果作废，请重新核对")
    check()
    same = repeated(baseline.values) | repeated(observed)
    for tag, ip in observed.items():
        result[tag] = SAME if tag in same else MATCH if ip == baseline.values[tag] else CHANGED
        if on_ip:
            on_ip(tag, ip)
        if progress:
            progress(tag, result[tag])
    return {tag: result[tag] for tag in targets}
