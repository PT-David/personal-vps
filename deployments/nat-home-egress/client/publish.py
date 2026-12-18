"""Versioned local publication and opt-in, one-file managed updates."""

import json
import os
import shutil
import stat
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

import compose
import policy
import sources
from common import (
    DEFAULT,
    atomic,
    digest,
    file_json,
    one,
    require,
    run_local,
    transaction,
    write_new,
)


def uid():
    return uuid.uuid4().hex


def identifier(value):
    require(isinstance(value, str) and uuid.UUID(value).hex == value, "无效的本地版本标识")
    return value


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def state(folder):
    f = folder / "current.json"
    return file_json(f) if f.exists() else dict(active=None, previous=None)


def revision(folder, version):
    require(version, "没有可用版本，请先保存并生成")
    root = folder / "versions" / identifier(version)
    info = file_json(root / "manifest.json")
    project = file_json(root / "project.json")
    require(digest(project) == info["project"] and set(info["files"]) == set(project["modes"]), "备份不完整")
    for mid, h in info["files"].items():
        require(
            digest(file_json(root / "import" / (identifier(mid) + ".json"))) == h, "配置已改变，停止覆盖"
        )
    return root, project, info


def current(folder=DEFAULT):
    return revision(folder, state(folder)["active"])


def assets(loc):
    data = Path(loc["data"]) / "bin"
    return dict(os.environ, XRAY_LOCATION_ASSET=str(data), XRAY_LOCATION_CERT=str(data))


def syntax(loc, path):
    core = Path(loc["core"])
    output = run_local(
        "Xray 语法检查（含地理库）",
        [str(core), "run", "-test", "-c", str(path.resolve())],
        45,
        env=assets(loc),
        cwd=core.parent,
    )
    require(b"Configuration OK" in output, "Xray 未确认配置有效，请检查语法及地理库")


