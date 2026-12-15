"""Read only local v2rayN 7.25.6 data. No writes to any v2rayN directory."""
from contextlib import closing, contextmanager
import os
from pathlib import Path
import re
import sqlite3
import subprocess

from modes import BUILTINS, LABEL, ROLES, TARGETS, anchor, decode, normalize, one, require

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def windows_query(script, **values):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    ps = "$ErrorActionPreference='Stop';[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
    result = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", ps + script],
                            capture_output=True, creationflags=NO_WINDOW, timeout=12,
                            env={**os.environ, **values})
    require(result.returncode == 0, "Windows 只读查询未完成，请确认 v2rayN 已启动且当前用户可读取进程")
    return result.stdout.decode("utf-8-sig").strip()


def discover():
    """Only known locations. Never run a discovered executable during discovery."""
    roots = []
    if os.name == "nt":
        try:
            roots.extend(Path(p).parent for p in windows_query(
                "Get-Process -Name v2rayN -ErrorAction SilentlyContinue | ForEach-Object { $_.Path }"
            ).splitlines() if p)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    here = Path(__file__).resolve().parent
    roots.extend([here, here.parent])
    for name in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)", "USERPROFILE"):
        if os.getenv(name):
            parent = Path(os.environ[name])
            for sub in ("", "Programs", "Downloads", "Desktop"):
                roots.extend(parent / sub / app for app in ("v2rayN", "v2rayN-windows-64"))
    if os.name == "nt":
        roots += [Path(f"{drive}:/Program Files/v2rayN-windows-64") for drive in "CDE"]
    return list(dict.fromkeys(p for p in roots if (p / "v2rayN.exe").is_file() and database(p).is_file()))


def database(root):
    return root / "guiConfigs" / "guiNDB.db"


def live_path(root):
    return root / "binConfigs" / "config.json"


def app_settings(root):
    return decode((root / "guiConfigs" / "guiNConfig.json").read_bytes())


def check_app(root):
    require((root / "v2rayN.exe").is_file(), "请选择含 v2rayN.exe 的安装目录")
    if os.name == "nt":
        v = windows_query("(Get-Item -LiteralPath $env:P3_APP).VersionInfo.ProductVersion",
                          P3_APP=str(root / "v2rayN.exe"))
        require(re.match(r"^[vV]?7\.25\.6(?:\D|$)", v), "只支持 v2rayN 7.25.6，请核实所选目录和程序版本")


@contextmanager
def reader(root):
    db = database(root)
    require(db.is_file(), "未找到 guiConfigs 下的 guiNDB.db，请重新选择目录")
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as con:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA query_only=ON")
        con.execute("PRAGMA trusted_schema=OFF")
        con.execute("BEGIN")
        yield con


def catalog(root):
    with reader(root) as con:
        rules = list(con.execute("SELECT Remarks,Enabled,IsActive FROM RoutingItem ORDER BY Sort"))
        nodes = list(con.execute("SELECT Remarks,ConfigType,Finalmask FROM ProfileItem "
                                 "WHERE ConfigType IN (5,7) ORDER BY Remarks"))
    choices = {}
    for role in ROLES:
        choices[role] = [r[0] for r in nodes if r[0] and r[1] == (5 if role.endswith("vl") else 7)
                         and role.endswith("hop") == ("udphop" in (r[2] or "").lower())]
    return dict(rules=[r[0] for r in rules if r[1] and r[0]], choices=choices,
                active=next((r[0] for r in rules if r[2]), None))


def selection(root, rule_name, names, clipboard=None):
    """Return ordered GUI rules, six native profiles and the chosen routing record."""
    require(set(names) == set(ROLES) and all(isinstance(n, str) and n and n.strip() == n for n in names.values()),
            "请选择六个独立原生节点，备注不能为空或带首尾空格")
    unique_names = {n.casefold() for n in names.values()}
    require(len(unique_names) == len(ROLES) and unique_names.isdisjoint({*BUILTINS, "home"}), "节点备注冲突")
    with reader(root) as con:
        routing = dict(one(con.execute("SELECT Id,RuleSet,Enabled,RuleNum,IsActive,DomainStrategy "
                                       "FROM RoutingItem WHERE Remarks=?", (rule_name,)), "主本不存在或同名"))
        require(routing["Enabled"] == 1, "请启用选中的规则主本")
        routing["IsActive"] = bool(routing["IsActive"]) and con.execute(
            "SELECT count(*) FROM RoutingItem WHERE IsActive=1").fetchone()[0] == 1
        rows = decode(routing.pop("RuleSet"))
        require(len(rows) == routing["RuleNum"], "规则数量与 GUI 不符，请保存后重试")
        if clipboard is not None:
            require(normalize(rows) == normalize(clipboard), "全选导出与已保存规则不符，请核对顺序")
        profiles = {}
        for role, name in names.items():
            p = dict(one(con.execute(
                "SELECT IndexId,Remarks,ConfigType,CoreType,Address,Port,Password,Sni,AllowInsecure,CertSha,"
                "PublicKey,ShortId,ProtoExtra,Finalmask,Cert,StreamSecurity,Alpn,EchConfigList,"
                "VerifyPeerCertByName,Fingerprint,SpiderX,MuxEnabled,Network "
                "FROM ProfileItem WHERE Remarks=? COLLATE NOCASE", (name,)), LABEL[role] + " 缺失或重名"))
            require(p["Remarks"] == name and p["ConfigType"] == (5 if role.endswith("vl") else 7),
                    LABEL[role] + " 类型或备注已改变，请重新选择")
            profiles[role] = p
    return rows, profiles, routing


