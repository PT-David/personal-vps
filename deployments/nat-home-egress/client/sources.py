"""Read-only 7.25.6 access. The selected binary and the portable data directory may differ."""

import os
import re
import sqlite3
import subprocess
from contextlib import closing, contextmanager
from pathlib import Path

from common import Refused, decode, file_json, one, packed, require, run_local


def windows_query(script, stage, **values):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    pre = "$ErrorActionPreference='Stop';[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
    raw = run_local(
        stage,
        [str(shell), "-NoProfile", "-NonInteractive", "-Command", pre + script],
        20,
        env={**os.environ, **values},
    )
    return raw.decode("utf-8-sig").strip()


def discover(running_only=False):
    """Only known locations. Never run a discovered executable during discovery."""
    roots = []
    if os.name == "nt":
        try:
            roots.extend(
                Path(p).parent
                for p in windows_query(
                    "Get-Process -Name v2rayN -ErrorAction SilentlyContinue | ForEach-Object { $_.Path }",
                    "发现 v2rayN 进程",
                ).splitlines()
                if p
            )
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    if running_only:
        return list(dict.fromkeys(p.resolve() for p in roots if (p / "v2rayN.exe").is_file()))
    here = Path(__file__).resolve().parent
    roots.extend([here, here.parent])
    for name in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)", "USERPROFILE"):
        if os.getenv(name):
            parent = Path(os.environ[name])
            for sub in ("", "Programs", "Downloads", "Desktop"):
                roots.extend(parent / sub / app for app in ("v2rayN", "v2rayN-windows-64"))
    if os.name == "nt":
        roots += [Path(f"{drive}:/Program Files/v2rayN-windows-64") for drive in "CDE"]
    return list(dict.fromkeys(p for p in roots if (p / "v2rayN.exe").is_file()))


def database(root):
    return root / "guiConfigs" / "guiNDB.db"


def live_path(root):
    return root / "binConfigs" / "config.json"


def app_settings(root):
    try:
        settings = decode((root / "guiConfigs" / "guiNConfig.json").read_bytes())
    except (ValueError, RecursionError):
        raise Refused("v2rayN 全局设置损坏或有重复字段，请核对数据目录并等待设置保存完成") from None
    require(isinstance(settings, dict) and settings, "全局设置为空或格式异常，请在 v2rayN 核对并保存设置")
    return settings


def location(folder, data=None, core=None):
    root = Path(folder).resolve()
    require((root / "v2rayN.exe").is_file(), "安装目录应含 v2rayN.exe")
    if data:
        data = Path(data).resolve()
    else:
        local = Path(os.environ.get("LOCALAPPDATA", root)) / "v2rayN"
        choices = list(dict.fromkeys(p for p in (root, local) if database(p).is_file()))
        data = one(choices, "数据目录缺失或有多个，手选含 guiConfigs 的目录")
    require(database(data).is_file(), "请核对 v2rayN 数据目录")
    if not core:
        choices = [p / "bin/xray/xray.exe" for p in dict.fromkeys((data, root))]
        core = next((c for c in choices if c.is_file()), choices[0])
    core = Path(core).resolve()
    require(core.is_file(), "未找到 Xray，请选择实际 xray.exe")
    return dict(root=str(root), data=str(data), core=str(core))


def check_version(loc):
    if os.name == "nt":
        v = windows_query(
            "(Get-Item -LiteralPath $env:P3_APP).VersionInfo.ProductVersion",
            "读取 v2rayN 版本",
            P3_APP=str(Path(loc["root"]) / "v2rayN.exe"),
        )
        require(re.match(r"^[vV]?7\.25\.6(?:\D|$)", v), "程序版本未匹配 7.25.6，请核对安装目录")
    core = Path(loc["core"])
    version = run_local("读取 Xray 版本", [str(core), "version"], 12, cwd=core.parent)
    require(
        re.match(rb"^Xray 26\.10\.10 .*? 701af60[0-9a-f]* ", version),
        "核心版本不符，需 Xray 26.10.10 / 701af60。请核对实际核心位置",
    )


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


def profiles(root, ids=None):
    with reader(root) as db:
        if ids is None:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT IndexId, Remarks, ConfigType, Finalmask FROM ProfileItem "
                    "WHERE ConfigType IN (5,7) ORDER BY Remarks"
                )
            ]
        return {
            i: dict(
                one(
                    db.execute("SELECT * FROM ProfileItem WHERE IndexId=?", (i,)),
                    "源节点已删除或标识重复，请在节点库替换并重新核对出口",
                )
            )
            for i in ids
        }


def profiles_unchanged(root, rows, settings):
    """Reject stale choices after version probes and confirmation dialogs.

    Compare JSON types too. In particular 2.0 and 2 compare equal in Python,
    but the former is not a valid integer enum in System.Text.Json.
    """
    return packed(profiles(root, rows.keys())) == packed(rows) and packed(app_settings(root)) == packed(
        settings
    )


def routes(root, ident=None):
    with reader(root) as db:
        if ident is None:
            return [
                dict(r)
                for r in db.execute("SELECT Id,Remarks,IsActive,RuleNum FROM RoutingItem ORDER BY Sort")
            ]
        item = one(
            db.execute("SELECT RuleSet,RuleNum,DomainStrategy FROM RoutingItem WHERE Id=?", (ident,)),
            "规则集标识丢失或有歧义",
        )
        rows = decode(item[0] or "[]")
        require(rows and len(rows) == item[1], "规则集为空或尚未保存。请选择已有的正常规则集")
        return rows, item[2] or app_settings(root)["RoutingBasicItem"]["DomainStrategy"]


def custom_files(root):
    with reader(root) as db:
        return [
            dict(r)
            for r in db.execute(
                "SELECT IndexId, Address, CoreType, PreSocksPort, Remarks, ConfigType "
                "FROM ProfileItem WHERE ConfigType IN (2,13)"
            )
        ]


def extras(root):
    with reader(root) as db:
        for table in ("FullConfigTemplateItem", "DNSItem"):
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                matches = list(db.execute("SELECT * FROM " + table + " WHERE CoreType=2 AND Enabled=1"))
                if matches:
                    require(
                        table != "FullConfigTemplateItem",
                        "存在完整自定义模板，无法证明安全规则一致，停止生成",
                    )
                    return dict(one(matches, "多个 DNS 模板，无法确定保护基线"))
    return {}


def legacy(folder):
    path = folder.parent / "VPS-P3D" / "settings.json"
    if not path.is_file():
        return {}
    saved = file_json(path)
    return {k: saved.get(k, {}) for k in ("root", "rules", "names", "ids", "rule_id")}


def active_profile(root, index):
    """Local display only. A remark is never an identity, and never goes into diagnostics."""
    with reader(root) as db:
        rows = db.execute(
            "SELECT IndexId, ConfigType, Remarks FROM ProfileItem WHERE IndexId=?", (index,)
        ).fetchall()
        return dict(rows[0]) if len(rows) == 1 else None
