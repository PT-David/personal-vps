"""Read-only observations and explicit, session-only egress comparison. No direct retry."""

import ctypes as c
import ipaddress
import os
import secrets
import socket
import struct
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import books
import egress
import compose
import policy
import publish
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
        tun = app.get("TunModeItem", {})
        report["tun"] = (
            "未启用"
            if not tun.get("EnableTun")
            else ("前置核心" if tun.get("EnableLegacyProtect", True) else "原生")
        )
        report["strictRequested"] = bool(tun.get("EnableTun") and tun.get("StrictRoute", True))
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
    if snapshot and loc == snapshot[1]["location"]:
        directory, p, manifest = snapshot
        if seen:
            runtime = digest((directory.name, seen))
        report["generatedUTC"] = manifest["utc"]
        check("节点及基线与生成版一致", lambda: identical(p, manifest))
        records = check("绑定记录", lambda: publish.managed(folder))
        for n, (mid, h) in enumerate(manifest["files"].items(), 1):
            copies = check(f"组合 {n} 副本", lambda: publish.copies(folder, mid))
            if report["steps"]["程序与核心版本"] == "通过":
                check(f"组合 {n} 语法", lambda: publish.syntax(loc, directory / "import" / (mid + ".json")))
            managed = "未绑定"
            if records and mid in records:
                bound = check(f"组合 {n} 绑定关系", lambda: publish.bound_file(folder, mid))
                managed = ("最新" if records[mid]["hash"] == h else "待更新") if bound else "异常"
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
                and report["steps"]["节点及基线与生成版一致"] == "通过"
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
                    code = "ready" if loaded else "config"
            report["modes"].append(
                dict(
                    number=n,
                    copies=len(copies) if copies is not None else None,
                    managed=managed,
                    loaded=loaded,
                    code=code,
                    egress="未验证",
                )
            )
    return report, runtime


def inspect_desktop(folder, loc):
    """Keep the local profile label out of diagnostic and export objects."""
    local = {}
    report, runtime = inspect_all(folder, loc, local=local)
    return report, runtime, local


