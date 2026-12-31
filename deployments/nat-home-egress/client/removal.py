"""Remove one ID from the working project and, separately, its saved image.

Never regenerate the other modes, touch an external copy or run archive cleanup here.
"""

import os
import sqlite3
import tempfile
from copy import deepcopy
from pathlib import Path

import books
import history
import migration
import egress
import publish
import sources
from common import Refused, atomic, decode, digest, file_json, require, write_new

STALE = "预览后项目、活动项或绑定已改变。请重新识别，再核对删除范围。"
SWITCH = "请在 v2rayN 切换到保留的普通节点或已绑定组合，检查加载后重新识别。"
UNKNOWN = "无法确认当前活动项的归属。" + SWITCH


def _verify_store(d):
    """Check the working directory and every published input before using it."""
    folder = history._root(d.folder)
    for f in ("draft.json", "current.json", "managed.json"):
        if os.path.lexists(folder / f):
            history._safe(folder / f, False)
    d._check()
    require(not d.warning, "请先在设置核对不同步的草稿，再移除组合。")
    history._document(folder, d.project)
    if d.base:
        base = Path("versions") / publish.identifier(d.base)
        info = decode(migration._read(folder, base / "manifest.json"))
        saved = decode(migration._read(folder, base / "project.json"))
        require(
            info == d.info and digest(saved) == info["project"] and books.upgrade(saved, folder) == d.saved,
            STALE,
        )
        history._document(folder, d.saved)
        for mid, h in info["files"].items():
            content = migration._read(folder, base / "import" / (publish.identifier(mid) + ".json"))
            require(digest(decode(content)) == h, "原生成文件已改变，请核对版本和存档。")


def _activity(d, mid, records):
    """A Custom with no trustworthy owner is not evidence that the target is idle."""
    if mid not in d.saved["modes"]:
        return "draft", "还没有生成版，无需处理外部绑定。", "", None
    root = Path(d.saved["location"]["data"])
    binding = records.get(mid)
    try:
        index = sources.app_settings(root).get("IndexId")
        item = sources.active_profile(root, index)
        report = publish.scan(d.folder)
        scan = report[mid]
        matches = scan["matches"]
        evidence = digest([index, item, scan])
        if binding:
            rows = [r for r in sources.custom_files(root) if r["IndexId"] == binding["id"]]
            if scan["status"] == "drift":
                detail = "绑定异常。副本缺失、被手改或身份有歧义，写入已锁定。"
            else:
                detail = "仍有写入授权。"
            if len(rows) == 1 and rows[0]["Address"] == binding["file"]:
                detail += (
                    "绑定记录为「"
                    + str(rows[0].get("Remarks") or "未命名")
                    + "」，请核对该记录和文件尾号 "
                    + binding["file"][-13:]
                    + "。"
                )
            else:
                detail += "不能确认原记录，请勿按别名移除其他节点。"
        else:
            detail = (
                "未绑定。找到 "
                + str(len(matches))
                + " 份同内容副本。内容和别名不能证明归属，旧版也可能仍在。"
            )
        if binding and binding["id"] == index:
            return "active", detail, "所选组合仍是活动项。" + SWITCH, evidence
        if not item or not index:
            return "unknown", detail, UNKNOWN, evidence
        retained_hash = None
        if item["ConfigType"] in (2, 13):
            # A switched, independently bound record is meaningful even when two
            # generated files are identical. A matching alias never suffices.
            other = [key for key, r in records.items() if key != mid and r["id"] == index and key in report]
            if len(other) != 1 or report[other[0]]["status"] not in ("bound", "outdated"):
                if any(r["IndexId"] == index for r in matches):
                    return (
                        "possible",
                        detail,
                        "活动副本与此组合同内容，不能排除仍在使用。" + SWITCH,
                        evidence,
                    )
                return "unknown", detail, UNKNOWN, evidence
            retained_hash = records[other[0]]["hash"]
        # v2rayN can persist the new selection before its service has reloaded.
        # A stale live file might be an older B, even after local rules changed.
        running = file_json(sources.live_path(root))
        live_hash = digest(running)
        evidence = digest([evidence, live_hash])
        if retained_hash:
            if live_hash != retained_hash:
                return "possible", detail, "运行配置与保留项的副本不一致。请重启服务后检查加载。", evidence
        elif live_hash == d.info["files"][mid] or any(
            egress.valid(ob.get("tag")) for ob in running.get("outbounds", []) if isinstance(ob, dict)
        ):
            return (
                "possible",
                detail,
                "已选择普通节点，运行文件仍像是智能组合配置。请重启服务后检查加载。",
                evidence,
            )
        return "other", detail, "", evidence
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
        return "unknown", "副本信息不足，请保留原文件。", UNKNOWN, None


