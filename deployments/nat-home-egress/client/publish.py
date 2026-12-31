"""Versioned local publication and opt-in, one-file managed updates."""

import json
import os
import shutil
import stat
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

import artifacts
import books
import variants
import compose
import migration
import policy
import sources
from common import (
    DEFAULT,
    Refused,
    atomic,
    atomic_bytes,
    decode,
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
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def state(folder):
    f = folder / "current.json"
    return file_json(f) if f.exists() else dict(active=None, previous=None)


def revision(folder, version):
    require(version, "没有可用版本，请先保存并生成")
    root = folder / "versions" / identifier(version)
    info = file_json(root / "manifest.json")
    project = file_json(root / "project.json")
    require(digest(project) == info["project"] and set(info["files"]) == set(project["modes"]), "备份不完整")
    require(info["rules"] == books.fingerprint(project), "版本的规则集记录与项目不一致")
    for mid, h in info["files"].items():
        cfg = file_json(root / "import" / (identifier(mid) + ".json"))
        require(digest(cfg) == h, "配置已改变，停止覆盖")
        artifacts.validate(project, info, mid, cfg)
    holds = info.get("deferred", {})
    require(isinstance(holds, dict) and holds.keys() <= info["files"].keys(), artifacts.BAD)
    for mid, row in holds.items():
        require(isinstance(row, dict) and set(row) == {"reason", "origin"} and row["reason"] in variants.REASONS
                and "tun_of" in project["modes"][mid] and "artifacts" in info, artifacts.BAD)
        # The first frozen copy is retained even if unbound and many publishes follow.
        origin = folder / "versions" / identifier(row["origin"])
        source = decode(migration._read(origin, Path("manifest.json")))
        require(origin != root and mid not in source.get("deferred", {})
                and source["files"][mid] == info["files"][mid]
                and source["artifacts"][mid] == info["artifacts"][mid], artifacts.BAD)
    return root, project, info


def anchor_bytes(directory, manifest):
    raw = {mid: migration._read(directory, Path("import") / (identifier(mid) + ".json"))
           for mid in manifest["files"]}
    require({k: digest(decode(v)) for k,v in raw.items()} == manifest["files"],
            "生成入口来源已经变化，保留原文件")
    return raw


def anchors(directory, manifest):
    return {k:decode(v) for k,v in anchor_bytes(directory, manifest).items()}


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


def available(folder):
    require(not (folder / "pending.json").exists(), "上次批量更新未完整结束。请先到设置恢复中断的更新")


def save(p, folder=DEFAULT, preview=False):
    """Compatible local-only API. Updating a bound file requires a separate explicit choice."""
    with transaction(folder):
        available(folder)
        diff = _stage(p, folder, preview)
        if diff["published"]:
            atomic(folder / "current.json", dict(active=diff["version"], previous=diff["base"]))
        return diff


def _draft_token(folder):
    path = folder / "draft.json"
    return digest(file_json(path)) if path.exists() else None


def _impact(prior, p, folder):
    if p["schema"] == 3:
        require(prior["schema"] == 3, "请在工作台中发布多规则集项目，旧单套写入接口不能覆盖新版项目")
        return policy.rule_changes(prior, p), {}, {}
    before = books.upgrade(prior, folder)
    sets = {}
    for sid in sorted(p["rule_sets"].keys() | before["rule_sets"].keys()):
        old = before["rule_sets"].get(sid)
        new = p["rule_sets"].get(sid)
        if old != new:
            sets[sid] = policy.rule_changes(old or policy.project(), new or policy.project())
    refs = {}
    for nid in p["nodes"].keys() | prior["nodes"].keys():
        if p["nodes"].get(nid) != prior["nodes"].get(nid):
            refs[nid] = [k for k, m in p["modes"].items() if nid in m["selected"].values()]
    summary = dict(
        before=sum(len(s["rules"]) for s in before["rule_sets"].values()),
        after=sum(len(s["rules"]) for s in p["rule_sets"].values()),
        removed_protection=sorted({k for d in sets.values() for k in d["removed_protection"]}),
    )
    return summary, sets, refs


def _only_deletions(prior, candidate):
    """No external changes: exact projection of a verified project minus unused sets."""
    if prior["schema"] != 4 or candidate["schema"] != 4:
        return False
    removed = prior["rule_sets"].keys() - candidate["rule_sets"].keys()
    if not removed or any(books.refs(prior, sid) for sid in removed):
        return False
    retained = {k: v for k, v in prior["rule_sets"].items() if k not in removed}
    if not retained or digest(dict(prior, rule_sets=retained)) != digest(candidate):
        return False
    books.check(prior)
    books.check(candidate)
    return True


def _stage(p, folder, preview, expected=None, *, prepared=None, rebuild=None):
    old = state(folder)
    prior, previous = policy.project(), {}
    if old["active"]:
        root, prior, previous = current(folder)
    local = _only_deletions(prior, p)
    originals = anchor_bytes(root, previous) if previous else {}
    prior_cfg = {mid: decode(raw) for mid,raw in originals.items()}
    addition, source = variants.creation(prior, p, folder)
    previous_holds = previous.get("deferred", {})
    if rebuild is not None:
        require(preview or expected is not None, "请先预览重新核对范围")
        require(not addition and prior == p and rebuild in prior_cfg, "重新核对时不能同时更改项目")
        source = p["modes"][rebuild].get("tun_of")
        require(source, "只能重新核对已经生成的关联 TUN 版")
    proof = variants.check_source(folder, source) if source else None

    def generate(saved):
        pending = {k: v["reason"] for k, v in previous_holds.items() if k in p["modes"] and k != rebuild}
        outputs = compose.generate(p, anchors=saved, deferred=pending, rebuild=rebuild)
        holds = {k: previous_holds.get(k, dict(reason=reason, origin=old["active"]))
                 for k, reason in pending.items()}
        require(all(outputs[k] == saved[k] for k in holds), "待核对的原生文件不能改变")
        return outputs, holds

    if local:
        outputs, holds = prior_cfg, previous_holds
    else:
        sources.check_version(p["location"])
        outputs, holds = generate(prior_cfg)
    files = {k: digest(v) for k, v in outputs.items()}
    rule_delta, sets, refs = _impact(prior, p, folder)
    diff = dict(
        local_deletion=local,
        addition=addition,
        rebuild=rebuild,
        deferred=holds,
        proof=proof,
        entries=artifacts.changes(prior_cfg, outputs),
        stamps=stamps(folder, root, prior, previous, managed(folder), prior_cfg) if previous else {},
        draft=_draft_token(folder),
        rule_sets=sets,
        node_refs=refs,
        changed=[k for k in outputs if previous.get("files", {}).get(k) != files[k]],
        removed=list(set(previous.get("files", {})) - set(files)),
        rules=rule_delta,
        published=False,
        files=files,
        project=digest(p),
        base=old["active"],
        bindings=digest(managed(folder)),
    )
    if addition:
        require(preview or expected is not None, "首次增加 TUN 版请先核对单独的预览")
        require(diff["changed"] == [addition] and not diff["removed"] and addition not in managed(folder),
                "有其他本地文件会改变。请先核对普通版，未增加 TUN 版")
    if rebuild is not None:
        require(set(diff["changed"]) <= {rebuild} and not diff["removed"]
                and holds == {k:v for k,v in previous_holds.items() if k != rebuild},
                "另有文件需要变更，请先核对普通版并保存，再单独重建")
    if expected is not None:
        require(
            all(
                diff[k] == expected[k]
                for k in ("base", "files", "project", "bindings", "draft", "local_deletion", "proof", "entries", "addition", "stamps", "deferred", "rebuild")
            ),
            "预览后数据发生变化，未覆盖任何智能节点，请重新预览",
        )
    same = previous.get("project") == digest(p)
    if p["schema"] == 4 and previous and prior["schema"] == 3:
        same = books.upgrade(prior, folder) == p
    diff["creates_version"] = bool(diff["changed"] or diff["removed"] or not same or holds != previous_holds)
    if not diff["creates_version"]:
        # Validate the existing, authenticated paths. No temporary publication on a no-op.
        for mid in files:
            syntax(p["location"], root / "import" / (identifier(mid) + ".json"))
        require(state(folder) == old and current(folder)[2] == previous
                and originals == anchor_bytes(root, previous), "生成版已改变，请重新核对")
        require((outputs, holds) == generate(prior_cfg), "读取期间全局配置或节点改变，请核对后重试")
        return diff
    parent = folder / "versions"
    parent.mkdir(exist_ok=True, mode=0o700)
    temp = Path(tempfile.mkdtemp(dir=parent))
    try:
        (temp / "import").mkdir()
        for mid, config in outputs.items():
            f = temp / "import" / (identifier(mid) + ".json")
            if mid not in diff["changed"]:
                prior_file = root / "import" / f.name
                stamp = prior_file.stat()
                write_new(f, originals[mid])
                os.utime(f, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            else:
                atomic(f, config)
            if not local:
                syntax(p["location"], f)
            require(digest(file_json(f)) == files[mid], "配置检查期间文件变化")
        if local:
            require(current(folder)[2] == previous, "上次保存内容有变化，停止删除")
        else:
            fresh = {}
            if previous:
                require(current(folder)[2] == previous, "生成版已改变，请重新核对")
                fresh = anchors(root, previous)
            require((outputs, holds) == generate(fresh), "读取期间全局配置或节点改变，请核对后重试")
            if source:
                require(proof == variants.check_source(folder, source),
                        "预览期间普通版或实际来源发生变化，未增加 TUN 版")
        if preview:
            return diff
        if p["schema"] == 4:
            migration.preserve(folder)
        write_new(
            temp / "project.json",
            (json.dumps(p, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(),
        )
        version = uid()
        info = dict(project=digest(p), files=files, utc=now(), rules=books.fingerprint(p))
        if addition or "artifacts" in previous:
            carry = artifacts.inherit(prior, previous, old["active"], prior_cfg, outputs)
            info["artifacts"] = {
                k: carry[k] or artifacts.record(p, info, version, k, cfg)
                for k, cfg in outputs.items()
            }
        if holds:
            info["deferred"] = holds
        atomic(temp / "manifest.json", info)
        if (addition or rebuild or holds) and prepared is not None:
            names = [Path("project.json"), Path("manifest.json")]
            names.extend(Path("import") / (identifier(k) + ".json") for k in files)
            prepared.update({name: migration._read(temp, name) for name in names})
        temp.rename(parent / version)
        return dict(diff, published=True, version=version)
    finally:
        if temp.exists():
            shutil.rmtree(temp)


def _rollback_snapshot(root, manifest, holds):
    """Retain pending review when the target predates that review. Never mutate an old snapshot."""
    if holds == manifest.get("deferred", {}):
        return root.name
    version = uid()
    with tempfile.TemporaryDirectory(dir=root.parent) as scratch:
        temp = Path(scratch) / "rollback"
        (temp / "import").mkdir(parents=True)
        for mid, data in anchor_bytes(root, manifest).items():
            relative = Path("import") / (identifier(mid) + ".json")
            stamp = (root / relative).stat()
            write_new(temp / relative, data)
            os.utime(temp / relative, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        data = migration._read(root, Path("project.json"))
        require(digest(decode(data)) == manifest["project"], "历史文件已改变，请重新核对")
        write_new(temp / "project.json", data)
        atomic(temp / "manifest.json", dict(manifest, utc=now(), deferred=holds))
        temp.rename(root.parent / version)
    return version


def rollback(folder=DEFAULT, *, workspace=None, expected=None):
    with transaction(folder):
        available(folder)
        drafts = None
        if workspace is not None:
            workspace._check()
            require(not workspace.dirty and not workspace.warning, "请先核对并处理草稿，再回退本地版本")
            if workspace.token:
                migration.preserve(folder)
                drafts = (file_json(folder / "draft.json"), None)
        s = state(folder)
        root, project, manifest = revision(folder, s["previous"])
        require(
            expected is None or expected == digest([s, manifest, managed(folder)]),
            "历史已改变，请重新查看回退清单。",
        )
        _, active, info = current(folder)
        local = info["files"] == manifest["files"] and (
            _only_deletions(project, active) or _only_deletions(active, project)
        )
        holds = dict(manifest.get("deferred", {}))
        for mid, held in info.get("deferred", {}).items():
            if mid in manifest["files"]:
                require(info["files"][mid] == manifest["files"][mid]
                        and info["artifacts"][mid] == manifest["artifacts"][mid],
                        "回退将替换尚待核对的原生文件，请先核对对应的 TUN 版")
                holds[mid] = held
        if not local:
            sources.check_version(project["location"])
            deferred = {k:v["reason"] for k,v in holds.items()}
            require(
                (not project["modes"] and project["schema"] == 4)
                or {mid: digest(obj) for mid, obj in compose.generate(
                    project, anchors=anchors(root, manifest), deferred=deferred
                ).items()} == manifest["files"] and deferred.keys() == holds.keys(),
                "旧版与现有节点或防护基线不符，拒绝回退。请使用保留的原节点并核对来源",
            )
            for mid in manifest["files"]:
                syntax(project["location"], root / "import" / (mid + ".json"))
        # A clean undo point is cleared with the version change. A new edit after the
        # transaction must survive the GUI refresh. Preserve bindings from both revisions.
        target = _rollback_snapshot(root, manifest, holds)
        revision(folder, target)
        _commit(folder, dict(active=target, previous=s["active"]), {}, drafts)
        return project


def managed(folder):
    f = folder / "managed.json"
    return file_json(f) if f.is_file() else {}


def no_front(port):
    """The 7.25.6 SQLite column is nullable integer. Other types are not a proven zero."""
    return port is None or (type(port) is int and port == 0)


def target(root, item):
    """Only v2rayN's GUID copy, never a supplied path, a link or a shared file."""
    name = item["Address"]
    require(
        item.get("ConfigType", 2) == 2
        and item["CoreType"] == 2
        and "PreSocksPort" in item and no_front(item["PreSocksPort"])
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


def unique_path(root, items, item):
    path = target(root, item)
    require(
        sum(Path(str(i["Address"])).name.casefold() == path.name.casefold() for i in items) == 1,
        "同一个文件被其他自定义节点共用，不能绑定或修改",
    )
    require(
        sum(i["IndexId"] == item["IndexId"] for i in items) == 1, "自定义节点编号重复，请先在 v2rayN 核对"
    )
    return path


def _prior_matches(folder, free_hashes):
    """Previous content is a hint only. Never infer a record ID or grant from it."""
    if not free_hashes:
        return set()
    try:
        previous = state(folder)["previous"]
        if not previous:
            return set()
        prefix = Path("versions") / identifier(previous)
        manifest = decode(migration._read(folder, prefix / "manifest.json"))
        result = set()
        for mid, expected in manifest["files"].items():
            if expected in free_hashes:
                relative = prefix / "import" / (identifier(mid) + ".json")
                if digest(decode(migration._read(folder, relative))) == expected:
                    result.add(mid)
        return result
    except (AttributeError, OSError, ValueError, KeyError, TypeError, RecursionError):
        return set()


def stamps(folder, directory, project, manifest, records, configs=None):
    """Display evidence only. A file hash or a label never authorizes an external write."""
    if configs is None:
        configs = anchors(directory, manifest)
    cache = {directory.name: (directory, project, manifest)}
    result = {}
    for mid, cfg in configs.items():
        local = artifacts.record(project, manifest, directory.name, mid, cfg)
        row = result[mid] = dict(local_stamp=local, copy_stamp=None)
        if mid not in records:
            continue
        try:
            version = records[mid]["version"]
            if version == local["version"] and records[mid]["hash"] == manifest["files"][mid]:
                row["copy_stamp"] = local
                continue
            if version not in cache:
                cache[version] = revision(folder, version)
            root, prior, info = cache[version]
            if info["files"][mid] != records[mid]["hash"]:
                continue
            payload = decode(migration._read(root, Path("import") / (identifier(mid) + ".json")))
            if digest(payload) == records[mid]["hash"]:
                row["copy_stamp"] = artifacts.record(prior, info, version, mid, payload)
        except (ValueError, AttributeError, TypeError, KeyError, OSError):
            continue  # No unverified record is displayed as a known version.
    return result


def scan(folder):
    """A missing match is not a grant. Avoid inspecting non-GUID or linked files."""
    directory, p, info = current(folder)
    root = Path(p["location"]["data"])
    records = managed(folder)
    displayed = stamps(folder, directory, p, info, records)
    items = sources.custom_files(root)
    matches = {k: [] for k in info["files"]}
    occupied = {r["id"] for r in records.values()}
    free_hashes = set()
    for item in items:
        try:
            path = unique_path(root, items, item)
            if path.stat().st_size > 16 * 1024 * 1024:
                continue
            h = digest(file_json(path))
            if item["IndexId"] not in occupied:
                free_hashes.add(h)
            for mid, value in info["files"].items():
                if value == h:
                    matches[mid].append(item)
        except (ValueError, OSError, KeyError, TypeError, RecursionError):
            continue
    result = {}
    old = _prior_matches(folder, free_hashes)
    unmatched = free_hashes.difference(info["files"].values())
    for mid, h in info["files"].items():
        free = [item for item in matches[mid] if item["IndexId"] not in occupied]
        rec = records.get(mid)
        old_match = not rec and not free and mid in old
        state_name = "new"
        if rec:
            try:
                path = resolve_file(rec, root, items)
                if digest(file_json(path)) != rec["hash"]:
                    raise Refused("文件已变")
                state_name = "bound" if h == rec["hash"] else "outdated"
            except (ValueError, OSError, KeyError, TypeError):
                state_name = "drift"
        elif free:
            state_name = "found"
        elif unmatched or old_match:
            # There may be unrelated Custom files. Do not assign them by alias,
            # date or prior hash. Only exact current matches may be enrolled.
            state_name = "unverified"
        ambiguous = len(free) > 1 or list(info["files"].values()).count(h) > 1
        if state_name == "drift":
            displayed[mid]["copy_stamp"] = None
        if mid in info.get("deferred", {}):
            displayed[mid]["deferred"] = info["deferred"][mid]
            if state_name != "drift":
                state_name = "deferred"
        result[mid] = dict(
            status=state_name, matches=matches[mid], available=free, ambiguous=ambiguous, old_match=old_match,
            **displayed[mid],
        )
    return result


def copies(folder, mid):
    return scan(folder)[mid]["matches"]


def enroll(folder, mid, index_id, confirm=False):
    enroll_many(folder, {mid: index_id}, confirm)


def enroll_many(folder, choices, confirm=False):
    require(confirm and choices, "请先确认要绑定的智能节点")
    with transaction(folder):
        available(folder)
        _, p, info = current(folder)
        scanned = scan(folder)
        known = managed(folder)
        for mid, index_id in choices.items():
            require(mid not in info.get("deferred", {}), variants.REVIEW)
            require(index_id and mid in p["modes"], "组合或导入编号缺失")
            item = one(
                (i for i in scanned[mid]["matches"] if i["IndexId"] == index_id),
                "未找到内容完全一致的自定义节点。请在 v2rayN 导入相应文件并保存",
            )
            if mid in known:
                require(known[mid]["id"] == index_id, "该组合已绑定。请先在设置中解除旧绑定")
                bound_file(folder, mid)
                continue
            require(not any(v["id"] == index_id for v in known.values()), "同一自定义节点不能绑定到多个组合")
            known[mid] = dict(
                version=state(folder)["active"],
                id=index_id,
                file=item["Address"],
                hash=info["files"][mid],
                data=p["location"]["data"],
                backup=None,
            )
        for mid in choices:
            require(bound_file(folder, mid, known).is_file(), "绑定前文件已改变")
        atomic(folder / "managed.json", known)


def unbind(folder, mids, confirm=False, *, expected=None):
    require(confirm and mids, "请选择需要解除绑定的组合并确认")
    with transaction(folder):
        available(folder)
        known = managed(folder)
        mids = tuple(mids)
        require(mids and set(mids) <= set(known), "绑定关系已改变，请重新检查")
        if expected is not None:
            require(len(mids) == 1 and known[mids[0]] == expected, "绑定关系已改变，请重新检查")
        _detach_locked(folder, known, mids)


def _detach_locked(folder, known, mids):
    import history

    history.record_backups(folder, known)
    for mid in set(mids):
        del known[mid]
    atomic(folder / "managed.json", known)


def resolve_file(entry, root, items):
    require(str(root) == entry["data"], "安装位置已改变，不能覆盖其他目录的节点")
    item = one(
        (i for i in items if i["IndexId"] == entry["id"]), "绑定的节点缺失或有重名编号，请核对或解除绑定"
    )
    require(item["Address"] == entry["file"], "绑定的文件名已变，请核对或解除绑定")
    return unique_path(root, items, item)


def bound_file(folder, mid, records=None):
    entry = (records if records is not None else managed(folder)).get(mid)
    require(entry, "此组合尚未绑定。请先导入并确认绑定")
    _, p, _ = current(folder)
    root = Path(p["location"]["data"])
    path = resolve_file(entry, root, sources.custom_files(root))
    require(
        digest(file_json(path)) == entry["hash"], "绑定文件被外部修改，已拒绝覆盖。请在设置中核对或解除绑定"
    )
    return path


def plan(p, folder=DEFAULT, *, rebuild=None):
    """Read-only impact preview. Caller selects an explicit subset of eligible updates."""
    with transaction(folder):
        available(folder)
        diff = _stage(p, folder, True, rebuild=rebuild)
        records = managed(folder)
        eligible = []
        require(not set(diff["removed"]).intersection(records), "要移除的组合仍有绑定。请先在设置中解除绑定")
        for mid, h in diff["files"].items():
            if mid in records and not diff["local_deletion"]:
                bound_file(folder, mid, records)
                require(records[mid]["data"] == p["location"]["data"], "新旧安装位置不同，请先核实原绑定")
                if mid not in diff["deferred"] and records[mid]["hash"] != h:
                    eligible.append(mid)
        if diff["addition"] or diff["rebuild"]:
            eligible = []  # No prior external updates can ride along with the first local copy.
        prior = current(folder)[2]["files"] if diff["base"] else {}
        backlog = [mid for mid in eligible if mid not in diff["changed"]]
        outstanding = [mid for mid in prior.keys() & records.keys() if prior[mid] != records[mid]["hash"]]
        return dict(diff, eligible=eligible, backlog=backlog, outstanding=sorted(outstanding))


def _rollback_files(folder, pending):
    """Recheck every pointer and file. Never overwrite changes made after the transaction."""
    previous = pending["before"]
    if pending["mids"]:
        _, p, _ = revision(folder, previous["active"])
        root = Path(p["location"]["data"])
        items = sources.custom_files(root)
    if "drafts" in pending:
        original, revised = pending["drafts"]
        actual = _draft_token(folder)
        require(
            actual in [digest(doc) if doc else None for doc in (original, revised)],
            "草稿在中断后发生改变，停止恢复",
        )
    require(
        state(folder) in (previous, pending["after"])
        and managed(folder) in (pending["records"], pending["updated"]),
        "绑定或本地版本已在外部改变，停止恢复",
    )
    for mid in pending["mids"]:
        src = pending["records"][mid]
        dst = pending["updated"][mid]
        path = resolve_file(src, root, items)
        raw = (folder / "backups" / (identifier(dst["backup"]) + ".json")).read_bytes()
        require(digest(decode(raw)) == src["hash"], "备份已变，停止恢复")
        current_hash = digest(file_json(path))
        require(current_hash in (src["hash"], dst["hash"]), "有节点在更新中被外部修改，已停止恢复")
        if current_hash == dst["hash"]:
            atomic_bytes(path, raw)
            require(path.read_bytes() == raw, "恢复校验失败，请保留备份并核对")
    if pending["mids"]:
        atomic(folder / "managed.json", pending["records"])
    if "drafts" in pending:
        _write_draft(folder, original)
    if previous["active"]:
        atomic(folder / "current.json", previous)
    else:
        (folder / "current.json").unlink(missing_ok=True)
    (folder / "pending.json").unlink()


def recover(folder, confirm=False, *, expected=None):
    require(confirm, "请明确确认恢复到更新前的状态")
    with transaction(folder):
        pending = file_json(folder / "pending.json")
        require(expected is None or digest(pending) == expected, "待恢复批次已改变。请重新核对清单。")
        if pending["before"]["active"]:
            revision(folder, pending["before"]["active"])
        _rollback_files(folder, pending)


def _write_draft(folder, doc):
    if doc is None:
        (folder / "draft.json").unlink(missing_ok=True)
    else:
        atomic(folder / "draft.json", doc)


def _commit(folder, after, updates, drafts=None):
    """Stage all backups, replace one independent file at a time, roll back on failure."""
    before = state(folder)
    if not updates and not drafts:
        if after != before:
            atomic(folder / "current.json", after)
        return
    records = managed(folder)
    updated = dict(records)
    if updates:
        import history

        history.record_backups(folder, records)
        (folder / "backups").mkdir(exist_ok=True, mode=0o700)
    paths = {}
    for mid, (data, version) in updates.items():
        rec = records[mid]
        path = bound_file(folder, mid, records)
        original = path.read_bytes()
        require(digest(decode(original)) == rec["hash"], "备份前节点被外部修改，请重新核对")
        backup = uid()
        saved = folder / "backups" / (backup + ".json")
        write_new(saved, original)
        require(saved.read_bytes() == original, "无法核实备份，未开始写入")
        paths[mid] = (path, original)
        updated[mid] = dict(
            rec,
            hash=digest(data),
            old_hash=rec["hash"],
            backup=backup,
            old_version=rec["version"],
            version=version,
        )
    pending = dict(before=before, after=after, records=records, updated=updated, mids=list(updates))
    if drafts:
        pending["drafts"] = drafts
    atomic(folder / "pending.json", pending)
    try:
        if updates:
            history.record_backups(folder, updated, staged=True)
        for mid, (data, _) in updates.items():
            path, original = paths[mid]
            require(
                bound_file(folder, mid, records) == path and path.read_bytes() == original,
                "写入前绑定节点已变化",
            )
            atomic(path, data)
            require(digest(file_json(path)) == updated[mid]["hash"], "更新后的配置检查失败")
        for mid in updates:
            bound_file(folder, mid, updated)
        if updates:
            atomic(folder / "managed.json", updated)
        if drafts:
            require(_draft_token(folder) == (digest(drafts[0]) if drafts[0] else None), "草稿已改变")
            _write_draft(folder, drafts[1])
        if after != before:
            atomic(folder / "current.json", after)
        (folder / "pending.json").unlink()
    except Exception as exc:
        try:
            _rollback_files(folder, pending)
        except Exception:
            raise Refused(
                "部分文件可能已更新，自动恢复未完成。请保留原节点，不要重载，到设置恢复中断的更新"
            ) from None
        from common import reason

        raise Refused("更新失败，已恢复到更新前的版本。" + reason(exc)) from None


def update(p, folder, expected, mids, confirm=False, *, workspace=None):
    require(confirm and set(mids) <= set(expected["eligible"]), "请按预览选择要更新的已绑定组合并确认")
    with transaction(folder):
        available(folder)
        if workspace is not None:
            workspace._check()
        records = managed(folder)
        require(expected["bindings"] == digest(records), "绑定关系变化，请重新检查")
        local = expected["local_deletion"]
        if local:
            require(not mids and _only_deletions(current(folder)[1], p), "仅能完成未引用的规则集删除")
        for mid in () if local else p["modes"].keys() & records.keys():
            bound_file(folder, mid, records)
            require(records[mid]["data"] == p["location"]["data"], "安装位置变化，必须先核实旧绑定")
        require(not set(expected["removed"]).intersection(records), "删除前请先解除绑定")
        require(not ((expected.get("addition") or expected.get("rebuild")) and mids),
                "本次只生成本地 TUN 版，不写副本")
        require(not set(mids).intersection(expected["deferred"]), variants.REVIEW)
        prepared = {}
        diff = _stage(p, folder, False, expected, prepared=prepared, rebuild=expected["rebuild"])
        try:
            return _complete(folder, diff, p, mids, records, workspace, expected)
        except Exception:
            if prepared:
                _discard_uncommitted(folder, diff, prepared)
            raise


def _discard_uncommitted(folder, diff, prepared):
    """Remove only this call's unreferenced addition on a failed pointer commit."""
    try:
        available(folder)
        before = state(folder)
        if before["active"] != diff["base"] or diff["version"] in before.values():
            return
        root = folder / "versions" / identifier(diff["version"])
        if any(migration._read(root, name) != data for name, data in prepared.items()):
            return
        for name, data in prepared.items():
            require(migration._read(root, name) == data, "生成临时文件发生变化")
            (root / name).unlink()
        (root / "import").rmdir()
        root.rmdir()
    except (OSError, ValueError, Refused):
        # Never sweep unknown files, links, or an unfinished recovery journal.
        return


def _complete(folder, diff, p, mids, records, workspace, expected):
    after = (
        state(folder) if not diff["published"] else dict(active=diff["version"], previous=diff["base"])
    )
    root, _, info = revision(folder, after["active"])
    updates = {}
    for mid in mids:
        require(
            mid in records and info["files"][mid] != records[mid]["hash"], "已无此项变更，请重做预览"
        )
        data = file_json(root / "import" / (identifier(mid) + ".json"))
        require(digest(data) == info["files"][mid], "已生成的文件在写入前发生变化")
        updates[mid] = (data, after["active"])
    drafts = None
    pair = (None, None)
    if workspace is not None:
        pair = workspace.rebase(expected, after, p)
        if pair[0] != pair[1]:
            migration.preserve(folder)
            drafts = pair
    _commit(folder, after, updates, drafts)
    if pair[1] is not None:
        diff["remaining_draft"] = digest(pair[1])
    return dict(diff, updated=list(updates))


def apply(folder, mid, confirm=False, restore=False):
    """Single-item API and verified, reversible previous-copy restore."""
    require(confirm, "需要确认更新或恢复这个已绑定的智能节点")
    with transaction(folder):
        available(folder)
        bound_file(folder, mid)
        rec = managed(folder)[mid]
        root, p, info = current(folder)
        version = state(folder)["active"]
        require(mid not in info.get("deferred", {}), variants.REVIEW)
        path = root / "import" / (identifier(mid) + ".json")
        if restore:
            require(rec.get("backup"), "此节点暂无备份")
            version = rec["old_version"]
            root, old, info = revision(folder, version)
            require(mid not in info.get("deferred", {}), variants.REVIEW)
            require(
                old["location"] == p["location"] and info["files"][mid] == rec["old_hash"],
                "备份安装位置或来源变化，停止恢复",
            )
            p = old
            path = folder / "backups" / (identifier(rec["backup"]) + ".json")
        sources.check_version(p["location"])
        syntax(p["location"], path)
        data = file_json(path)
        require(
            digest(data) == info["files"][mid] and data == compose.generate(p, mid=mid, anchors=anchors(root, info))[mid],
            "原节点或防护基线变化，已拒绝覆盖",
        )
        if rec["hash"] == digest(data):
            return False
        _commit(folder, state(folder), {mid: (data, version)})
        return True