def identical(project, manifest):
    require(
        {k: digest(v) for k, v in compose.generate(project).items()} == manifest["files"],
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
    require(
        set(baseline.values) == set(policy.EXITS) and len(set(baseline.values.values())) == 2,
        "对照不完整或两个出口无法区分，请重新建立",
    )


def _rule_state(p, config):
    inbounds = {i["tag"] for i in config["inbounds"]} | {"dns-module"}
    positions = policy.target_positions(p, inbounds)
    missing = [
        tag
        for tag, domain in policy.TARGETS.items()
        if not any("full:" + domain in r.get("domain", []) for r in p["rules"])
    ]
    return dict(
        rules_ok=positions.keys() == policy.TARGETS.keys(),
        rule_positions=positions,
        rule_inbounds=sorted(inbounds),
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
    if status == "drift":
        return target, "drift", "绑定文件缺失或被外部修改。请在设置核对绑定，保留原文件"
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


def _checked_observation(folder, p, info, mid, index):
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
    rules = _rule_state(books.for_mode(p, mid), cfg)
    runtime = None
    try:
        sources.check_version(loc)
        identical(p, info)
        if code == "selected":
            publish.syntax(loc, root / "import" / (mid + ".json"))
            runtime = digest((root.name, _checked_observation(folder, p, info, mid, index)))
            code, detail = "ready", "活动自定义配置、运行文件和监听进程均匹配"
    except Gate as exc:
        code, detail = exc.code, reason(exc)
    except Exception as exc:
        code, detail = "config", "本机配置核对未通过。" + reason(exc)
    return dict(
        target=target,
        active=active,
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
    _, p, info = publish.current(folder)
    loc = p["location"]
    sources.check_version(loc)
    identical(p, info)
    index, _, kind = _profile(Path(loc["data"]))
    _, code, detail = _selection(folder, p, info, mid, index, kind)
    if code != "selected":
        raise Gate(code, detail)
    return _checked_observation(folder, p, info, mid, index)


def query(host, port, domain, auth=""):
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
    require(ip.version == 4 and ip.is_global, "未得到公网 IPv4，无法判断出口")
    return ip


def reference(loc, cfg, tag):
    # One outbound only. No TUN/system settings or GUI listener changes.
    user, password = secrets.token_hex(10), secrets.token_hex(18)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    outbound = next(x for x in cfg["outbounds"] if x["tag"] == tag)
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
    with subprocess.Popen(
        [str(core), "run", "-c", "stdin:"],
        stdin=subprocess.PIPE,
        cwd=core.parent,
        env=publish.assets(loc),
        creationflags=NO_WINDOW,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as child:
        try:
            child.stdin.write(packed(sample).encode())
            child.stdin.close()
            host, pid, stamp = listener(port, core, 16)
            require(pid == child.pid and child.poll() is None, "临时 Xray 对照监听与启动进程不一致")
            result = query(host, port, policy.TARGETS[tag], user + ":" + password)
            require(child.poll() is None and owner(port, core) == (host, pid, stamp), "对照期间进程改变")
            return result
        finally:
            if child.poll() is None:
                child.kill()


def _require_pair(p, mid):
    require(
        mid in p["modes"] and egress.legacy_pair(books.for_mode(p, mid), p["modes"][mid]),
        "当前组合未核验。本版只对原双出口建立对照，未发出请求。",
    )


def establish(folder, mid, progress=None):
    publish.available(folder)
    root, p, info = publish.current(folder)
    _require_pair(p, mid)
    require(mid in info["files"], "目标组合已移除，请重新核对")
    sources.check_version(p["location"])
    identical(p, info)
    config = file_json(root / "import" / (mid + ".json"))
    values = {}
    for tag in policy.EXITS:
        if progress:
            progress(tag, "正在独立取样")
        try:
            require(publish.state(folder)["active"] == root.name, "配置已更新，停止建立对照")
            values[tag] = reference(p["location"], config, tag)
        except Exception as exc:
            if progress:
                progress(tag, "独立取样失败")
            raise Refused({"LC": "莱卡云", "HOME": "家宽"}[tag] + "独立对照失败。" + reason(exc)) from None
        if progress:
            progress(tag, "独立取样成功")
    if len(set(values.values())) != 2:
        if progress:
            for tag in policy.EXITS:
                progress(tag, "两出口无法区分")
        raise Refused("两个独立对照出口相同，无法区分。请核实两条原节点的实际归属")
    publish.available(folder)
    current, project, manifest = publish.current(folder)
    require(root == current and info == manifest, "建立对照时配置版本改变，请重新建立")
    identical(project, manifest)
    return Baseline(time.monotonic(), values, mid, root.name, info["project"], info["files"][mid])


def compare(folder, mid, baseline, progress=None, *, on_ip=None, expected_runtime=None):
    publish.available(folder)
    root, p, info = publish.current(folder)
    _require_pair(p, mid)
    check_baseline(baseline, mid, root, info)
    config = compose.generate(p)[mid]
    require(
        _rule_state(books.for_mode(p, mid), config)["rules_ok"],
        "请将两条正确的无附加条件回显域名规则置顶，保存更新并重载，避免检测流量意外直连",
    )
    first = running(folder, mid)
    if expected_runtime is not None and expected_runtime != digest((root.name, first)):
        raise Gate("reload", "核对后监听进程发生变化，请重新核对加载。未发送比较请求")
    result = {}

    def unchanged():
        publish.available(folder)
        latest, _, manifest = publish.current(folder)
        check_baseline(baseline, mid, latest, manifest)

    for tag, domain in policy.TARGETS.items():
        if progress:
            progress(tag, "核对当前线路")
        try:
            require(first == observe(p["location"]), "检测前监听变化，已中止。请在服务稳定后重新核对")
            unchanged()
        except Exception:
            if progress:
                progress(tag, "核对失败，未请求")
            raise
        if progress:
            progress(tag, "正在比较出口")
        try:
            ip = query(first["address"], first["port"], domain)
        except Exception as exc:
            if progress:
                progress(tag, "比较请求失败")
            raise Refused({"LC": "莱卡云", "HOME": "家宽"}[tag] + "出口检测失败。" + reason(exc)) from None
        try:
            require(first == running(folder, mid), "检测期间发生重载，结果作废，请重新核对")
            unchanged()
        except Exception:
            if progress:
                progress(tag, "复核失败，结果作废")
            raise
        # Send only post-checked addresses to the local display. Statuses stay safe to export.
        if on_ip:
            on_ip(tag, ip)
        result[tag] = "与对照一致" if ip == baseline.values[tag] else "不一致，需核实"
        if progress:
            progress(tag, result[tag])
    return result