def save(p, folder=DEFAULT, preview=False):
    with transaction(folder):
        old = state(folder)
        prior, previous = policy.project(), {}
        if old["active"]:
            _, prior, previous = current(folder)
        sources.check_version(p["location"])
        outputs = compose.generate(p)
        files = {k: digest(v) for k, v in outputs.items()}
        diff = dict(
            changed=[k for k in outputs if previous.get("files", {}).get(k) != files[k]],
            removed=list(set(previous.get("files", {})) - set(files)),
            rules=policy.rule_changes(prior, p),
            published=False,
        )
        parent = folder / "versions"
        parent.mkdir(exist_ok=True, mode=0o700)
        temp = Path(tempfile.mkdtemp(dir=parent))
        try:
            (temp / "import").mkdir()
            for mid, config in outputs.items():
                f = temp / "import" / (identifier(mid) + ".json")
                atomic(f, config)
                syntax(p["location"], f)
                require(digest(file_json(f)) == files[mid], "配置检查期间文件变化")
            require(outputs == compose.generate(p), "读取期间全局配置或节点改变，请核对后重试")
            if preview or (not diff["changed"] and previous.get("project") == digest(p)):
                return diff
            write_new(
                temp / "project.json",
                (json.dumps(p, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(),
            )
            atomic(
                temp / "manifest.json",
                dict(project=digest(p), files=files, utc=now(), rules=digest(policy.export_rules(p))[:12]),
            )
            version = uid()
            temp.rename(parent / version)
            atomic(folder / "current.json", dict(active=version, previous=old["active"]))
            return dict(diff, published=True)
        finally:
            if temp.exists():
                shutil.rmtree(temp)


def rollback(folder=DEFAULT):
    with transaction(folder):
        s = state(folder)
        root, project, manifest = revision(folder, s["previous"])
        sources.check_version(project["location"])
        require(
            {mid: digest(obj) for mid, obj in compose.generate(project).items()} == manifest["files"],
            "旧版与现有节点或防护基线不符，拒绝回退。请使用保留的原节点并核对来源",
        )
        for mid in manifest["files"]:
            syntax(project["location"], root / "import" / (mid + ".json"))
        atomic(folder / "current.json", dict(active=s["previous"], previous=s["active"]))
        return project


def managed(folder):
    f = folder / "managed.json"
    return file_json(f) if f.is_file() else {}


def target(root, item):
    """Only v2rayN's GUID copy, never a supplied path, a link or a shared file."""
    name = item["Address"]
    require(
        item["CoreType"] == 2
        and not item.get("PreSocksPort")
        and isinstance(name, str)
        and name.lower().endswith(".json")
        and str(uuid.UUID(name[:-5])) == name[:-5].lower(),
        "只支持无前置端口的 Xray 自定义 GUID 副本",
    )
    file = root / "guiConfigs" / name
    attrs = file.lstat()
    require(
        file.is_file()
        and not file.is_symlink()
        and file.resolve() == file
        and attrs.st_nlink == 1
        and not (getattr(attrs, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
        "副本路径不独立，请核实自定义节点",
    )
    return file


def copies(folder, mid):
    _, p, info = current(folder)
    root = Path(p["location"]["data"])
    result = []
    items = sources.custom_files(root)
    for item in items:
        try:
            path = target(root, item)
            if sum(str(t["Address"]).casefold() == path.name.casefold() for t in items) != 1:
                continue
            if digest(file_json(path)) == info["files"][mid]:
                result.append(item)
        except (ValueError, OSError, TypeError, KeyError):
            continue
    return result


def enroll(folder, mid, index_id, confirm=False):
    require(confirm, "需要明确授权托管所选自定义副本")
    with transaction(folder):
        _, p, info = current(folder)
        entry = one(
            (i for i in copies(folder, mid) if i["IndexId"] == index_id), "请先导入当前组合，核对唯一副本"
        )
        known = managed(folder)
        require(all(k == mid or v["id"] != index_id for k, v in known.items()), "该副本属于另一组合")
        if mid in known and known[mid]["id"] == index_id and known[mid]["file"] == entry["Address"]:
            bound_file(folder, mid)
            return
        known[mid] = dict(
            version=state(folder)["active"],
            id=index_id,
            file=entry["Address"],
            hash=info["files"][mid],
            data=p["location"]["data"],
            backup=None,
        )
        atomic(folder / "managed.json", known)


def bound_file(folder, mid):
    entry = managed(folder).get(mid)
    require(entry, "此组合尚未授权托管")
    root = Path(entry["data"])
    _, p, _ = current(folder)
    require(str(root) == p["location"]["data"], "安装位置已改变，不能覆盖旧副本")
    items = sources.custom_files(root)
    match = one(
        (i for i in items if str(i["Address"]).casefold() == entry["file"].casefold()),
        "自定义副本缺失或被其他节点共用",
    )
    require(match["IndexId"] == entry["id"] and match["Address"] == entry["file"], "自定义节点标识变更")
    path = target(root, match)
    require(digest(file_json(path)) == entry["hash"], "用户修改了托管副本，拒绝覆盖。请先手动核对")
    return path


def apply(folder, mid, confirm=False, restore=False):
    """The only function that can write OUTSIDE this tool's folder. One opt-in custom copy."""
    require(confirm, "需要用户逐次确认，仅替换指定托管副本")
    with transaction(folder):
        path = bound_file(folder, mid)
        root, p, info = current(folder)
        records = managed(folder)
        rec = records[mid]
        src = root / "import" / (identifier(mid) + ".json")
        if restore:
            require(rec.get("backup"), "此副本暂无备份")
            src = folder / "backups" / (identifier(rec["backup"]) + ".json")
            require(digest(file_json(src)) == rec["old_hash"], "备份已变，拒绝恢复")
            _, prior, original_manifest = revision(folder, rec["old_version"])
            require(
                prior["location"] == p["location"] and original_manifest["files"][mid] == rec["old_hash"],
                "备份安装位置或文件来源变化，停止恢复",
            )
        sources.check_version(p["location"])
        syntax(p["location"], src)
        data = file_json(src)
        if not restore:
            require(
                digest(data) == info["files"][mid] and data == compose.generate(p)[mid],
                "来源或保护基线变化，请重新生成",
            )
        else:
            require(
                digest(data) == rec["old_hash"] and data == compose.generate(prior)[mid],
                "原节点或全局保护基线变化，拒绝原位恢复",
            )
        if rec["hash"] == digest(data):
            return False
        backup = uid()
        (folder / "backups").mkdir(exist_ok=True, mode=0o700)
        original = path.read_bytes()
        write_new(folder / "backups" / (backup + ".json"), original)
        require(path == bound_file(folder, mid) and path.read_bytes() == original, "副本发生变化，请核实")
        atomic(path, data)
        try:
            require(digest(file_json(path)) == digest(data), "更新后文件不符")
            records[mid] = dict(
                rec,
                hash=digest(data),
                old_hash=rec["hash"],
                backup=backup,
                old_version=rec["version"],
                version=rec["old_version"] if restore else state(folder)["active"],
            )
            atomic(folder / "managed.json", records)
        except Exception:
            from common import decode

            atomic(path, decode(original))
            raise
        return True
