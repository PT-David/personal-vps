"""Issue 19, synthetic UI evidence from an explicitly pinned ZIP in a private Xvfb."""

import argparse
import hashlib
import io
import os
import subprocess
import sys
import tempfile
import zipfile
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch


def capture(out, trial):
    from screens61 import fixture, shot
    import gui
    import editor
    import egress
    import policy
    import test_sources19
    import test_verification19
    import verify_windows as verify
    from test_workbench import site, snapshot

    for module in (gui, test_sources19, test_verification19, verify):
        assert Path(module.__file__).resolve().parent == trial

    with fixture(test_verification19.Observations) as case:
        case.build(dual=True)
        case.simulate()
        old = snapshot(case.root.parent)
        root, app, idle, win = case.open()
        win.start_btn.invoke()
        idle()
        case.measured[case.jp] = ConnectionRefusedError()
        win.accept.invoke()
        idle()
        assert app.validation["outcome"] == "部分完成"
        assert app.validation["comparison"][case.jp] == verify.FAILED
        shot(win, out, "partial")
        win.rows.impact(case.jp)
        idle()
        detail = root.grab_current()
        assert "c.example.org" in detail.contents.get("1.0", "end")
        shot(detail, out, "japan")
        detail.destroy()
        case.measured[case.jp] = case.addresses[case.us]
        win.accept.invoke()
        idle()
        assert app.validation["outcome"] == "无法区分"
        shot(win, out, "same")
        case.measured = case.addresses.copy()
        case.measured["HOME"] = test_verification19.IPv4Address("203.0.113.25")
        win.accept.invoke()
        idle()
        assert app.validation["outcome"] == "不一致"
        shot(win, out, "dynamic")
        win.selection.set("TCP 备用")
        win.changed()
        idle()
        assert app.reference is None and win.accept.instate(["disabled"])
        shot(win, out, "mismatch")
        case.activate(case.av)
        win.local_btn.invoke()
        idle()
        case.measured = case.addresses.copy()
        win.start_btn.invoke()
        idle()
        win.accept.invoke()
        idle()
        assert app.validation["outcome"] == "通过" and app.reference.mid == case.av
        shot(win, out, "backup")
        case.activate(case.bv)
        win.selection.set(case.d.saved["modes"][case.bv]["name"])
        win.changed()
        idle()
        assert app.reference is None and len(win.tags) == 2
        win.start_btn.invoke()
        idle()
        win.accept.invoke()
        idle()
        assert app.validation["outcome"] == "通过" and app.reference.mid == case.bv
        shot(win, out, "pair")
        case.activate(case.ah)
        win.destroy()
        app.paint_home(case.ah)
        app.check.invoke()
        idle()
        app.mode_details()
        idle()
        shot(root.grab_current(), out, "routes")
        assert snapshot(case.root.parent) == old

    # The user's two-line trial can preview an explicit direct destination
    # without introducing a third proxy or making a direct IP check.
    with fixture(test_verification19.Observations) as case:
        d = case.build(dual=True)
        d.select(case.b)
        view = deepcopy(d.p)
        editor.edit_rule(view, dict(site("third.example.org", "direct"), remarks="第三个网站 · 本机直连"))
        d.change(view)
        plan = d.plan({case.b})
        assert plan["eligible"] == [case.bv]
        d.publish(plan, [case.bv], True)
        case.activate(case.bv)
        case.simulate()
        before = snapshot(case.root.parent)
        root, app, idle, panel = case.open(case.bv)
        assert set(panel.tags) == {"LC", "HOME"}
        panel.destroy()
        app.tabs.select(2)
        app.book.choose(case.b, case.bv)
        idle()
        app.book.match()
        idle()
        win = root.grab_current()
        win.port.set("443")
        win.net.set("tcp")
        for domain, tag in (
            ("example.org", "LC"),
            ("default.test", "HOME"),
            ("third.example.org", "direct"),
        ):
            win.target.set(domain)
            win.accept.invoke()
            idle()
            assert win.reports[0][2].tag == tag
        assert not case.asked and not case.sampled
        shot(win, out, "explicit-direct")
        assert snapshot(case.root.parent) == before

    with fixture(test_verification19.Observations) as case:
        case.build(shadow=True)
        case.simulate()
        old = snapshot(case.root.parent)
        root, app, idle, win = case.open()
        assert win.values["comparison"][case.jp].get() == verify.BLOCKED
        shot(win, out, "blocked")
        win.rule_btn.invoke()
        idle()
        shot(root.grab_current(), out, "priority")
        root.grab_current().destroy()
        assert snapshot(case.root.parent) == old

    with fixture(test_verification19.Observations) as case:
        preview, idle, _, before = case.japan_preview()
        assert "c.example.org" in preview.effect and "社交" in preview.deferred
        shot(preview, out, "japan-preview")
        preview.destroy()
        idle()
        assert snapshot(case.root.parent) == before

    with (
        fixture(test_sources19.Drift) as case,
        patch.object(verify, "listener", return_value=case.listener()),
    ):
        case.bandwidth()
        root, app, idle = case.open_gui()
        root.geometry("1020x675")
        app.paint_home(case.hy)
        app.check.invoke()
        idle()
        assert app.codes[case.hy] == "source"
        shot(root, out, "before")
        app.source_link.invoke()
        idle()
        diff = root.grab_current()
        assert "继承全局" in diff.detail.cget("text") and len(diff.table.get_children()) == 1
        shot(diff, out, "source")
        diff.accept.invoke()
        idle()
        shot(root.grab_current(), out, "refresh")
        root.grab_current().accept.invoke()
        idle()
        app.preview_scope(set(), True)
        idle()
        review = root.grab_current()
        assert review.included == {case.hy}
        shot(review, out, "one")
        review.accept.invoke()
        idle()
        case.activate(case.hy)
        app.paint_home(case.hy)
        app.check.invoke()
        idle()
        assert app.codes[case.hy] == "ready"
        shot(root, out, "after")

    with fixture(test_sources19.Drift) as case:
        view = deepcopy(case.d.p)
        for label in ("日常工作", "家庭影音", "移动设备", "会议备用", "开发工具", "出行", "学习"):
            for purpose in ("主用", "TCP 备用", "只用 VLESS"):
                policy.put_mode(
                    view, f"{label} · {purpose}", view["modes"][case.av]["selected"], rule_set=case.a
                )
        case.d.change(view)
        case.source(1, Port=33411)
        before = snapshot(case.root.parent)
        root, app, idle = case.open_gui()
        app.source_link.invoke()
        idle()
        root.grab_current().accept.invoke()
        idle()
        confirm = root.grab_current()
        confirm.contents.count("1.0", "end", "update", "ypixels")
        assert confirm.contents.bbox("end-1c") is None
        shot(confirm, out, "many-sources")
        confirm.contents.see("end-1c")
        idle()
        assert confirm.contents.bbox("end-1c") and confirm.reminder.winfo_viewable()
        shot(confirm, out, "many-end")
        confirm.destroy()
        assert snapshot(case.root.parent) == before

    with fixture(test_sources19.Drift) as case:
        unused, d = case.pending_removal()
        before = snapshot(case.root)
        root, app, idle = case.open_gui()
        app.primary.invoke()
        idle()
        scope = root.grab_current()
        table = next(
            w for f in scope.body.winfo_children() for w in f.winfo_children() if w.winfo_name() == "groups"
        )
        table.focus_force()
        table.focus(unused)
        idle()
        table.event_generate("<space>")
        idle()
        assert scope.chosen == {unused}
        shot(scope, out, "remove")
        scope.accept.invoke()
        idle()
        shot(root.grab_current(), out, "local")
        root.grab_current().accept.invoke()
        idle()
        reopened = editor.Draft(case.folder)
        assert reopened.pending() == (set(), True)
        assert unused not in reopened.saved["rule_sets"]
        assert "备用城市" in egress.labels(reopened.project).values()
        app.primary.invoke()
        idle()
        shot(root.grab_current(), out, "removed")
        assert before == snapshot(case.root)

    with fixture(test_sources19.Drift) as case:
        case.original_rules()
        root, app, idle = case.open_gui()
        app.book.choose(case.a, case.hy)
        previous = snapshot(case.root.parent)
        app.book.import_rules()
        idle()
        importer = app.book.importer
        assert importer.current_tag == "香港日常"
        importer.target.set(importer.exits["HOME"])
        importer.map_button.invoke()
        idle()
        shot(importer.dialog, out, "mapping")
        importer.accept.invoke()
        idle()
        shot(root.grab_current(), out, "replace")
        assert previous == snapshot(case.root.parent)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    assert not sys.flags.optimize and sys.flags.isolated
    raw = args.archive.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == args.sha256
    core = Path(os.environ["P3_CORE"]).resolve(strict=True)
    version = subprocess.check_output([str(core), "version"], timeout=8)
    assert b"26.10.10" in version and b"701af60" in version
    print("ZIP", args.sha256, flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        trial = Path(tmp).resolve() / "trial"
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            assert z.testzip() is None and len(z.namelist()) == len(set(z.namelist()))
            for path in z.namelist():
                assert (trial / path).resolve().is_relative_to(trial)
            z.extractall(trial)
        os.environ["P3_CORE"] = str(core)
        os.environ["LOCALAPPDATA"] = tmp
        sys.path[:0] = [str(trial), str(Path(__file__).resolve().parent)]
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError),
            patch("socket.socket.connect", side_effect=AssertionError),
        ):
            capture(args.out, trial)


if __name__ == "__main__":
    main()
