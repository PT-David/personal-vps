"""Bounded, read-only evidence for the active entry. Only allowlisted facts leave this module."""

import os
import subprocess
from pathlib import Path

import inbounds as spec
import native_tun
import publish
import sources
from common import Refused, digest, file_json, one, require
from inbounds import ABSENT, NAMES, UNKNOWN

NA = "不适用"
MISMATCH = "不一致"
FRONT = "已见前置进程"
EXTRA = "有其他同源核心"
CLEAN = "未见同源前置进程"
ERRORS = (
    ValueError,
    TypeError,
    IndexError,
    KeyError,
    AttributeError,
    OSError,
    RecursionError,
    subprocess.SubprocessError,
)

# Only siblings of this particular running core. Never emit a path, PID, username
# or command line. A stale configPre.json or the GUI preference is not evidence.
SIBLINGS = r"""
$m=Get-CimInstance Win32_Process -Filter ('ProcessId='+[int]$env:P3_PID)
if (!$m -or !$m.CommandLine -or $m.ExecutablePath -ne $env:P3_CORE) {return}
$exe=[regex]::Escape($env:P3_CORE)
$cfg=[regex]::Escape($env:P3_LIVE)
if ($m.CommandLine -notmatch ('^\s*(?:"?'+$exe+'"?|"?xray\.exe"?)\s+run\s+-c\s+(?:"?config\.json"?|"?'+$cfg+'"?)\s*$')) {return}
$p=Get-CimInstance Win32_Process -Filter ('ProcessId='+[int]$m.ParentProcessId)
if (!$p -or $p.ExecutablePath -ne $env:P3_GUI -or !$p.CreationDate -or !$m.CreationDate -or
    $p.CreationDate -gt $m.CreationDate) {return}
$children=Get-CimInstance Win32_Process -Filter ('ParentProcessId='+[int]$p.ProcessId)
$result='none'
$present=$false
foreach($c in $children) {
  if ($c.ProcessId -eq $m.ProcessId) {$present=$true; continue}
  if ($c.Name -notin 'sing-box.exe','sing-box-client.exe','xray.exe','v2ray.exe','mihomo.exe') {continue}
  if (!$c.CommandLine -or !$c.ExecutablePath -or !$c.CreationDate -or $c.CreationDate -lt $p.CreationDate) {return}
  $path=[regex]::Escape($env:P3_PRE)
  if ($c.CommandLine -match ('\srun\s+-c\s+"?(?:configPre\.json|'+$path+')"?(\s|$)')) {
    $result='seen'
  } elseif ($result -ne 'seen') {
    $result='extra'
  }
}
$live=Get-Process -Id $m.ProcessId -ErrorAction Stop
if ($present -and $live.StartTime.ToFileTimeUtc() -eq [long]$env:P3_STAMP) {$result}
"""


def attempt(fn, fallback=None):
    try:
        return fn()
    except ERRORS:
        return fallback


def frontend(loc, seen):
    if os.name != "nt" or not seen:
        return UNKNOWN
    answer = sources.windows_query(
        SIBLINGS,
        "核对同源核心",
        P3_STAMP=str(seen["stamp"]),
        P3_LIVE=str(sources.live_path(Path(loc["data"]))),
        P3_PID=str(seen["pid"]),
        P3_GUI=str(Path(loc["root"]) / "v2rayN.exe"),
        P3_CORE=loc["core"],
        P3_PRE=str(Path(loc["data"]) / "binConfigs/configPre.json"),
    )
    return {"seen": FRONT, "none": CLEAN, "extra": EXTRA}.get(answer, UNKNOWN)


def active_copy(root, index):
    files = sources.custom_files(root)
    item = one((i for i in files if i["IndexId"] == index), "未确认活动副本")
    return file_json(publish.unique_path(root, files, item))


def generated_copy(snapshot, records, index):
    root, _, info = snapshot
    mid = one((k for k, r in records.items() if r["id"] == index), "绑定未确认")
    path = root / "import" / (publish.identifier(mid) + ".json")
    require(mid in info["files"] and path.resolve() == path and not path.is_symlink(), "本地版本未确认")
    cfg = file_json(path)
    require(digest(cfg) == info["files"][mid], "本地版本已改变")
    return cfg


def match(left, right):
    if left is None or right is None:
        return UNKNOWN
    return "一致" if digest(left) == digest(right) else MISMATCH


def blank(value):
    return dict.fromkeys((*NAMES, "fake"), value)


def gui_rows(app):
    requested = spec.expectation(app)
    result = blank(ABSENT)
    result["fake"] = "已请求" if spec.fake_enabled(app) else "关闭"
    for tag, s in requested.items():
        result[tag] = s.safe() if "SniffingEnabled" in app["Inbound"][0] else UNKNOWN
    return result


