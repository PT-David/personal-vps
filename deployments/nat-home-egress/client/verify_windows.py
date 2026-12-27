"""Read-only observations and explicit, session-only egress comparison. No direct retry."""

import ctypes as c
import ipaddress
import os
import secrets
import socket
import struct
import subprocess
import time
from pathlib import Path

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
    require(stamp / 1e7 - 11644473600 >= path.stat().st_mtime - 1, "运行文件在进程启动后变更，无法确认重载")
    require(
        live == file_json(path) and app.get("IndexId") == sources.app_settings(root).get("IndexId"),
        "读取时节点或运行文件发生变化，请等待重载结束",
    )
    return dict(address=host, port=port, pid=pid, stamp=stamp, file=digest(live), index=app.get("IndexId"))


def diagnose(folder=DEFAULT, loc=None):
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
        return report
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
    seen = check("主 mixed 与进程归属", lambda: observe(loc))
    if snapshot and loc == snapshot[1]["location"]:
        directory, p, manifest = snapshot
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
            loaded = bool(
                report["steps"].get(f"组合 {n} 语法") == "通过"
                and report["steps"]["节点及基线与生成版一致"] == "通过"
                and report["steps"]["全局入站与防护"] == "通过"
                and seen
                and copies
                and seen["file"] == h
                and any(x["IndexId"] == seen["index"] for x in copies)
            )
            report["modes"].append(
                dict(
                    number=n,
                    copies=len(copies) if copies is not None else None,
                    managed=managed,
                    loaded=loaded,
                    egress="未验证",
                )
            )
    return report


def identical(project, manifest):
    require(
        {k: digest(v) for k, v in compose.generate(project).items()} == manifest["files"],
        "节点或全局设置已变，请预览后重新生成",
    )


def running(folder, mid):
    _, p, info = publish.current(folder)
    loc = p["location"]
    sources.check_version(loc)
    identical(p, info)
    obs = observe(loc)
    require(
        obs["file"] == info["files"][mid]
        and any(item["IndexId"] == obs["index"] for item in publish.copies(folder, mid)),
        "当前选择、副本和运行文件未同时匹配。请在 v2rayN 选择对应自定义节点并重载",
    )
    return obs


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


def establish(folder, mid):
    root, p, info = publish.current(folder)
    sources.check_version(p["location"])
    identical(p, info)
    config = file_json(root / "import" / (mid + ".json"))
    values = {}
    for tag in policy.EXITS:
        try:
            values[tag] = reference(p["location"], config, tag)
        except Exception as exc:
            raise Refused(tag + " 独立对照失败。" + reason(exc)) from None
    require(len(set(values.values())) == 2, "两个对照出口相同，无法区分。请核实原节点归属")
    return (time.monotonic(), values, info["project"])


def compare(folder, mid, baseline):
    _, p, info = publish.current(folder)
    require(
        baseline and time.monotonic() - baseline[0] < 1800 and info["project"] == baseline[2],
        "对照未建立、已过 30 分钟或本地版本变化，请重新建立",
    )
    # Require clear, unconditional domain routes before sending requests to the user's listener.
    rules = policy.validate(p, {i["tag"] for i in compose.generate(p)[mid]["inbounds"]} | {"dns-module"})
    for tag, domain in policy.TARGETS.items():
        require(
            any(r == dict(type="field", domain=["full:" + domain], outboundTag=tag) for r in rules[:2]),
            "请在规则页将两条出口回显域名置顶后生成、应用和重载，避免检测流量意外直连",
        )
    first = running(folder, mid)
    result = {}
    for tag, domain in policy.TARGETS.items():
        require(first == observe(p["location"]), "检测前监听变化，已中止")
        try:
            ip = query(first["address"], first["port"], domain)
        except Exception as exc:
            raise Refused(tag + " 出口检测失败。" + reason(exc)) from None
        require(
            first == running(folder, mid) and time.monotonic() - baseline[0] < 1800, "重载或对照过期，请重测"
        )
        result[tag] = "与对照一致" if ip == baseline[1][tag] else "不一致，需核实"
    return result