def _scope(d, mid):
    _verify_store(d)
    work, saved = d.project, d.saved
    mode = work["modes"].get(mid)
    require(mode, "请在首页重新选择仍存在的组合。")
    require(not any(m.get("tun_of") == mid for src in (saved, work) for m in src["modes"].values()),
            "请先切回普通版并单独卸下关联的 TUN 版")
    prior = saved["modes"].get(mid)
    sid = mode["rule_set"]
    labels = books.labels(work, saved)
    users = {}
    for project in (saved, work):
        for key in books.refs(project, sid):
            if key != mid:
                users[key] = project["modes"][key]["name"]
    changes_set = bool(prior and prior["rule_set"] != sid)
    last = len(work["rule_sets"]) == 1 or (
        d.base and sid in saved["rule_sets"] and len(saved["rule_sets"]) == 1
    )
    exclusive = not (users or last or changes_set)
    if changes_set:
        rule = (
            "组合有未发布的改绑。原规则集「"
            + labels[prior["rule_set"]]
            + "」和当前规则集均保留，请另行核对。"
        )
        if users:
            rule += "当前规则集也供以下组合使用。" + "、".join(users.values())
    elif users:
        rule = "共用，必须保留。生成版或草稿中仍有下列引用。" + "、".join(users.values())
    elif last:
        rule = "没有其他引用。项目至少保留一套规则，不能一并移除。"
    else:
        rule = "独占，默认保留。勾选后同时移除该规则集、其中的草稿和相关撤销记录。"
    records = publish.managed(d.folder)
    state, copy, stop, evidence = _activity(d, mid, records)
    if mid in records:
        stop += "请先核对这一项并单独解除绑定。解绑只撤销写入权限，不会删除节点。"
    name = mode["name"]
    notes = ["组合　" + name]
    if prior and prior["name"] != name:
        notes.append("已生成版原名　" + prior["name"])
    notes.extend(
        [
            "规则集　" + labels[sid] + "。" + rule,
            "草稿　"
            + ("有未发布编辑。" if d.mode_dirty(mid) else "与生成版一致。")
            + "移除此组合并清除相关撤销记录。保留其他编辑、基础节点和授权。",
            "本地文件　"
            + (
                "从新版本和当前导入目录移除这一份 JSON。原生成版转为受保护的上版。"
                if prior
                else "只有草稿，尚无此组合的生成文件。"
            ),
            "绑定与副本　" + copy,
            "外部操作　要停用时，先切换到保留项，再在 v2rayN 手动移除已核实的那一份自定义配置，回首页点「重新识别」。不确定时先保留。工作台不会删除外部副本。",
        ]
    )
    token = digest([mid, d.base, d.token, work, d.info, records, state, evidence, publish.state(d.folder)])
    return dict(
        mid=mid,
        sid=sid,
        name=name,
        label=labels[sid],
        exclusive=exclusive,
        can_remove=not stop,
        bound=mid in records,
        activity=state,
        blocked=stop,
        details="\n\n".join(notes),
        token=token,
    )


def preview(d, mid):
    plan = _scope(d, mid)
    try:
        archive = history.related(d.folder, mid)
    except (OSError, Refused):
        archive = "暂时无法确认存档清单。请保留历史，在设置中单独核对。"
    plan["details"] += "\n\n历史与备份　" + archive + " 本次不清理历史。请在「设置与诊断」中另行预览与清理。"
    return plan


def _project(project, mid, sid):
    new = deepcopy(project)
    new["modes"].pop(mid, None)
    if sid:
        new["rule_sets"].pop(sid, None)
    return books.check(new)


