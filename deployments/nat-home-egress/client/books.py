"""Schema 4 projects. Rule-set content, mode references and shared nodes have separate identities."""

import re
import uuid
from collections import Counter
from copy import deepcopy
from pathlib import Path

import egress
import policy
from common import digest, require

FIELDS = ("rules", "rule_ids", "origins", "default", "domainStrategy", "last_import")
COMMON = ("nodes", "trust", "location", "exits")
BAD = "项目的规则集、组合或引用不完整。请保留原件并核对版本"
ID = re.compile("[a-f0-9]{32}")


def prepare(p):
    """Attach editing IDs to old rows without changing their original v2rayN IDs."""
    require(p["schema"] == 3, "不支持该草稿版本，请保留原目录并核对工具版本")
    if "rule_ids" not in p:
        p["rule_ids"] = [digest([position, row])[:32] for position, row in enumerate(p["rules"])]
        p["origins"] = {i: {"kind": "旧版本地规则"} for i in p["rule_ids"]}
    check_rows(p)
    return p


def check_rows(p):
    ids = p["rule_ids"]
    require(
        isinstance(p["rules"], list)
        and isinstance(ids, list)
        and len(set(ids)) == len(ids) == len(p["rules"])
        and isinstance(p["origins"], dict)
        and set(ids) == set(p["origins"])
        and all(isinstance(i, str) and ID.fullmatch(i) for i in ids),
        "草稿中的规则标识不一致，停止更新。请从上次生成版恢复",
    )


def name(value):
    require(
        isinstance(value, str) and 0 < len(value.strip()) <= 48 and not any(c in value for c in "\n\r\t"),
        "请输入 1 到 48 个字的规则集名称",
    )
    return value.strip()


def check(project):
    require(project["schema"] == 4 and not set(FIELDS).intersection(project), BAD)
    egress.check(project.get("exits", {}))
    destinations = egress.labels(project, True)
    groups = egress.labels(project)
    require(
        all(n.get("exit") in groups for n in project["nodes"].values()), "节点所在出口不存在，请检查节点分组"
    )
    sets = project["rule_sets"]
    require(isinstance(sets, dict) and sets and isinstance(project["modes"], dict), BAD)
    for sid, book in sets.items():
        require(
            ID.fullmatch(sid)
            and set(book) <= set(FIELDS) | {"name", "revision"}
            and book["name"] == name(book["name"])
            and type(book["revision"]) is int
            and book["revision"] >= 1
            and book["default"] in destinations
            and book["domainStrategy"] in policy.STRATEGIES,
            BAD,
        )
        check_rows(book)
        if book["rules"]:
            rows = policy.normalize(book["rules"])
            require(all(row.get("outboundTag") in destinations for row in rows), BAD)
    names = set()
    parents = set()
    for mid, mode in project["modes"].items():
        require(
            ID.fullmatch(mid)
            and set(mode) - {"tun_of"} == {"name", "selected", "rule_set"}
            and mode["rule_set"] in sets,
            BAD,
        )
        require(mode["name"].casefold() not in names, "组合重名，请保留各自独立的名称")
        names.add(mode["name"].casefold())
        if "tun_of" in mode:
            ref = mode["tun_of"]
            parent = project["modes"].get(ref)
            require(
                parent and "tun_of" not in parent and ref not in parents
                and mode["name"].startswith("TUN · ")
                and mode["selected"] == parent["selected"] and mode["rule_set"] == parent["rule_set"],
                "TUN 版需要唯一普通版，两版共用同一规则集与线路选择。请保留原项目",
            )
            parents.add(ref)
        require(
            isinstance(mode["selected"], dict)
            and mode["selected"].keys() <= groups.keys()
            and all(
                project["nodes"].get(nid, {}).get("exit") == tag for tag, nid in mode["selected"].items()
            ),
            "该组合引用的节点尚未生成，请同时选择节点库变更，或先重新配对",
        )
    return project


def fields(p):
    return {k: p[k] for k in FIELDS if k in p}


def upgrade(source, folder):
    """Project older versions in memory. All snapshots of the same legacy store share one ID."""
    if source["schema"] == 4:
        return check(deepcopy(source))
    p = prepare(deepcopy(source))
    sid = uuid.uuid5(uuid.NAMESPACE_URL, "vps-workbench:legacy:" + str(Path(folder).absolute())).hex
    doc = {k: v for k, v in p.items() if k not in FIELDS}
    doc.update(
        schema=4,
        rule_sets={sid: dict(fields(p), name="原规则" if p["rules"] or p["modes"] else "日常", revision=1)},
    )
    for item in doc["modes"].values():
        require("rule_set" not in item, BAD)
        item["rule_set"] = sid
    return check(doc)


def view(project, sid):
    """Projection for the existing single-set editor. Never used as a publication snapshot."""
    return {
        **{k: v for k, v in project.items() if k != "rule_sets"},
        **fields(project["rule_sets"][sid]),
        "schema": 3,
    }


def from_view(project, sid, edit):
    edit = prepare(deepcopy(edit))
    doc = {k: v for k, v in edit.items() if k not in FIELDS}
    sets = deepcopy(project["rule_sets"])
    sets[sid] = dict(fields(edit), **{k: sets[sid][k] for k in ("name", "revision")})
    for mode in doc["modes"].values():
        mode.setdefault("rule_set", sid)
    return check(dict(doc, schema=4, rule_sets=sets))


