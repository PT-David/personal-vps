"""Export only explicitly selected, generated combinations. No client, core or PPM process."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass

import books
import egress
import nodes
import ppm_plan as wire
import publish
from common import Refused, digest, packed, require
from exchange_store import Catalog, Copied as Copied, Store, read_catalog as read_catalog, sha


@dataclass(frozen=True)
class Line:
    exit: str
    label: str
    alias: str
    kind: str
    selected: str
    status: str


@dataclass(frozen=True)
class Preview:
    selected: tuple
    catalog: Catalog | None
    choices: dict
    aliases: dict
    summaries: dict
    lines: dict
    missing: tuple
    issues: tuple
    blob: bytes
    state: dict

    @property
    def checksum(self):
        return sha(self.blob) if self.blob else ""


def _rev(previous, content, **extra):
    value = digest(content)
    n = 1 if not previous else previous["revision"] + int(previous["hash"] != value)
    require(wire.revision(n), "修订号已达上限，请保留原记录")
    return dict(revision=n, hash=value, **extra)


def _source(p, nid, tag):
    entry = p["nodes"][nid]
    kind, identity = nodes.inspect(entry["outbound"])
    actual = digest([digest(identity), tag, entry["source"], entry["outbound"]])
    require(
        entry["kind"] == kind
        and entry["identity"] == digest(identity)
        and entry["exit"] == tag
        and p["trust"].get(nid) == actual,
        "生成版本中的节点身份或出口未获确认，请核对并重新生成",
    )
    return digest([nid, tag, kind, actual])


def _secrets(project):
    """Never use node properties as public labels. Reject accidental copies into text fields."""
    for nid, item in project["nodes"].items():
        yield nid
        yield item["identity"]
        yield project["trust"].get(nid)
        ob = item["outbound"]
        s, stream = ob["settings"], ob["streamSettings"]
        yield s["address"]
        if "id" in s:
            yield s["id"]
        for key in ("realitySettings", "hysteriaSettings", "tlsSettings"):
            row = stream.get(key, {})
            for field in ("auth", "password", "shortId", "publicKey", "pinnedPeerCertSha256"):
                if row.get(field):
                    yield row[field]


def _visible(doc, project):
    labels = [i["name"] for i in doc["ruleSets"] + doc["combinations"]]
    for item in doc["ruleSets"]:
        policy = item["policy"]
        labels.extend(policy.get("exits", {}).values())
        labels.extend(v.split(":", 1)[1] for row in policy["rules"] for v in row["domain"])
    public = {label.casefold() for label in labels}
    combined = "\n".join(public)
    for word in _secrets(project):
        if word and (word.casefold() in public or (len(word) >= 6 and word.casefold() in combined)):
            raise Refused("公开名称或域名与节点私有字段重合，未生成交换文件")


def _catalog(catalog, previous):
    if not catalog:
        return {}, {}
    doc = catalog.document()
    ref = dict(id=doc["catalogId"], revision=doc["revision"], hash=sha(catalog.blob))
    seen = previous.get(ref["id"])
    if seen:
        require(
            ref == dict(seen, id=ref["id"]) or ref["revision"] > seen["revision"],
            "清单修订较旧或同版内容已改变，请重新取得当前清单",
        )
    return ref, {row["nodeId"]: row for row in doc["nodes"]}


def _lines(p, mids, previous, state, ref, remote, choices, issues):
    result = {}
    claimed = {}
    identities = {}
    same = bool(ref and previous["catalog"] == ref["id"])
    state["catalog"] = ref.get("id", "")
    if ref:
        state["catalogs"][ref["id"]] = dict(revision=ref["revision"], hash=ref["hash"])
    # Revoke previously confirmed references even for unselected modes if the catalog dropped
    # them. A later reappearance, even with the same name and ID, must be checked explicitly.
    state["bindings"] = {
        k: v
        for k, v in previous["bindings"].items()
        if same
        and k in p["nodes"]
        and v["nodeId"] in remote
        and v["remote"] == digest(remote[v["nodeId"]])
    }
    owners = {v["nodeId"]: k for k, v in state["bindings"].items()}
    for mid in mids:
        mode = p["modes"][mid]
        view = books.for_mode(p, mid)
        for tag in egress.required(view):
            nid = mode["selected"].get(tag)
            require(nid and wire.identifier(nid), "缺少已生成的节点选择")
            if nid in result:
                continue
            item = p["nodes"][nid]
            kind = item["kind"]
            local = _source(p, nid, tag)
            if identities.setdefault(item["identity"], nid) != nid:
                issues.append("不同基础节点使用重复身份，请先核对节点库")
            old = previous["bindings"].get(nid)
            key = choices.get(nid)
            hint = "待选择"
            if not key and nid not in choices and old:
                prior = remote.get(old["nodeId"])
                if same and old["source"] == local and prior and old["remote"] == digest(prior):
                    key = old["nodeId"]
                    hint = "已确认"
                else:
                    hint = (
                        "清单来源变更"
                        if not same
                        else "工作台线路有变"
                        if old["source"] != local
                        else "清单缺少原线路"
                        if not prior
                        else "清单线路有变"
                    )
            if key:
                target = remote.get(key)
                if key in p["nodes"] or not target or target["kind"] != kind:
                    hint = "协议或编号不符"
                    key = ""
                elif claimed.setdefault(key, nid) != nid:
                    hint = "重复映射"
                    key = ""
                else:
                    if nid in choices:
                        hint = "本次选择"
                        prior = owners.get(key)
                        if prior and prior != nid:
                            if state["bindings"].get(prior, {}).get("nodeId") == key:
                                del state["bindings"][prior]
                            hint = "替换旧映射"
                    state["bindings"][nid] = dict(nodeId=key, source=local, remote=digest(target))
            result[nid] = Line(tag, egress.labels(view)[tag], item["alias"], kind, key or "", hint)
    require(choices.keys() <= result.keys(), "线路选择范围已改变")
    return result


class Session:
    """A short-lived preview. Fresh selections are never inferred from order, names or locations."""

    def __init__(self, draft, *, fork=False):
        self.store = Store(draft, fork=fork)
        _, saved, info = publish.current(draft.folder)
        self.project = books.upgrade(saved, draft.folder)
        require(info == draft.info and self.project == draft.saved, "已生成版本有变化，请重新打开")
        self.version = draft.base
        self.saved = draft
        self.project_id = self.store.state["projectId"]

        self.usage = {
            k: {m["selected"][t] for t in egress.required(books.for_mode(self.project, k))}
            for k, m in self.project["modes"].items()
            if not m.get("tun_of")
        }

    def alias(self, mid):
        return self.store.state["modes"].get(mid, {}).get("alias", "")

    def preview(self, mids, catalog=None, choices=None, aliases=None):
        choices = dict(choices or {})
        aliases = dict(aliases or {})
        previous = self.store.state
        state = deepcopy(previous)
        p = self.project
        modes = p["modes"]
        mids = tuple(sorted(mids))
        require(
            0 < len(mids) <= wire.MAX_MODES
            and len(set(mids)) == len(mids)
            and set(mids) <= modes.keys()
            and aliases.keys() <= set(mids),
            "请选择 1 至 128 个已生成组合",
        )
        sids = sorted({modes[k]["rule_set"] for k in mids})
        require(len(sids) <= wire.MAX_BOOKS, "所选组合引用了超过 64 套规则")
        ref, remote = _catalog(catalog, previous["catalogs"])
        issues = []
        summaries = {}
        policies = []
        combos = []
        for sid in sids:
            book = p["rule_sets"][sid]
            group = [k for k in mids if modes[k]["rule_set"] == sid]
            impact = "、".join(modes[k]["name"] for k in group)
            view = books.view(p, sid)
            policy, errors = wire.project_policy(view)
            if not wire.public_name(book["name"], 48):
                issues.append(f"{impact}　请先核对规则集公开名称")
            for n, detail in errors:
                row = f"第 {n} 条" if n else "规则集"
                issues.append(f"{impact}　{row}　{detail}")
            if not policy:
                continue
            body = dict(id=sid, name=book["name"], policy=policy)
            old = previous["books"].get(sid)
            fresh = _rev(old, body)
            if old and old != fresh:
                missing = [
                    key for key, r in previous["modes"].items() if r["sid"] == sid and key not in mids
                ]
                if missing:
                    names = [modes[k]["name"] if k in modes else "已移除的历史组合" for k in missing]
                    issues.append(
                        f"{impact}　共享规则升级需同时选择已导出的依赖组合　" + "、".join(names)
                    )
            state["books"][sid] = fresh
            policies.append(dict(body, revision=fresh["revision"]))
        lines = _lines(p, mids, previous, state, ref, remote, choices, issues)
        missing = tuple(key for key, value in lines.items() if not value.selected)
        if not ref:
            issues.append("请先选择 PPM 无凭据线路清单")
        if missing:
            issues.append(f"缺少 {len(missing)} 条有效的线路映射，请逐条选择并确认")
        for mid in mids:
            m = modes[mid]
            sid = m["rule_set"]
            view = books.for_mode(p, mid)
            old = previous["modes"].get(mid)
            if old and old["sid"] != sid:
                issues.append(m["name"] + "　旧组合不能改属另一套规则，请复制为新组合再导出")
            if m.get("tun_of"):
                issues.append(m["name"] + "　请只选对应的普通组合，派生版共用其规则和线路")
            if mid in self.saved.info.get("deferred", {}):
                issues.append(m["name"] + "　TUN 版待核对，请先在组合详情处理")
            elif not self.saved.generated(mid):
                issues.append(m["name"] + "　有未发布草稿或来源不明，请先处理并生成")
            alias = aliases.get(mid, self.alias(mid))
            name = alias or m["name"]
            if not wire.public_name(name):
                issues.append(m["name"] + "　请指定不含链接、路径或可能私有内容的公开名称")
            rule = next((r for r in policies if r["id"] == sid), None)
            bindings = {}
            for tag in egress.required(view):
                line = lines[m["selected"][tag]]
                if line.selected:
                    bindings[tag] = dict(nodeId=line.selected, kind=line.kind)
            record = dict(
                name=name,
                rule=p["rule_sets"][sid]["name"],
                savedRevision=p["rule_sets"][sid]["revision"],
                ruleRevision=rule["revision"] if rule else None,
                default=egress.labels(view, True)[view["default"]],
                revision=None,
            )
            summaries[mid] = record
            if rule and len(bindings) == len(egress.required(view)):
                body = dict(
                    id=mid, name=name, ruleSetId=sid, ruleSetRevision=rule["revision"], bindings=bindings
                )
                # The receiving ID may be the same after an explicitly reviewed line replacement.
                # Keep the change in the local revision key without exporting any identity material.
                scope = {t: state["bindings"][m["selected"][t]] for t in bindings}
                fresh = _rev(old, [body, ref.get("id"), scope], sid=sid, alias=alias)
                state["modes"][mid] = fresh
                combos.append(dict(body, revision=fresh["revision"]))
                record["revision"] = fresh["revision"]
        blob = b""
        if not issues:
            doc = dict(
                format="ppm-offline-plan",
                version=1,
                projectId=self.project_id,
                ruleSets=policies,
                combinations=combos,
            )
            try:
                raw = (packed(doc) + "\n").encode("utf-8")
                require(wire.validate(raw) == doc, wire.BAD)
                _visible(doc, p)
                blob = raw
            except Refused as exc:
                issues.append(str(exc))
        return Preview(
            mids, catalog, choices, aliases, summaries, lines, missing, tuple(issues), blob, state
        )

    def export(self, plan, dest, *, confirmed=False):
        require(
            confirmed is True and plan.blob and plan.catalog is not None and not plan.issues,
            "请核对完整预览并明确确认后另存",
        )
        self.store.guard(plan.catalog, self.store.start)
        _, active, info = publish.current(self.saved.folder)
        require(
            self.saved.info == info
            and books.upgrade(active, self.saved.folder) == self.project
            and self.preview(plan.selected, plan.catalog, plan.choices, plan.aliases) == plan,
            "预览、来源或线路选择有变化，请重新核对",
        )
        loc = self.project["location"]
        self.store.deliver(
            plan.catalog, plan.blob, plan.state, dest, (self.saved.folder, loc["data"], loc["root"])
        )
        return plan.checksum
