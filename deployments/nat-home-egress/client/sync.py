"""Windows entry point. All private material stays under the user's local profile."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
from contextlib import closing
import subprocess
import sys
import tempfile
import urllib.parse
import uuid

from modes import ROLES, Refused, decode, digest, generate, hopping, normalize, one, packed, pin, read_gui, require, unique

VERSION = "1.0"
DEFAULT = Path(os.environ.get("LOCALAPPDATA", Path.cwd())) / "VPS-P3"


def file_json(path):
    return decode(path.read_bytes())


def write_new(path, data):
    with path.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def atomic(path, value):
    temp = path.with_name("." + uuid.uuid4().hex + ".tmp")
    try:
        write_new(temp, packed(value).encode())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def transaction(folder):
    folder.mkdir(exist_ok=True, parents=True, mode=0o700)
    lock = folder / "publishing.lock"
    try:
        stream = lock.open("x")
    except FileExistsError as exc:
        raise Refused("正在发布，或上次异常退出留下了锁文件") from exc
    try:
        with stream:
            yield
    finally:
        lock.unlink(missing_ok=True)


def verify(core, config):
    result = subprocess.run([str(core), "run", "-test", "-c", str(config.resolve())],
                            cwd=core.parent, capture_output=True, timeout=45)
    require(result.returncode == 0 and b"Configuration OK" in result.stdout + result.stderr,
            "Xray 未通过校验。请核对版本、地理数据及导出的配置")


def get_version(core):
    out = subprocess.run([str(core), "version"], cwd=core.parent, capture_output=True,
                         timeout=10, check=True).stdout.decode()
    result = re.search(r"^Xray ([0-9.]+) .*? ([0-9a-f]{7,}) ", out)
    require(result is not None, "无法确认 Xray 版本")
    return result[1] + "/" + result[2][:7]


def current(folder):
    f = folder / "current.json"
    return file_json(f) if f.exists() else {"active": None, "previous": None}


def checked(folder, ident, core):
    require(ident and re.fullmatch(r"[a-f0-9]{32}", ident), "无可用版本")
    target = folder / ident
    manifest = file_json(target / "manifest.json")
    require(set(manifest["files"]) in ({"VLESS", "HY2"}, {"VLESS", "HY2", "HY2-hop"}), "文件集不完整")
    for name, signature in manifest["files"].items():
        f = target / (name + ".json")
        require(digest(file_json(f)) == signature, "备份内容已变")
        verify(core, f)
    return manifest


def publish(folder, outputs, info, core, apply):
    with transaction(folder):
        old = current(folder)
        ident = uuid.uuid4().hex
        temp = Path(tempfile.mkdtemp(dir=folder))
        try:
            info = dict(info, files={k: digest(v) for k, v in outputs.items()})
            for name, config in outputs.items():
                f = temp / (name + ".json")
                write_new(f, json.dumps(config, ensure_ascii=False, indent=2).encode())
                verify(core, f)
            write_new(temp / "manifest.json", packed(info).encode())
            before = file_json(folder / old["active"] / "manifest.json") if old["active"] else {}
            print("校验通过", info["core"], "规则 SHA-256", info["rules"])
            print("规则条数", before.get("count", 0), "→", info["count"], "已启用", info["enabled"])
            for mode in sorted(set(info["files"]) | set(before.get("files", {}))):
                label = "删除" if mode not in outputs else ("保持" if before.get("files", {}).get(mode)
                                                        == info["files"][mode] else "新增或更新")
                print(mode, label)
            if not apply:
                print("仅预览，未切换版本")
                return None
            dest = folder / ident
            temp.rename(dest)
            atomic(folder / "current.json", {"active": ident, "previous": old["active"]})
            return dest
        finally:
            if temp.exists():
                shutil.rmtree(temp)


def rollback(folder, core):
    with transaction(folder):
        state = current(folder)
        checked(folder, state["previous"], core)
        atomic(folder / "current.json", {"active": state["previous"], "previous": state["active"]})
        return folder / state["previous"]


def clipboard():
    import tkinter
    app = tkinter.Tk()
    app.withdraw()
    try:
        return app.clipboard_get()
    finally:
        app.destroy()


def parse_links(text, donors):
    result = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        u = urllib.parse.urlsplit(line.strip())
        require(u.scheme in ("hy2", "hysteria2") and not u.password, "非 HY2 链接")
        fields = unique(urllib.parse.parse_qsl(u.query, strict_parsing=True))
        require(set(fields) == {"security", "sni", "pcs", "pinSHA256", "fm", "allowInsecure"}
                and fields["security"] == "tls" and fields["allowInsecure"] == "0", "安全参数不符")
        group = one((g for g in ("lc", "home") if donors[g + "-hy"]["streamSettings"]
                     ["hysteriaSettings"]["auth"] == urllib.parse.unquote(u.username)), "密码与本机节点不匹配")
        donor = donors[group + "-hy"]
        tls = donor["streamSettings"]["tlsSettings"]
        require(group not in result and u.hostname == donor["settings"]["address"]
                and fields["sni"] == tls["serverName"] and fields["pcs"] == fields["pinSHA256"] == pin(tls),
                "入口、证书或分组不符")
        fm = decode(fields["fm"])
        ports = list(map(int, fm["udp"][0]["settings"]["remotePorts"].split(",")))
        require(ports[0] == u.port and hopping(donor, ports)["streamSettings"]["finalmask"]["udp"] == fm["udp"],
                "跳跃模式参数不符")
        result[group] = ports
    require(set(result) == {"lc", "home"}, "必须一起复制两行新链接")
    return result


def setup(folder):
    print("仅在本机输入目录与备注，不要粘贴节点密钥。")
    root = Path(input("v2rayN.exe 所在文件夹 ").strip().strip('"')).resolve()
    core = root / "bin" / "xray" / "xray.exe"
    if not core.is_file():
        core = Path(input("当前 Xray 可执行文件路径 ").strip().strip('"')).resolve()
    require((root / "guiConfigs" / "guiNDB.db").is_file() and core.is_file(), "未找到核心或数据库")
    def choose(description, items):
        require(items, "没有符合条件的项目")
        print(description)
        for i, text in enumerate(items, 1):
            print(i, text)
        number = int(input("输入编号 "))
        require(1 <= number <= len(items), "编号超出范围")
        return items[number - 1]

    url = (root / "guiConfigs" / "guiNDB.db").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(url, uri=True, timeout=2)) as con:
        con.execute("PRAGMA query_only=ON")
        con.execute("PRAGMA trusted_schema=OFF")
        options = [r[0] for r in con.execute("SELECT Remarks FROM RoutingItem WHERE Enabled=1 ORDER BY Sort")]
        rules = choose("已保存的 GUI 规则集", options)
        names = {}
        for role, label in zip(ROLES, ["普通 HY2", "家宽 HY2", "普通 VLESS", "家宽 VLESS"]):
            items = [r[0] for r in con.execute("SELECT Remarks FROM ProfileItem WHERE ConfigType=? ORDER BY Remarks",
                                              (7 if role.endswith("hy") else 5,)) if r[0] not in names.values()]
            names[role] = choose("选择原固定节点 " + label + "（不要选跳跃节点）", items)
    read_gui(root / "guiConfigs" / "guiNDB.db", rules, names)
    atomic(folder / "settings.json", dict(root=str(root), core=str(core), rules=rules, names=names))
    print("设置已保存。另存三个节点的客户端配置到", folder)
    if os.name == "nt":
        os.startfile(str(folder))
    print("home-hy.json   lc-vl.json   home-vl.json")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["setup", "preview", "sync", "rollback", "check", "where"])
    parser.add_argument("--folder", type=Path, default=DEFAULT)
    parser.add_argument("--clipboard", action="store_true", help="同时核对全选导出的 GUI 规则")
    parser.add_argument("--links", action="store_true", help="从剪贴板读取两个已验收的跳跃链接")
    parser.add_argument("--fixed", action="store_true", help="本次只输出固定协议组合")
    args = parser.parse_args()
    require(sum([args.clipboard, args.links, args.fixed]) <= 1, "请分别执行剪贴板操作")
    folder = args.folder.resolve()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if args.action == "setup":
        return setup(folder)
    prefs = file_json(folder / "settings.json")
    root, core = Path(prefs["root"]), Path(prefs["core"])
    bundles = folder / "releases"
    if args.action == "rollback":
        print("已切回备份。请重新导入", rollback(bundles, core))
        return
    live = root / "binConfigs" / "config.json"
    if args.action in ("check", "where"):
        ident = current(bundles)["active"]
        state = checked(bundles, ident, core)
        print("当前发布目录", bundles / ident)
        if args.action == "where" and os.name == "nt":
            os.startfile(str(bundles / ident))
        if args.action == "check":
            actual = digest(file_json(live))
            print("v2rayN 当前配置匹配", one((n for n, h in state["files"].items() if h == actual),
                                         "当前配置与发布版不同。请检查导入副本和重载状态"))
        return
    version = get_version(core)
    require(version == "26.10.10/701af60", "本版只验证了 Xray 26.10.10 / 701af60。保留原节点")
    base_bytes = live.read_bytes()
    base = decode(base_bytes)
    rows, profiles = read_gui(root / "guiConfigs" / "guiNDB.db", prefs["rules"], prefs["names"],
                              decode(clipboard()) if args.clipboard else None)
    donors = {"lc-hy": base["outbounds"][0]}
    for role in ROLES[1:]:
        donors[role] = one((o for o in file_json(folder / (role + ".json"))["outbounds"]
                            if o["tag"] == "proxy"), role + " 需要原生客户端导出")
    hops_file = folder / "ports.json"
    hops = None if args.fixed or not hops_file.exists() else file_json(hops_file)
    if args.links:
        hops = parse_links(clipboard(), donors)
    outputs = generate(base, donors, rows, profiles, hops)
    require(live.read_bytes() == base_bytes, "原生配置在读取期间变化")
    meta = {"tool": VERSION, "core": version, "guiSchema": "7.25.6", "rules": digest(normalize(rows)),
            "count": len(rows), "enabled": sum(r["enabled"] for r in normalize(rows)),
            "base": digest(base), "utc": datetime.now(timezone.utc).isoformat()}
    dest = publish(bundles, outputs, meta, core, args.action == "sync")
    if dest:
        if args.links:
            atomic(hops_file, hops)
        print("发布成功，请在 v2rayN 导入此目录的模式文件", dest)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except Refused as exc:
        sys.exit("停止。 " + str(exc))
    except Exception as exc:
        sys.exit("停止。请检查输入文件、数据库版本、证书与核心路径。错误类别 " + type(exc).__name__)