def content(book):
    return {k: book[k] for k in ("rules", "default", "domainStrategy")}


def fingerprint(project):
    if project["schema"] == 3:
        return digest(policy.export_rules(project))[:12]
    check(project)
    return digest(
        {"sets": project["rule_sets"], "links": {k: v["rule_set"] for k, v in project["modes"].items()}}
    )


def for_mode(project, mid):
    if project["schema"] == 3:
        require(
            "rule_set" not in project["modes"][mid], "请用完整项目发布，不能将编辑视图作为单一规则集生成"
        )
        return project
    require(project["schema"] == 4, BAD)
    return view(project, project["modes"][mid]["rule_set"])


def labels(project, previous=None):
    # Include removed sets in review dialogs in case a name has been reused.
    sets = {**(previous["rule_sets"] if previous else {}), **project["rule_sets"]}
    names = {sid: s["name"] for sid, s in sets.items()}
    counts = Counter(name.casefold() for name in names.values())
    # The start of the label must disambiguate even a 48-character name in a
    # narrow selector. Reserve literal user names before assigning short IDs.
    values = names.copy()
    used = set(counts)
    number = 1
    for sid in sorted(k for k, name in names.items() if counts[name.casefold()] > 1):
        label = f"[{sid[:6]}] {names[sid]}"
        while label.casefold() in used:
            label = f"[{number} {sid[:6]}] {names[sid]}"
            number += 1
        used.add(label.casefold())
        values[sid] = label
    return values


def refs(project, sid):
    return [mid for mid, m in project["modes"].items() if m["rule_set"] == sid]


def differences(old, new):
    """Partition unconfirmed edits by owner. Rebinding belongs to the destination set."""
    sets = old["rule_sets"].keys() | new["rule_sets"].keys()
    groups = {k for k in sets if old["rule_sets"].get(k) != new["rule_sets"].get(k)}
    for mid in old["modes"].keys() | new["modes"].keys():
        a, b = old["modes"].get(mid), new["modes"].get(mid)
        if a != b:
            groups.add((b or a)["rule_set"])
    shared = any(old.get(k) != new.get(k) for k in COMMON)
    return groups, shared


def candidate(saved, draft, selection, shared):
    """Start from the last publish, never from a draft containing unrelated work."""
    result = deepcopy(saved)
    if shared:
        for k in COMMON:
            if k in draft:
                result[k] = deepcopy(draft[k])
            else:
                result.pop(k, None)
    for sid in selection:
        old = saved["rule_sets"].get(sid)
        new = draft["rule_sets"].get(sid)
        require(new or old, BAD)
        if new:
            rev = old["revision"] + int(content(old) != content(new)) if old else 1
            result["rule_sets"][sid] = dict(deepcopy(new), revision=rev)
        else:
            result["rule_sets"].pop(sid)
    for mid in saved["modes"].keys() | draft["modes"].keys():
        old, new = saved["modes"].get(mid), draft["modes"].get(mid)
        if (new or old)["rule_set"] not in selection:
            continue
        if new:
            result["modes"][mid] = deepcopy(new)
        else:
            result["modes"].pop(mid)
    require(
        all(m["rule_set"] in result["rule_sets"] for m in result["modes"].values()),
        "有组合仍引用被移除的规则集，请同时确认改绑后的规则集",
    )
    if not shared:
        for sid in set(selection) & result["rule_sets"].keys():
            book = result["rule_sets"][sid]
            declared = {book["default"], *(r["outboundTag"] for r in book["rules"])}
            require(
                declared <= egress.labels(result, True).keys(),
                "新出口尚未保存，请同时勾选共享出口与节点库变更。",
            )
    return check(result)


def delta(before, after, focus):
    """Store inverse edits by key. Undoing B must never replace A's newer rows."""
    edits = []
    for field in ("rule_sets", "modes", *COMMON):
        if field == "location":
            old, new = ({"location": p.get(field)} for p in (before, after))
        else:
            old, new = before.get(field, {}), after.get(field, {})
        for key in old.keys() | new.keys():
            if old.get(key) != new.get(key):
                edits.append([field, key, old.get(key), digest(new.get(key))])
    owners, shared = differences(before, after)
    return dict(focus=focus, edits=edits, owners=sorted(owners), shared=shared)


def undo_points(frames):
    """Keep the last independent policy and shared edit, in original undo order."""
    kept, covered = [], set()
    for frame in reversed(frames):
        areas = set(frame["owners"])
        if frame["shared"]:
            areas.add("shared")
        if areas - covered:
            kept.append(frame)
            covered.update(areas)
    return list(reversed(kept))


def reverse(project, frame):
    out = deepcopy(project)
    for field, key, value, expected in frame["edits"]:
        require(
            field in ("rule_sets", "modes", *COMMON)
            and (
                key == "location"
                if field == "location"
                else egress.valid(key)
                if field == "exits"
                else ID.fullmatch(key)
            ),
            BAD,
        )
        target = out if field == "location" else out.setdefault(field, {})
        require(digest(target.get(key)) == expected, "此项后来已有新编辑，请先撤销相关更改")
        if value is None:
            target.pop(key, None)
        else:
            target[key] = deepcopy(value)
    if not out.get("exits"):
        out.pop("exits", None)
    return check(out)
