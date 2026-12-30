"""Worker for measure26. No user paths in output, no live client, only the synthetic Tk window."""

from contextlib import closing
from copy import deepcopy
import json
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import struct
import sys
import time
import tkinter as tk
from tkinter import ttk
from unittest.mock import patch
import zlib


def compare(left, right):
    def read(p):
        data = p.read_bytes()
        w, h = struct.unpack(">II", data[16:24])
        pos = data.index(b"IDAT")
        size = int.from_bytes(data[pos - 4 : pos], "big")
        rows = zlib.decompress(data[pos + 4 : pos + 4 + size])
        assert len(rows) == (3 * w + 1) * h and not any(rows[:: 3 * w + 1])
        return w, h, rows

    w, h, a = read(left)
    x, y, b = read(right)
    assert (x, y) == (w, h)
    if a == b:
        return 0
    return sum(
        a[i : i + 3] != b[i : i + 3]
        for row in range(0, len(a), 3 * w + 1)
        for i in range(row + 1, row + 3 * w + 1, 3)
    )


def seed(tmp):
    import policy
    import publish
    import sources
    import test_modes
    import test_workbench

    f = test_workbench.Workbench()
    test_modes.Cases.setUp(f)
    patch.stopall()  # Exercise the real version probe, including ProductVersion on Windows.
    try:
        f.add_nodes("3456")
        p = f.p
        policy.presets(p)
        for i, tag in enumerate(("HOME", "LC", "block")):
            p["rules"].append(
                dict(
                    enabled=True,
                    remarks="测试网站 " + str(i),
                    outboundTag=tag,
                    domain=["full:site" + str(i) + ".example"],
                )
            )
        assert [len(p[k]) for k in ("nodes", "modes", "rules")] == [6, 3, 6]
        data = tmp / "合成 样例"
        shutil.copytree(f.root, data)
        f.root, f.folder, f.copies = data, tmp / "project", {}
        f.path = data / "guiConfigs" / f.path.name
        p["location"].update(root=str(data), data=str(data))
        if os.name == "nt":
            shutil.copyfile(Path(test_modes.CORE).parents[2] / "v2rayN.exe", data / "v2rayN.exe")
        sources.check_version(p["location"])
        publish.save(p, f.folder)
        f.bind(list(p["modes"]))
    finally:
        f.doCleanups()


def settle(test=lambda: True):
    end = time.monotonic() + 55
    while True:
        root.update()
        assert not app.error, app.error
        if not app.busy and test():
            return
        assert time.monotonic() < end, "incomplete synthetic task"
        time.sleep(0.002)