def setup(root, rule_name, names, code, agreed):
    require(agreed is True, "请确认按出口映射。要锁定协议的规则不适用")
    require(re.fullmatch(r"[A-Za-z0-9_-]{43}", code), "请粘贴私下收到的部署校验码，无需节点链接")
    root = root.resolve()
    check_app(root)
    core = root / "bin" / "xray" / "xray.exe"
    require(core.is_file(), "未找到 bin 下的 xray/xray.exe，请核实原生 Xray 安装目录")
    rows, profiles, routing = selection(root, rule_name, names)
    ids = {k: v["IndexId"] for k, v in profiles.items()}
    require(len(set(ids.values())) == 6 and all(ids.values()), "六个节点的内部标识必须不同")
    return dict(root=str(root), rules=rule_name, rule_id=routing["Id"], names=names,
                ids=ids, code=code, by_exit=True)


def additions(prefs, targets=False):
    """Generate only local GUI import rows. Nothing is inserted automatically."""
    names = prefs["names"]
    rows, _, _ = selection(Path(prefs["root"]), prefs["rules"], names)
    saved = normalize(rows) if rows else []
    enabled = {r.get("outboundTag") for r in saved if r["enabled"] and r.get("ruleType") != 2}
    result = []
    if targets:
        for group, domain in TARGETS.items():
            tag = "proxy" if group == "LC" else names["home-hy"]
            existing = [r for r in saved if "full:" + domain in r.get("domain", []) and r["enabled"]]
            if not existing:
                result.append(dict(enabled=True, remarks="P3 核对 " + group, ruleType=1,
                                   domain=["full:" + domain], outboundTag=tag))
    for role in ROLES[1:]:
        if names[role] not in enabled and not any(r["outboundTag"] == names[role] for r in result):
            result.append(dict(enabled=True, remarks="P3 取参 · " + LABEL[role], ruleType=1,
                               domain=[anchor(role)], outboundTag=names[role]))
    return result


def snapshot(prefs, clipboard=None):
    root = Path(prefs["root"])
    rows, profiles, routing = selection(root, prefs["rules"], prefs["names"], clipboard)
    require(prefs.get("by_exit") is True and routing["Id"] == prefs["rule_id"]
            and prefs["ids"] == {k: v["IndexId"] for k, v in profiles.items()},
            "主本或节点被替换。确认备注映射后重新运行向导")
    require(routing["IsActive"], "请先在 v2rayN 选择向导指定的主本，再同步")
    app = app_settings(root)
    require(app.get("IndexId") == profiles["lc-hy"]["IndexId"], "请先在 v2rayN 启用普通固定 HY2，再同步")
    base = decode(live_path(root).read_bytes())
    tun = [i for i in base["inbounds"] if i["protocol"] == "tun"]
    require(bool(tun) == app["TunModeItem"]["EnableTun"], "TUN 与原生配置不一致，请保持防护并核对前置核心")
    if tun and app["TunModeItem"].get("StrictRoute"):
        require({"dns", "misconfigtun"} <= set(tun[0]["settings"].get("autoSystemWfpBlockLeak", [])),
                "缺少当前严格路由的 Windows 防漏设置")
    strategy = routing["DomainStrategy"] or app["RoutingBasicItem"]["DomainStrategy"]
    require(base["routing"]["domainStrategy"] == strategy, "主本域名策略与原生配置不一致")
    defaults = {k.lower(): v for k, v in (app.get("HysteriaItem") or {}).items()}
    return base, rows, profiles, defaults