def entry(cfg, tag):
    # A foreign tag on a TUN is not a supported native entry, nor proof of its absence.
    items = [i for i in cfg["inbounds"] if i.get("tag") == tag]
    if tag == "tun" and any(i.get("protocol") == "tun" and i.get("tag") != tag for i in cfg["inbounds"]):
        return UNKNOWN
    if not items:
        return ABSENT
    item = one(items, "重复入口")
    require(item["protocol"] in (("tun",) if tag == "tun" else ("mixed", "socks")), "入口协议异常")
    if "sniffing" not in item:
        return UNKNOWN
    row = spec.read(item).safe()
    if tag != "tun":
        row["udp"] = spec.flag(item.get("settings", {}).get("udp", False))
    return row


def file_rows(app, cfg, missing):
    if not isinstance(cfg, dict) or not isinstance(cfg.get("inbounds"), list):
        return blank(missing)
    rows = {k: attempt(lambda: entry(cfg, k), UNKNOWN) for k in NAMES}
    try:
        rows["fake"] = spec.fake_state(app, cfg)
    except Refused:
        rows["fake"] = MISMATCH
    except ERRORS:
        rows["fake"] = UNKNOWN
    return rows


def native(cfg, missing):
    if not isinstance(cfg, dict) or not isinstance(cfg.get("inbounds"), list):
        return missing
    if any(i.get("protocol") == "tun" for i in cfg["inbounds"]):
        return "有"
    if not all(isinstance(i.get("protocol"), str) for i in cfg["inbounds"]):
        return UNKNOWN
    return ABSENT


def owners(cfg, seen, loc, owner):
    results = dict.fromkeys(NAMES, UNKNOWN)
    if not seen or not cfg:
        return results
    pid_stamp = (seen["pid"], seen["stamp"])
    for item in cfg["inbounds"]:
        key = item.get("tag")
        if not isinstance(key, str) or key not in NAMES or key == "tun":
            continue
        port = item.get("port")
        if type(port) is not int or not 0 < port <= 65535:
            continue
        actual = attempt(lambda: owner(port, loc["core"]))
        if actual:
            same_address = key != "socks" or actual[0] == seen["address"]
            results[key] = "匹配" if same_address and actual[1:] == pid_stamp else MISMATCH
    return results


def families(cfg, custom):
    """A name and link status do not prove a route, a policy, or traffic ownership."""
    system = native_tun.families()
    unknown = (native_tun.UNKNOWN, native_tun.UNKNOWN)

    def routes(source):
        if not source:
            return unknown
        if not native_tun.kind(source):
            return native_tun.NONE, native_tun.NONE
        tun = next(i for i in source["inbounds"] if i.get("tag") == "tun")
        return native_tun.coverage(tun["settings"].get("autoSystemRoutingTable"))

    return dict(
        system=system.summary(),
        competing=system.competing,
        global6=system.global6,
        device={None:native_tun.UNKNOWN, False:"未见在用", True:"见在用"}[system.device],
        runtime=list(attempt(lambda: routes(cfg), unknown)),
        custom=list(attempt(lambda: routes(custom), unknown)),
    )


PROXY_ONLY = "普通版只处理交给本机代理的请求，其他应用可能直连。"
PAUSE = "开关已开，普通文件未接管。暂停敏感请求。"
LEAVE = "确认普通版已重载后关闭 TUN，再核对网卡、路由和 DNS。"
RETURN = "先选已核对的普通版并重启服务，再关闭 TUN。复查网卡、路由和 DNS。"
REVERSE = "开关已关，文件仍有原生入口。暂停请求，回普通版重载并核对网卡、路由和 DNS。"
GUIDE = "先到活动组合的「组合详情 → 切换检查」核对配对和权限。"


def transition(mode, runtime, custom=None):
    """The same middle state occurs on entry and exit. No timers or inferred intent."""
    if mode == "原生" and ABSENT in (runtime, custom):
        return "middle" if runtime == ABSENT else "pending"
    if mode == "未启用" and "有" in (runtime, custom):
        return "reverse"
    if mode == "前置核心":
        return "front"
    if mode == UNKNOWN or runtime not in ("有", ABSENT):
        return "unknown"
    return "native" if runtime == "有" else "ordinary"


def directions(enter, leave=LEAVE):
    return f"{PAUSE}\n准备进入　{enter}\n准备退出　{leave}"