def shot(page, win=None):
    import desktop

    win = win or root
    win.lift()
    settle()
    assert win.winfo_viewable()
    if os.name == "nt":
        path = out / (key + "-" + page + ".png")
        for attempt in range(8):
            until = time.monotonic() + 0.15
            settle(lambda: time.monotonic() >= until)
            if desktop.print_window(win, path, 1 if attempt % 2 else 3):
                break
        else:
            raise AssertionError("empty client area")
    controls = []
    for w in desktop.descendants(win):
        if not w.winfo_viewable() or w.winfo_toplevel() != win:
            continue
        x, y = w.winfo_rootx(), w.winfo_rooty()
        width, height = w.winfo_width(), w.winfo_height()
        kind = w.winfo_class()
        info = [kind, w.winfo_name(), x - win.winfo_rootx(), y - win.winfo_rooty(), width, height]
        if isinstance(w, (ttk.Button, ttk.Combobox, ttk.Entry, ttk.Treeview, ttk.Checkbutton, ttk.Notebook)):
            probes = [(1, 1), (width // 2, height // 2), (width - 2, height - 2)]
            hits = [w.winfo_containing(x + u, y + v) == w for u, v in probes]
            info.extend([sorted(w.state()), hits])
            if isinstance(w, ttk.Button):
                info.extend(
                    [str(w.cget("text")), bool(w.cget("command")), bool(getattr(w, "_hint_text", ""))]
                )
        controls.append(info)
    results["controls"][page] = controls


def measure(name, action, ready=lambda: True):
    # Include queued event dispatch, longest heartbeat gap and final redraw, even on synchronous paths.
    gaps = []
    token = None
    prev = start = time.perf_counter()

    def pulse():
        nonlocal prev, token
        now = time.perf_counter()
        gaps.append(now - prev)
        prev = now
        token = root.after(8, pulse)

    token = root.after(0, pulse)
    action()
    settle(ready)
    end = time.perf_counter()
    root.after_cancel(token)
    if name:
        results["ms"].setdefault(name, []).append(
            [round(1000 * (end - start), 3), round(1000 * max(end - prev, *gaps), 3)]
        )


def send(w, x, y):
    global serial
    serial += 1000
    for seq in ("<ButtonPress-1>", "<ButtonRelease-1>"):
        w.event_generate(seq, x=x, y=y, time=serial, state=256 if "Release" in seq else 0)


def tab_points():
    found = [[] for _ in range(4)]
    for x in range(2, app.tabs.winfo_width(), 2):
        try:
            found[app.tabs.index("@%d,15" % x)].append(x)
        except tk.TclError:
            break
    return [xs[len(xs) // 2] for xs in found]


def tab(i, name=None):
    fresh = []
    display = app.archive.display

    def record(plan):
        display(plan)
        fresh.append(True)

    page = [app.home, app.lib, app.rules_page, app.advanced][i]
    with patch.object(app.archive, "display", record):
        measure(
            name, lambda: send(app.tabs, points[i], 15), lambda: page.winfo_viewable() and (i != 3 or fresh)
        )
    assert app.tabs.index("current") == i
    assert [len(t.get_children()) for t in (app.modes, app.library, app.book.tree)] == [3, 6, 6]


def pictures():
    assert app.more.instate(["disabled"]) and not app.primary.instate(["disabled"])
    shot("home")
    app.edit_mode.focus_force()
    settle()
    assert app.edit_mode.instate(["focus"])
    shot("focus")
    w = app.check
    w.event_generate("<Enter>", x=12, y=12)
    settle(lambda: w.instate(["active"]) and w._root()._hints.popup is not None)
    shot("hover")
    w.event_generate("<ButtonPress-1>", x=12, y=12)
    settle()
    assert w.instate(["pressed"])
    shot("pressed")
    w.event_generate("<Leave>", x=-4, y=-4, state=256)
    w.event_generate("<ButtonRelease-1>", x=-4, y=-4)
    w.event_generate("<Leave>", x=-4, y=-4)
    settle()
    assert not app.report and not w.instate(["pressed"])
    for i, label in [(1, "nodes"), (2, "rules"), (3, "settings")]:
        tab(i)
        shot(label)
    tab(1)
    w = app.add_nodes
    assert w.winfo_viewable() and not w.instate(["disabled"])
    w.event_generate("<Enter>", x=5, y=5)
    send(w, 5, 5)
    settle()
    pick = app.extra_picker
    assert len(pick.tree.get_children()) == 6 and pick.accept.instate(["disabled"])
    shot("add", pick.dialog)
    pick.dialog.destroy()
    w.event_generate("<Leave>", x=-1, y=-1)
    settle()
    tab(0)


def exercise(full):
    for j in range(-2, count):
        for i in (1, 2, 0):
            tab(i, ("home", "library", "rules")[i] if j >= 0 else None)
    if full:
        for j in range(-2, count):
            tab(3, "settings" if j >= 0 else None)
            tab(0)
            measure("refresh" if j >= 0 else None, app.refresh)
        tab(2)
        for j in range(-2, count):
            for word in ("测", "测试", "测试网", "测试网站", "测试网站 1", ""):
                measure("filter" if j >= 0 else None, lambda: app.book.query.set(word))
                assert len(app.book.tree.get_children()) == (1 if word.endswith("1") else 3 if word else 6)
        tab(0)
    for kind in ("row", "long"):
        if kind == "long":
            # Deliberately long, valid names in a disposable project.
            app.draft.rename_set("日常网络规则" * 8)
            data = deepcopy(app.p)
            for i, m in enumerate(data["modes"].values()):
                m["name"] = "智能 " + str(i) + " · " + "长名称示例" * 10
            app.commit(data, "")
            settle()
            if full:
                shot("long")
        rows = app.modes.get_children()
        for j in range(-6, count):
            k = rows[(j + 1) % 3]
            x, y, _, h = app.modes.bbox(k)
            measure(kind if j >= 0 else None, lambda: send(app.modes, x + 45, y + h // 2))
            assert app.mode_id() == k and app.chosen_field.value == app.p["modes"][k]["name"]


def io_run():
    import editor
    import publish
    import sources
    import test_modes
    from common import packed
    from unittest.mock import patch

    extra = dict(
        test_modes.profile(4),
        IndexId="7",
        Remarks="合成新增",
        TransportExtra=packed(dict(GrpcMode="multi", XhttpMode="auto")),
        Port=14370,
    )
    with closing(sqlite3.connect(sources.database(app.data()))) as db:
        db.execute(
            "INSERT INTO ProfileItem VALUES (" + ",".join("?" * len(extra)) + ")", tuple(extra.values())
        )
        db.commit()

    # Add and undo the same synthetic profile. Each variant starts with a clean project.
    def delay(original):
        def slow(*a, **kw):
            time.sleep(0.24)
            return original(*a, **kw)

        return slow

    for j in range(-1, count + 3):
        slow = j >= count

        def label(name):
            return None if j < 0 else ("slow-" if slow else "") + name

        print("IO pass", j, flush=True)
        app.tabs.select(1)
        settle()
        with patch.object(
            sources, "check_version", delay(sources.check_version) if slow else sources.check_version
        ):
            with patch.object(sources, "profiles", delay(sources.profiles) if slow else sources.profiles):
                measure(label("picker"), app.node_picker)
            picker = app.extra_picker
            picker.tree.selection_set("7")
            picker.assign_group("HOME")
            settle()
            measure(label("add"), picker.done)
            assert len(app.p["nodes"]) == 7
            (nid,) = [k for k, n in app.p["nodes"].items() if n["source"] == "7"]
            measure(label("synchronize"), lambda: app.refresh_nodes([(nid, "7")]))
            assert "未改变" in app.status.get()
        app.draft.undo()
        app.refresh()
        app.tabs.select(0)
        settle()
        app.draft.rename_set("日常" + str(j))
        app.refresh()
        settle()
        # Includes the real write, reload, post-publication archive and scan.
        plans = []
        with patch.object(app, "review", plans.append):
            measure(label("preview"), lambda: app.preview_scope({app.draft.sid}, False))
        plan, = plans
        with patch.object(publish, "scan", delay(publish.scan) if slow else publish.scan):
            measure(label("save"), lambda: app.write_plan(plan, []))
            assert not app.draft.dirty and app.draft.base == publish.state(app.folder)["active"]
            measure(label("inspect"), app.diagnose_here)
            assert app.report["steps"]["程序与核心版本"] == "通过"
        app.draft = editor.Draft(app.folder)
        app.clear_loading()
        app.report = {}
        app.refresh()
        settle()


def worker():
    global tmp, out, key, name, count, root, app, results, points, serial
    tmp, out = map(Path, sys.argv[1:3])
    name, mode = sys.argv[3:5]
    scale, count = map(int, sys.argv[5:7])
    serial, key = 10000, f"{name}-{scale}"
    sys.path[:0] = [str(tmp / name), str(Path(__file__).resolve().parent)]
    if mode == "seed":
        seed(tmp)
        return
    import gui

    folder = tmp / "project"
    if mode != "cold":
        target = tmp / (mode + key)
        shutil.copytree(folder, target)
        folder = target
    root = tk.Tk()
    root.tk.call("tk", "scaling", scale * 96 / 7200)
    app = gui.App(root, folder, auto=False)
    root.geometry("1120x752+0+0")
    root.focus_force()
    settle()
    assert app.stage == 5 and len(app.modes.get_children()) == 3
    if mode == "cold":
        (tmp / "ready").write_text(str(time.perf_counter()), encoding="ascii")
        app.close()
        return
    if os.environ.get("GITHUB_ACTIONS") == "true":
        root.event_generate("<Motion>", x=2, y=2, warp=True)
        settle()
    points = tab_points()
    env = dict(
        os=platform.system(),
        version=platform.version(),
        python=platform.python_version(),
        tk=root.tk.call("info", "patchlevel"),
        scaling=root.tk.call("tk", "scaling"),
        dpi=root.winfo_fpixels("1i"),
        theme=ttk.Style(root).theme_use(),
        actual_font=str(root.tk.call("font", "actual", "TkDefaultFont")),
        size=[root.winfo_width(), root.winfo_height()],
        tab_hits=points,
    )
    if os.name == "nt":
        import ctypes

        env["win_dpi"] = ctypes.windll.user32.GetDpiForWindow(root.winfo_id())
    dest = out / (key + ".json")
    results = dict(environment=env, ms={}, controls={})
    if mode == "io":
        results = json.loads(dest.read_text(encoding="utf8"))
        import sources

        db = sources.database(app.data())
        before = db.read_bytes()
        try:
            io_run()
        finally:
            db.write_bytes(before)
    else:
        full = name in ("old", "new")
        if full:
            pictures()
        if mode != "shots":
            exercise(full)
    app.close()
    dest.write_text(json.dumps(results, ensure_ascii=False, indent=1) + "\n", encoding="utf8")


if __name__ == "__main__":
    worker()
