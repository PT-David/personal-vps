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
import subprocess
import sys
import tempfile
import uuid

from modes import MODES, Refused, decode, digest, generate, normalize, one, packed, require
from sources import NO_WINDOW, check_app, live_path, snapshot

VERSION = "2.0"
DEFAULT = Path(os.environ.get("LOCALAPPDATA", Path.cwd())) / "VPS-P3D"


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
                            cwd=core.parent, capture_output=True, timeout=45, creationflags=NO_WINDOW,
                            env={**os.environ, "XRAY_LOCATION_ASSET": str(core.parent.parent),
                                 "XRAY_LOCATION_CERT": str(core.parent.parent)})
    require(result.returncode == 0 and b"Configuration OK" in result.stdout + result.stderr,
            "Xray 未通过校验。请核对版本、地理数据及导出的配置")


def get_version(core):
    out = subprocess.run([str(core), "version"], cwd=core.parent, capture_output=True,
                         timeout=10, check=True, creationflags=NO_WINDOW).stdout.decode()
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
    require(set(manifest["files"]) == set(MODES) and manifest["tool"] == VERSION, "版本或文件集不完整")
    for name, signature in manifest["files"].items():
        f = target / (name + ".json")
        require(digest(file_json(f)) == signature, "备份内容已变")
        verify(core, f)
    return manifest


def publish(folder, outputs, info, core, apply, unchanged):
    require(set(outputs) == set(MODES), "三组合不完整")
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
            before = checked(folder, old["active"], core) if old["active"] else {}
            changes = [m for m in MODES if before.get("files", {}).get(m) != info["files"][m]]
            require(unchanged(), "检查期间主本、原生节点或配置改变，保留上版。请等待后重试")
            publish_now = apply and (changes or before.get("rules") != info["rules"])
            if publish_now:
                temp.rename(folder / ident)
                atomic(folder / "current.json", {"active": ident, "previous": old["active"]})
            return dict(action="sync" if apply else "preview", status="ok", syntax="pass",
                        published=bool(publish_now), changed=changes, rules=info["rules"][:12],
                        previous_rules=before.get("rules", "")[:12], count=info["count"],
                        enabled=info["enabled"], network="not_tested")
        finally:
            if temp.exists():
                shutil.rmtree(temp)


def rollback(folder, core):
    with transaction(folder):
        state = current(folder)
        require(state["previous"], "还没有上一个发布版本，原固定节点仍可用")
        previous = checked(folder, state["previous"], core)
        atomic(folder / "current.json", {"active": state["previous"], "previous": state["active"]})
        return dict(action="rollback", status="ok", rules=previous["rules"][:12], network="not_tested")


def settings(folder):
    require((folder / "settings.json").is_file(), "请先完成首次设置")
    return file_json(folder / "settings.json")


def environment(prefs):
    root = Path(prefs["root"])
    check_app(root)
    core = root / "bin" / "xray" / "xray.exe"
    version = get_version(core)
    require(version == "26.10.10/701af60", "只支持 Xray 26.10.10 / 701af60，请保留原节点")
    return core, version


def release(folder):
    prefs = settings(folder)
    core, _ = environment(prefs)
    bundles = folder / "releases"
    ident = current(bundles)["active"]
    require(ident, "还没有生成三组合，请先同步 GUI 规则")
    return bundles / ident, checked(bundles, ident, core)


def compare(folder):
    _, state = release(folder)
    actual = digest(file_json(live_path(Path(settings(folder)["root"]))))
    name = one((n for n, h in state["files"].items() if h == actual),
               "运行文件与本次发布不同。请在 v2rayN 重新导入、选中组合并等待加载")
    return dict(action="check", mode=name, rules=state["rules"][:12], status="match", network="not_tested")


def run(action, folder=DEFAULT, clipboard=None):
    if action == "check":
        return compare(folder)
    prefs = settings(folder)
    core, version = environment(prefs)
    if action == "rollback":
        return rollback(folder / "releases", core)
    require(action in ("preview", "sync"), "未知操作")
    source = snapshot(prefs, clipboard)
    base, rows, profiles, defaults = source
    outputs = generate(base, rows, profiles, prefs["code"], defaults)
    raw = normalize(rows)
    meta = {"tool": VERSION, "core": version, "guiSchema": "7.25.6", "rules": digest(raw),
            "count": len(raw), "enabled": sum(r["enabled"] for r in raw),
            "base": digest(base), "utc": datetime.now(timezone.utc).isoformat()}

    def unchanged():
        return settings(folder) == prefs and snapshot(prefs) == source

    return publish(folder / "releases", outputs, meta, core, action == "sync", unchanged)


def reason(exc):
    if isinstance(exc, Refused):
        return str(exc)
    if isinstance(exc, sqlite3.Error):
        return "无法只读打开数据库，请核对版本并等待 v2rayN 完成保存"
    if isinstance(exc, FileNotFoundError):
        return "缺少程序或配置文件。请确认 v2rayN 已运行，目录正确，备份完整"
    if isinstance(exc, PermissionError):
        return "当前用户无法读写所选位置，请检查目录权限，无需提权"
    if isinstance(exc, subprocess.SubprocessError):
        return "本地程序未正常完成，请检查核心版本和 Windows 进程状态"
    if isinstance(exc, OSError):
        return "文件或本机连接不可用，请检查目录、剩余空间和端口"
    return "输入格式不兼容，请检查版本、原生出站和已保存规则"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["preview", "sync", "rollback", "check"])
    parser.add_argument("--folder", type=Path, default=DEFAULT)
    parser.add_argument("--clipboard", action="store_true", help="同时核对 GUI 全选导出的规则")
    args = parser.parse_args()
    try:
        data = None
        if args.clipboard:
            require(args.action in ("sync", "preview"), "仅同步和预览可核对剪贴板")
            import tkinter as tk
            root = tk.Tk()
            root.withdraw()
            try:
                data = decode(root.clipboard_get())
            finally:
                root.destroy()
        print(json.dumps(run(args.action, args.folder, data)))
        return 0
    except Exception as exc:
        print(json.dumps(dict(action=args.action, status="error", reason=reason(exc))))
        return 1


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
