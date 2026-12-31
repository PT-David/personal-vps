"""One explicitly chosen new TUN file; preview and publish never mutate the open draft in place."""

from copy import deepcopy
from pathlib import Path

import books
import native_tun
import policy
from common import digest, require


def related(project, parent):
    return next((k for k, m in project["modes"].items() if m.get("tun_of") == parent), None)


def check_source(folder, parent):
    """No write, syntax subprocess, public request or attempt to start a client."""
    import single_core
    import publish
    import sources
    import verify_windows

    directory, project, manifest = publish.current(folder)
    require(parent in project["modes"], "请先生成并绑定普通版")
    publish.bound_file(folder, parent)
    loc = project["location"]
    companion = native_tun.verify_build(loc)
    app = sources.app_settings(Path(loc["data"]))
    require(app["TunModeItem"]["EnableTun"] is False, "请先在 v2rayN 返回普通版、关闭 TUN 并重载")
    system = native_tun.families()
    native_tun.compatible(native_tun.for_kind(app, True), system)
    require(not system.competing, "发现其他隧道或重复网卡，请先核对来源")
    require(system.device is False, "仍见原生 TUN 网卡或状态不明，请先返回普通版并检查恢复")
    cfg = publish.anchors(directory, manifest)[parent]
    require(not native_tun.kind(cfg), "这条组合已含原生 TUN。请从独立的普通版增加")
    native_tun.compatible_mixed(app, cfg["inbounds"])
    seen = verify_windows.running(folder, parent)
    if not related(project, parent):  # An existing pair is already guarded in running().
        single_core.require_instance(loc, cfg, seen)
    return digest([directory.name, manifest, app, seen, companion, vars(system)])


def creation(prior, project, folder):
    added = [mid for mid, m in project["modes"].items() if "tun_of" in m and mid not in prior["modes"]]
    for mid in prior["modes"].keys() & project["modes"].keys():
        require(
            prior["modes"][mid].get("tun_of") == project["modes"][mid].get("tun_of"),
            "不能把旧组合改成另一种入口或更换普通版来源",
        )
    if not added:
        return None, None
    require(len(added) == 1, "请一次只增加一个 TUN 版")
    child = added[0]
    base = books.upgrade(prior, folder)
    base["modes"][child] = project["modes"][child]
    require(base == project, "首次增加 TUN 版只能新增这一份，请先另行处理同套规则的草稿")
    return child, project["modes"][child]["tun_of"]


def prepare(draft, parent):
    """Return a private candidate. Closing this preview leaves both disk and UI as they were."""
    d = deepcopy(draft)
    d._check()
    require(d.generated(parent), "请先处理此组合的草稿并生成普通版")
    p = d.project
    original = p["modes"][parent]
    require(not original.get("tun_of") and not related(p, parent), "已有 TUN 版，请直接核对现有组合")
    require(
        not d.pending()[1] and original["rule_set"] not in d.pending()[0],
        "请先保存或撤销共用规则集与节点库的改动。其他规则集的草稿可以保留",
    )
    sid = original["rule_set"]
    name = "TUN · " + original["name"][:58].rstrip()
    names = {m["name"].casefold() for m in p["modes"].values()}
    for n in range(2, len(names) + 3):
        if name.casefold() not in names:
            break
        suffix = f" ({n})"
        name = "TUN · " + original["name"][: 58 - len(suffix)] + suffix
    child = policy.put_mode(p, name, original["selected"], rule_set=sid)
    p["modes"][child]["tun_of"] = parent
    books.check(p)
    plan = d.plan({sid}, False)
    require(plan["addition"] == child and plan["changed"] == [child], "预览范围改变，停止增加")
    return d, plan

# Stored codes deliberately contain no exception text or machine paths.
REASONS = {
    "ipv6": "IPv6 覆盖范围改变",
    "mtu": "TUN 的 MTU 已改变",
    "entry": "原生入口或保护来源改变",
    "settings": "普通入口、地址族或原生保护未通过核对",
    "build": "未核实配套的原生程序版本",
    "dns": "自定义 DNS 模板无法核对",
}
REVIEW = "请先更新并重载对应普通版，关闭 TUN。在此 TUN 版的「组合详情」点「重新核对」，确认后再单独更新副本。"


def hold_notice(row):
    return REASONS[row["reason"]] + "。原文件、绑定和恢复点保留，未同步。" + REVIEW


def recheck(draft, child):
    """This is a local-only operation, never an implicit side effect of ordinary Save."""
    draft._check()
    entry = draft.saved["modes"].get(child, {})
    parent = entry.get("tun_of")
    require(parent and not draft.warning, "请选择已有普通版关联的 TUN 版")
    require(not draft.mode_dirty(child) and not draft.mode_dirty(parent)
            and not draft.pending()[1], "请先保存或撤销共用规则、组合及节点库改动")
    return draft.plan(set(), False, rebuild=child)