def _undo(d, mid, sid, work, focus):
    """Keep independent inverse changes, including those sharing a frame with this mode."""
    stacks = {}
    for owner, frames in d.stacks.items():
        for frame in frames:
            edits = []
            for field, key, old, expected in frame["edits"]:
                if field == "modes" and (key == mid or (sid and old and old.get("rule_set") == sid)):
                    continue
                if field == "rule_sets" and key == sid:
                    continue
                edits.append([field, key, old, expected])
            if not edits:
                continue
            dest = owner if owner in work["rule_sets"] else focus
            target = frame["focus"] if frame["focus"] in work["rule_sets"] else dest
            owners = [o for o in frame["owners"] if o != sid]
            stacks.setdefault(dest, []).append(dict(frame, edits=edits, owners=owners, focus=target))
    return stacks


def _snapshot(d, saved):
    """Copy verified survivor bytes only. No generation from pending nodes or rules."""
    parent = d.folder / "versions"
    history._safe(parent, True)
    files = {k: d.info["files"][k] for k in saved["modes"]}
    version = publish.uid()
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        temp = Path(tmp)
        (temp / "import").mkdir()
        for k, h in files.items():
            name = publish.identifier(k) + ".json"
            raw = migration._read(d.folder, Path("versions") / d.base / "import" / name)
            require(digest(decode(raw)) == h, STALE)
            path = temp / "import" / name
            write_new(path, raw)
            stamp = (parent / d.base / "import" / name).stat()
            os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        atomic(temp / "project.json", saved)
        info = dict(project=digest(saved), files=files, utc=publish.now(), rules=books.fingerprint(saved))
        if "artifacts" in d.info:
            info["artifacts"] = {k: d.info["artifacts"][k] for k in files}
        deferred = {k:v for k,v in d.info.get("deferred", {}).items() if k in files}
        if deferred:
            info["deferred"] = deferred
        atomic(temp / "manifest.json",info)
        temp.rename(parent / version)
    publish.revision(d.folder, version)
    return dict(active=version, previous=d.base)


def apply(d, plan, drop_set=False, confirm=False):
    require(confirm is True and type(drop_set) is bool, "请核对清单并明确确认移除范围。")
    mid = plan["mid"]
    with history._lock(d.folder):
        current = _scope(d, mid)
        require(current["token"] == plan["token"], STALE)
        require(current["can_remove"], current["blocked"])
        require(not drop_set or current["exclusive"], "规则集仍有引用、改绑或必须保留，请重新核对。")
        sid = current["sid"] if drop_set else None
        saved = _project(d.saved, mid, sid) if d.base else d.saved
        work = _project(d.project, mid, sid)
        focus = d.sid if d.sid in work["rule_sets"] else next(iter(work["rule_sets"]))
        stacks = _undo(d, mid, sid, work, focus)
        before = file_json(d.path) if d.token else None
        migration.preserve(d.folder)
        after = _snapshot(d, saved) if saved != d.saved else publish.state(d.folder)
        next_doc = d._encode(work, focus, stacks, after["active"]) if work != saved or stacks else None
        require(_scope(d, mid)["token"] == current["token"], STALE)
        drafts = (before, next_doc) if before != next_doc else None
        publish._commit(d.folder, after, {}, drafts)
    return dict(name=current["name"], removed_set=sid is not None, published=after["active"] != d.base)


def restoring(d, project):
    restored = books.upgrade(project, d.folder)
    names = [m["name"] for mid, m in restored["modes"].items() if mid not in d.project["modes"]]
    labels = books.labels(restored, d.project)
    rules = [labels[s] for s in restored["rule_sets"] if s not in d.project["rule_sets"]]
    return (
        "可能重新出现的组合　"
        + ("、".join(names) or "无")
        + "\n可能重新出现的规则集　"
        + ("、".join(rules) or "无")
    )


def recovery_summary(d):
    pending = decode(migration._read(d.folder, Path("pending.json")))
    results = []
    for label, version in [("恢复后", pending["before"]["active"]), ("中断时", pending["after"]["active"])]:
        if version:
            _, p, _ = publish.revision(d.folder, version)
            results.append(
                label
                + "的组合　"
                + ("、".join(m["name"] for m in p["modes"].values()) or "无")
                + "\n"
                + restoring(d, p)
            )
    if pending.get("drafts") and pending["drafts"][0]:
        results.append("原草稿\n" + restoring(d, pending["drafts"][0]["project"]))
    return "\n\n".join(results)
