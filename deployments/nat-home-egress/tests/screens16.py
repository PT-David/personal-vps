"""Reproduce issue 16 with real Tk controls from a trusted, hash-checked trial ZIP.

Run each version separately on a new Xvfb display. No normal profile, Internet,
DNS request or Xray service. Only Xray -test is used during fixture creation.
"""

import argparse
import hashlib
import os
import subprocess
import sys
import tempfile
import zipfile
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

R5 = "9a31c983cd2109586498ff948acabc362fcd752f1b0eec41f971e4c5eae6c5dc"
NEWS = "news.example.org"


def private_examples(root):
    """One synthetic PRIVATE entry per geodat.proto list, only for -test."""
    data = root / "bin"
    data.mkdir()
    for filename, item in (
        # CIDR field 1 (address), field 2 (prefix)
        ("geoip.dat", b"\x0a\x04\x0a\x00\x00\x00\x10\x08"),
        # Domain field 1 (full), field 2 (value)
        ("geosite.dat", b"\x08\x03\x12\x10internal.invalid"),
    ):
        record = b"\x0a\x07PRIVATE\x12" + bytes([len(item)]) + item
        (data / filename).write_bytes(b"\x0a" + bytes([len(record)]) + record)


def fixture(t):
    import editor
    import policy
    import publish
    import test_modes
    from test_workbench import site

    test_modes.Cases.setUp(t)
    private_examples(t.root)
    t.add_nodes("56")
    t.av = t.vl
    (t.ah,) = policy.presets(t.p)
    t.p["modes"][t.ah]["name"] = "智能 HY2 跳跃"
    t.p["rules"] = [
        dict(site(policy.TARGETS["LC"], "LC"), remarks="莱卡云出口查询"),
        dict(site(policy.TARGETS["HOME"], "HOME"), remarks="家宽出口查询"),
        dict(
            enabled=True, ruleType=1, remarks="阻断 UDP 443", network="udp", port="443", outboundTag="block"
        ),
        dict(enabled=True, ruleType=1, remarks="局域网 IP", ip=["geoip:private"], outboundTag="direct"),
        dict(
            enabled=True, ruleType=1, remarks="局域网域名", domain=["geosite:private"], outboundTag="direct"
        ),
        dict(
            enabled=True, ruleType=1, remarks="其他流量", network="tcp,udp", port="1-65535", outboundTag="LC"
        ),
    ]
    assert policy.target_positions(t.p, {"socks"}) == {"LC": 1, "HOME": 2}
    publish.save(t.p, t.folder)
    d = t.fresh()
    d.rename_set("日常")
    pairs = []
    for letter, tag in (("A", "HOME"), ("B", "LC")):
        sid = d.add_set(letter + " 规则")
        p = deepcopy(d.p)
        p["default"] = "LC" if tag == "HOME" else "HOME"
        editor.edit_rule(p, dict(site("example.org", tag), remarks="示例网站"))
        mid = policy.put_mode(p, letter + " 智能 VLESS", p["modes"][t.av]["selected"])
        d.change(p)
        pairs.append((sid, mid))
    d.publish(d.plan({t.a, *(sid for sid, _ in pairs)}), [], True)
    t.copies = {}
    t.bind([t.av, t.ah, *(mid for _, mid in pairs)])
    assert len(publish.managed(t.folder)) == 4
    t.activate(t.av)
    # An unrelated saved draft gives the no-write assertion real content to cover.
    sid = d.add_set("跨区域协作的内部知识库与中文技术资料检索规则")
    p = deepcopy(d.p)
    editor.edit_rule(p, dict(site("example.org", "HOME"), remarks="示例网站与团队共享的中文技术资料中心"))
    longname = "跨区域协作与团队内部知识库检索的长名称演示（保留原名 · 第 1.2 版）"
    mid = policy.put_mode(p, longname, p["modes"][t.av]["selected"])
    d.change(p)
    assert (t.folder / "draft.json").is_file()
    return [(t.a, t.av), (t.a, t.ah), *pairs, (sid, mid)]


def snapshot(window, out, name):
    window.update()
    target = out / (name + ".png")
    subprocess.run(
        ["import", "-window", str(window.winfo_id()), "-strip", str(target)], check=True, timeout=10
    )
    raw = target.read_bytes()
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big")
    assert (width, height) == (window.winfo_width(), window.winfo_height())
    print(name, width, height, flush=True)