def switch_status(data):
    """Keep load identity and system-wide forwarding claims separate on every screen."""
    native_files = data["native"]
    kind = transition(data["guiTun"], native_files["runtime"], native_files["custom"])
    family = data["families"]
    ports = [tag for tag in NAMES if tag != "tun" and data["runtime"][tag] != ABSENT]
    if data["changed"]:
        kind = "changed"
    elif data["front"] in (FRONT, EXTRA) or family["competing"]:
        kind = "conflict"
    elif kind in ("native", "ordinary"):
        if native_files["runtime"] == "有" and (
            family["runtime"][0] != native_tun.FULL or
            (family["global6"] and family["runtime"][1] != native_tun.FULL) or
            native_tun.PARTIAL in family["runtime"]
        ):
            kind = "range"
        elif family["device"] == ("未见在用" if kind == "native" else "见在用"):
            kind = "adapter"
        elif data["front"] != CLEAN or any(data["owners"][tag] != "匹配" for tag in ports):
            kind = "process"
        elif family["device"] == native_tun.UNKNOWN:
            kind = "unknown"
    label = {
        "middle": "普通版未接管", "reverse": "仍有 TUN 入口", "pending": "切换待重载",
        "native": "接管未验证", "changed": "状态已变化", "range": "范围待核对",
        "conflict": "有其他核心或隧道", "adapter": "网卡状态异常", "front": "前置方式待核对",
        "process": "进程待核对", "unknown": "接管状态未核实", "ordinary": "",
    }[kind]
    return dict(kind=kind, label=label)


def conclusion(data, verified):
    live, native_files = data["runtime"], data["native"]
    expected, mode = data["gui"], data["guiTun"]
    if data["front"] == EXTRA:
        return ("同一 v2rayN 还有其他核心", "暂停切换，检查并结束其他测试或重载。勿按进程名称结束程序。")
    if data["families"]["competing"]:
        return ("可能有其他隧道在用", "暂停切换，核对网卡和归属。不要删除其他网卡。")
    if mode == "前置核心" or data["front"] == FRONT:
        return ("前置核心需另行核实", "工作台暂不支持继承前置 TUN。请保留原配置，在 v2rayN 查看核心和日志。")
    status = transition(mode, native_files["runtime"], native_files["custom"])
    if status == "middle":
        return "TUN 开关与文件不一致", directions(GUIDE)
    if status == "pending":
        return "TUN 开关与文件不一致", "选中的普通副本与运行文件不同。暂停请求，核实目标并重载后再查。"
    if status == "reverse":
        return "TUN 开关与文件不一致", REVERSE
    if native_files["runtime"] == "有" and data["families"]["global6"] and (
        data["families"]["runtime"][1] != native_tun.FULL
    ):
        return "原生路由范围不全", "检测到全局 IPv6，未核实 IPv6 完整覆盖。请回普通版重新核对，保留防护。"
    if native_files["runtime"] == "有" and native_tun.PARTIAL in data["families"]["runtime"]:
        note = "副本和运行文件不一致。" if data["runtimeMatch"] == MISMATCH else ""
        return ("TUN 路由只覆盖部分地址", note + "请先回普通版重载，核对完整前缀及在用地址族。不要关闭防护。")
    if MISMATCH in (data["generatedMatch"], data["runtimeMatch"]):
        return (
            "生成版、副本或运行文件不一致",
            "请核对所选 Custom 的绑定、写入版本和上次加载时间。工作台不会自动重载。",
        )
    device = data["families"]["device"]
    if native_files["runtime"] == "有":
        if device == "未见在用":
            return ("有 TUN 入口，未见在用网卡", "请回普通版重载，核对权限、服务日志和网络恢复状态。")
    elif native_files["runtime"] == ABSENT and device == "见在用":
        return ("运行文件无 TUN，仍见在用网卡", "请先停用测试，核对服务和网卡归属，勿删除其他网卡。")
    if not verified or live["fake"] == MISMATCH:
        return ("入口或防护待核对", "请对照下方的 GUI 预期和运行文件，再到「检查详情」查看未通过项。")
    if MISMATCH in data["owners"].values():
        return ("入口监听进程不一致", "请核对本机端口占用。只有与主入口同一进程的监听才标为匹配。")
    rows = [live[tag] for tag in NAMES if live[tag] != ABSENT]
    if (
        mode == UNKNOWN
        or not rows
        or any(not isinstance(r, dict) for r in rows)
        or expected["socks"] == UNKNOWN
    ):
        return ("入口嗅探未核实", "缺少完整配置。请确认安装和数据目录，等待 v2rayN 保存完成后再检查。")
    active = [r for r in rows if r["enabled"]]
    if not active:
        return ("入口嗅探已关闭", "保留当前设置。只给 IP 时不能靠读取 TLS 或 HTTP 内容找出域名。")
    names = [
        k
        for k in ("TLS", "HTTP", "QUIC")
        if all(
            k in r["protocols"]
            and not r["metadataOnly"]
            and r["exclusions"] == ABSENT
            and (k != "QUIC" or r.get("udp", True))
            for r in rows
        )
    ]
    label = {1: "主入口", 2: "主、第二入口"}.get(len(rows), f"{len(rows)} 个入口")
    if len(rows) == 2 and live["socks2"] == ABSENT:
        label = "两个入口"
    summary = label + "已配置 " + " / ".join(names) if names else "按入口核对域名识别能力"
    if any(data["owners"][tag] == UNKNOWN for tag in NAMES if tag != "tun" and live[tag] != ABSENT):
        return (summary, "部分监听进程未核实。请等待 v2rayN 完成加载，再检查当前节点。")
    return (summary, "本机检查只核对配置和进程。请在下表选择入口查看继承关系。")


