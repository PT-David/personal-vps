"""Explicit, single-record review of grants outside the published project."""

import hashlib
import sqlite3
import uuid
from pathlib import Path

import history
import migration
import publish
import sources
from common import decode, digest, require, transaction
from widgets import Dialog, button, confirm, enable, grid, sync, text

CHANGED = "项目、旧绑定或外部副本有变化。请关闭清单，重新核对。"
ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error, RuntimeError)


def _source(folder, mid, rec):
    """Never use an arbitrary installation path from managed.json to open a database."""
    base = Path("versions") / publish.identifier(rec["version"])
    project = decode(migration._read(folder, base / "project.json"))
    info = decode(migration._read(folder, base / "manifest.json"))
    data = migration._read(folder, base / "import" / (publish.identifier(mid) + ".json"))
    require(
        info["project"] == digest(project)
        and info["files"][mid] == rec["hash"] == digest(decode(data))
        and project["location"]["data"] == rec["data"],
        CHANGED,
    )
    return project["modes"][mid]["name"], info["utc"], digest(info)


def _evidence(d, rec, proof):
    root = Path(d.saved["location"]["data"])
    require(str(root) == rec["data"] and root.resolve(strict=True) == root, CHANGED)
    name = rec["file"]
    require(name.lower().endswith(".json") and str(uuid.UUID(name[:-5])) == name[:-5].lower(), CHANGED)
    config = root / "guiConfigs"
    require(
        config.resolve(strict=True) == config
        and sources.database(root).resolve(strict=True) == sources.database(root),
        CHANGED,
    )
    rows = sources.custom_files(root)
    owned = [r for r in rows if r["IndexId"] == rec["id"]]
    aliases = [r for r in rows if str(r["Address"]).casefold() == name.casefold()]
    identity = sources.active_profile(root, rec["id"])
    proof.extend([owned, aliases, identity])
    label = "记录已移除" if not owned and identity is None else "记录身份无法确认"
    trusted = (
        len(owned) == 1
        and aliases == owned
        and identity
        and identity["ConfigType"] == 2
        and owned[0]["Address"] == name
    )
    if trusted:
        label = "记录别名「" + str(identity["Remarks"] or "未命名") + "」"
    path = config / name
    try:
        stat = path.lstat()
    except FileNotFoundError:
        proof.append("absent")
        return "已丢失", label + "。原文件已丢失。"
    proof.append([stat.st_dev, stat.st_ino, stat.st_ctime_ns, stat.st_mtime_ns, stat.st_size])
    if not trusted:
        return "无法确认", label + "。原文件名仍存在，归属无法确认。"
    require(stat.st_size <= 16 * 1024 * 1024, CHANGED)
    raw = publish.unique_path(root, rows, owned[0]).read_bytes()
    proof.append(hashlib.sha256(raw).hexdigest())
    try:
        if digest(decode(raw)) == rec["hash"]:
            return "一致", label + "。外部文件存在，内容与授权记录一致。"
    except (ValueError, RecursionError):
        pass
    return "被修改", label + "。外部文件存在，内容被修改或已无法解析。"


def _item(d, mid, rec):
    name = "来源未核实"
    utc = "时间未知"
    proof = [mid, rec, d.token, publish.state(d.folder)]
    try:
        name, utc, manifest = _source(d.folder, mid, rec)
        proof.append(manifest)
        state, note = _evidence(d, rec, proof)
    except ERRORS:
        state, note = "无法确认", "来源、安装位置或外部记录无法核实。请保留文件，勿按名称操作。"
    tail = str(rec.get("file", ""))[-13:]
    detail = (
        f"组合　{name}　编号 {mid}\n来源版本　{rec.get('version', '未知')}　{utc}\n"
        f"授权记录　{rec.get('id', '未知')}　文件尾号 {tail}\n{note}"
    )
    if mid in d.project["modes"]:
        detail += "\n当前草稿还引用此编号。解除后再次发布也需重新核准。"
    return dict(mid=mid, name=name, state=state, tail=tail, detail=detail, token=digest(proof))


def list_old(d):
    d._check()
    known = publish.managed(d.folder)
    return {mid: _item(d, mid, rec) for mid, rec in known.items() if mid not in d.saved["modes"]}


def _check(d, item):
    d._check()
    known = publish.managed(d.folder)
    mid = item["mid"]
    require(mid in known and mid not in d.saved["modes"] and _item(d, mid, known[mid]) == item, CHANGED)
    return known


def detach(d, item, confirm=False):
    require(confirm is True, "请逐项确认需要解除的旧授权。")
    with transaction(d.folder):
        history._safe(d.folder / "managed.json", False)
        known = _check(d, item)
        publish._detach_locked(d.folder, known, [item["mid"]])


def rollback_summary(d, prior, records):
    current = d.saved["modes"]
    lost = current.keys() - prior["modes"].keys()
    names = {**current, **prior["modes"]}

    def label(mid):
        if mid in names:
            return names[mid]["name"]
        return _item(d, mid, records[mid])["name"]

    def joined(ids):
        return "、".join(label(k) + "（" + k[:8] + "）" for k in sorted(ids)) or "无"

    return (
        "从当前项目消失　"
        + joined(lost)
        + "\n"
        + "仍保留写入授权　"
        + joined(records)
        + "\n"
        + "其中需在设置中核对的旧绑定　"
        + joined(records.keys() - prior["modes"].keys())
        + "\n"
        + "外部副本不作任何更改。以下未绑定组合如曾导入，副本仍保留，不能确认归属。"
        + joined(lost - records.keys())
    )


def show(app, items):
    require(items, "当前没有待核对的旧授权。")
    win = Dialog(app.root, "核对旧绑定", "old_bindings", 840, 546)
    text(
        win.body,
        "这些授权不在当前生成版中。仍被引用的历史受保护。每次仅能解除选中这一份。",
        "Body",
        wraplength=750,
    )
    tree = win.tree = grid(
        win.body,
        [("原组合", 208), ("组合编号", 120), ("文件尾号", 145), ("外部文件", 120)],
        "old_records",
        False,
        4,
    )
    sync(tree, [(k, (v["name"], k[:8], v["tail"], v["state"]), "") for k, v in items.items()])
    app.read_list(win, "")
    win.contents.configure(height=6)

    def select(*_):
        picked = tree.selection()
        win.contents.configure(state="normal")
        win.contents.delete("1.0", "end")
        win.contents.insert(
            "1.0",
            items[picked[0]]["detail"] if picked else "请先选中一条记录，核对组合编号、来源版本及文件尾号。",
        )
        win.contents.configure(state="disabled")
        enable(win.accept, len(picked) == 1)

    def review():
        require(len(tree.selection()) == 1, "请先选中一条旧绑定。")
        item = items[tree.selection()[0]]
        _check(app.draft, item)

        def done():
            detach(app.draft, item, True)
            win.destroy()
            app.grant_changed(
                "只解除了这一条旧授权。外部文件未动，未删除或重新启用节点。需要更新时请重新核准绑定。"
            )
            app.archive.refresh()

        confirm(
            win,
            "仅解除选中的旧绑定",
            item["detail"]
            + "\n\n只撤销这条写入授权，不会删除文件或启用组合。旧存档将按剩余引用重新核算保护。",
            "解除这一条",
            done,
            True,
        )

    button(win.actions, "常见问题", lambda: app.open_faq("核对旧绑定", parent=win), "Link", "grant_faq")
    win.present("核对并解除这一条", review)
    tree.bind("<<TreeviewSelect>>", select)
    select()
    tree.focus_set()