def run(t, options):
    import gui
    import policy
    from test_positions import find
    from test_workbench import snapshot as files

    daily, hop, a, b, long_label = fixture(t)
    baseline = files(t.root.parent)

    def after_close():
        assert files(t.root.parent) == baseline, "temporary fixture changed on close"
        print(
            "No writes during preview, comparison, expansion, help, return or close. Synthetic bindings and active data intact."
        )

    t.addCleanup(after_close)
    # All synthetic files are now set up. Capture only the user interface.
    root = gui.tk.Tk()
    scale = options.scale / 100
    root.tk.call("tk", "scaling", 96 * scale / 72)
    assert abs(float(root.tk.call("tk", "scaling")) - 96 * scale / 72) < 0.04
    with patch.object(gui.tk, "Tk", return_value=root):
        root, app, idle = t.open_gui()
    size = "1080x650" if options.wide else "900x580"
    root.geometry(("1120x740" if options.wide else "940x630") + "+24+20")
    root.focus_force()
    app.tabs.select(2)
    book = app.book
    book.choose(*daily)
    idle()
    assert app.draft.base and len(app.p["rules"]) == 6
    assert {r["status"] for r in app.scanned.values()} == {"bound"}
    in_memory = deepcopy((app.draft.project, app.draft.saved, app.draft.stacks))

    def intact():
        idle()
        assert files(t.root.parent) == baseline, "temporary fixture changed"
        assert (app.draft.project, app.draft.saved, app.draft.stacks) == in_memory
        assert app.draft.sid == t.a and book.mid == t.av

    def dialog(name):
        idle()
        w = root.grab_current()
        assert w and w.winfo_name() == name
        return w

    def click(w, key):
        control = find(w, key)
        assert control and control.winfo_viewable() and not control.instate(["disabled"]), key
        control.invoke()
        idle()

    def esc(w):
        w.focus_force()
        idle()
        w.event_generate("<Escape>")
        idle()
        assert not w.winfo_exists()

    def resize(w, dimensions=size):
        w.geometry(dimensions + "+32+32")
        idle()
        assert f"{w.winfo_width()}x{w.winfo_height()}" == dimensions

    def capture(w, name):
        w.focus_force()
        idle()
        snapshot(w, options.out, name)
        intact()

    book.query.set("出口查询")
    idle()
    assert book.tree.get_children() == tuple(app.p["rule_ids"][:2])
    capture(root, "filter")
    click(app.rules_page, "add")
    form = dialog("rule_edit")
    find(form, "name").insert(0, "新闻网站")
    find(form, "domains").insert("1.0", "full:" + NEWS)
    pos = find(form, "position")
    pos.delete(0, "end")
    pos.insert(0, "4")
    click(form, "preview_impact")
    preview = dialog("match")
    preview.target.set(NEWS)
    resize(preview)
    for net, key in (("tcp", "tcp"), ("udp", "udp")):
        preview.net.set(net)
        preview.port.set("443")
        preview.accept.invoke()
        idle()
        if hasattr(preview, "title_text"):
            assert [r.tag for _, _, r, _ in preview.reports[:2]] == (
                [None, "HOME"] if net == "tcp" else ["block", "block"]
            )
            assert preview.reports[1][2].number == (4 if net == "tcp" else 3)
            assert preview.badge.cget("text") == "尚未保存"
        capture(preview, key)
        if net == "tcp":
            click(preview, "match_faq")
            esc(dialog("faq_panel"))
            assert dialog("match") == preview
            assert (preview.target.get(), preview.port.get(), preview.net.get()) == (NEWS, "443", "tcp")
    esc(preview)
    assert dialog("rule_edit") == form
    assert pos.get() == "4" and find(form, "name").get() == "新闻网站"
    esc(form)
    assert book.query.get() == "出口查询"
    intact()
    # Reverse the uncertainty by previewing disablement of the exact HOME rule.
    second = app.p["rule_ids"][1]
    book.tree.selection_set(second)
    idle()
    click(app.rules_page, "disable")
    disable = dialog("confirm")
    click(disable, "preview_impact")
    reverse = dialog("match")
    reverse.target.set(policy.TARGETS["HOME"])
    reverse.accept.invoke()
    resize(reverse)
    if hasattr(reverse, "title_text"):
        from test_result_ui import labels as texts
        assert [r.tag for _, _, r, _ in reverse.reports[:2]] == ["HOME", None]
        assert "第 2 条已停用，不参与业务路由。" in texts(reverse.content)
    capture(reverse, "reverse")
    esc(reverse)
    esc(disable)
    assert book.tree.selection() == (second,)
    intact()
    click(app.rules_page, "compare")
    cmp = dialog("compare")
    resize(cmp)
    labels = {pair: label for label, pair in cmp.choices.items()}

    def compare(name, left, right, target, tags):
        cmp.left.set(labels[left])
        cmp.right.set(labels[right])
        cmp.target.set(target)
        cmp.run.invoke()
        idle()
        assert [x.tag for x in cmp.results] == tags
        capture(cmp, name)
        cmp.details.invoke()
        idle()
        intact()
        cmp.details.invoke()
        idle()

    compare("protocol", daily, hop, policy.TARGETS["HOME"], ["HOME", "HOME"])
    compare("ab", a, b, "example.org", ["HOME", "LC"])
    compare("same", a, a, "example.org", ["HOME", "HOME"])
    compare("unknown", daily, a, "example.org", [None, "HOME"])
    resize(cmp, "760x515")
    compare("narrow", long_label, b, "example.org", ["HOME", "LC"])
    esc(cmp)
    assert book.query.get() == "出口查询"
    intact()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--sha256", default=R5)
    parser.add_argument("--scale", type=int, choices=(100, 125, 150), default=100)
    parser.add_argument("--wide", action="store_true")
    options = parser.parse_args()
    if sys.flags.optimize or os.name != "posix" or not os.environ.get("DISPLAY"):
        parser.error("Use Python without -O on an isolated Xvfb display.")
    assert hashlib.sha256(options.archive.read_bytes()).hexdigest() == options.sha256
    core = Path(os.environ["P3_CORE"]).resolve(strict=True)
    version = subprocess.check_output([str(core), "version"], timeout=8)
    assert b"26.10.10" in version and b"701af60" in version
    options.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        trial = Path(tmp) / "trial"
        with zipfile.ZipFile(options.archive) as zip_file:
            assert zip_file.testzip() is None
            zip_file.extractall(trial)
        os.environ["P3_CORE"] = str(core)
        os.environ["LOCALAPPDATA"] = tmp
        sys.path.insert(0, str(trial))
        import test_workbench

        assert Path(test_workbench.__file__).resolve().parent == trial.resolve()
        test = test_workbench.Workbench()
        try:
            with (
                patch("socket.getaddrinfo", side_effect=AssertionError),
                patch("socket.socket.connect", side_effect=AssertionError),
            ):
                run(test, options)
        finally:
            verified = test.doCleanups()
            assert verified


if __name__ == "__main__":
    main()