def inspect(folder, loc, app, profile, snapshot, records, seen, owner, verified):
    """Even when the publication guard failed, show the evidence still safe to read."""
    root = Path(loc["data"])
    cfg = attempt(lambda: file_json(sources.live_path(root)))
    mode = attempt(lambda: spec.tun_mode(app), UNKNOWN)
    index, _, kind = profile or (None, None, "未知")
    missing = NA if kind == "普通节点" else UNKNOWN
    custom = generated = None
    if index and kind == "自定义配置" and app and index == app.get("IndexId"):
        custom = attempt(lambda: active_copy(root, index))
        if snapshot and records and snapshot[1]["location"] == loc:
            generated = attempt(lambda: generated_copy(snapshot, records, index))
    changed = bool(seen and (seen["index"] != index or attempt(lambda: digest(cfg)) != seen["file"]))
    if changed:
        seen = None
    front = attempt(lambda: frontend(loc, seen), UNKNOWN)
    processes = attempt(lambda: owners(cfg, seen, loc, owner), dict.fromkeys(NAMES, UNKNOWN))

    # Windows may reload during the local process query. Do not join observations
    # from different snapshots, even when the user selects the same label again.
    def stable():
        if app is not None and digest(sources.app_settings(root)) != digest(app):
            return False
        if cfg is not None and digest(file_json(sources.live_path(root))) != digest(cfg):
            return False
        if custom is not None and digest(active_copy(root, index)) != digest(custom):
            return False
        if generated is not None:
            current = publish.current(folder)
            if current[0] != snapshot[0] or current[2] != snapshot[2] or records != publish.managed(folder):
                return False
        return True

    changed = changed or (seen is not None and processes["socks"] != "匹配") or not attempt(stable, False)
    if changed:
        cfg = custom = generated = None
        processes = dict.fromkeys(NAMES, UNKNOWN)
        front = mode = missing = UNKNOWN
        app = None
    data = dict(
        changed=changed,
        native=dict(
            generated=attempt(lambda: native(generated, missing), UNKNOWN),
            custom=attempt(lambda: native(custom, missing), UNKNOWN),
            runtime=attempt(lambda: native(cfg, UNKNOWN), UNKNOWN),
        ),
        guiRouteOnly=attempt(lambda: "开" if spec.flag(app["Inbound"][0]["RouteOnly"]) else "关", UNKNOWN),
        guiTun=mode,
        families=families(cfg, custom),
        gui=attempt(lambda: gui_rows(app), blank(UNKNOWN)),
        generated=file_rows(app, generated, missing),
        custom=file_rows(app, custom, missing),
        runtime=file_rows(app, cfg, UNKNOWN),
        generatedMatch=attempt(lambda: match(generated, custom), UNKNOWN) if missing != NA else NA,
        runtimeMatch=attempt(lambda: match(custom, cfg), UNKNOWN) if missing != NA else NA,
        owners=processes,
        front=front,
        traffic=UNKNOWN,
    )
    if changed:
        data.update(
            summary="检查期间配置或主监听可能变化",
            action="本次结果已作废。请等待 v2rayN 完成重载，再检查当前节点。",
        )
    else:
        data["summary"], data["action"] = conclusion(data, verified)
    data["switch"] = switch_status(data)
    if data["switch"]["kind"] == "ordinary" and verified:
        data["action"] = PROXY_ONLY + " PAC 可按网址直连，应用自带 SOCKS 依其设置。"
    elif data["switch"]["kind"] == "native" and verified:
        data["action"] = "代理监听和配置不能证明接管。请在切换检查核对系统路由，另验无代理应用的受控收包。"
    elif data["switch"]["kind"] == "process" and data["front"] == UNKNOWN:
        data["action"] += " 无法确认同一实例，请核对权限和核心。"
    return data
