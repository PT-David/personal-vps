"""Render synthetic issue 13 examples in a private Xvfb session."""

from copy import deepcopy
from examples_r4 import snap
import os
import test_workbench
import editor
import impact_ui
import compare_ui


def main():
    t = test_workbench.Workbench()
    try:
        t.setUp()
        t.pair()
        root, app, idle = t.open_gui()
        root.geometry("940x630")
        app.tabs.select(2)
        app.book.choose(t.a, t.av)
        idle()
        dialog = compare_ui.show(app.book)
        opts = {v: k for k, v in dialog.choices.items()}
        dialog.left.set(opts[t.a, t.av])
        dialog.right.set(opts[t.b, t.bv])
        dialog.target.set("example.org")
        dialog.run.invoke()
        idle()
        snap(dialog, "compare", "s2")
        dialog.right.set(opts[t.a, t.ah])
        idle()
        snap(dialog, "hopping", "s2")
        dialog.destroy()
        p = deepcopy(app.p)
        for i, name in enumerate(("办公", "文档", "课程", "音乐", "游戏")):
            editor.edit_rule(
                p, dict(test_workbench.site(f"site{i}.example.org", "LC"), remarks=name), index=i
            )
        app.commit(p, "")
        app.tabs.select(2)
        app.book.query.set("办公")
        idle()
        snap(root, "rules", "s2")
        after = deepcopy(p)
        key = editor.edit_rule(
            after, dict(test_workbench.site("news.example.org", "HOME"), remarks="新闻"), index=3
        )
        w = impact_ui.show(app.book, before=p, after=after, focus_id=key)
        w.target.set("news.example.org")
        w.accept.invoke()
        idle()
        snap(w, "insert", "s2")
        w.destroy()
        editor.edit_rule(
            p, dict(enabled=True, remarks="内网", ip=["geoip:private"], outboundTag="direct"), index=0
        )
        app.commit(p, "")
        idle()
        w = impact_ui.show(app.book)
        w.target.set("example.org")
        w.accept.invoke()
        idle()
        snap(w, "unknown", "s2")
    finally:
        t.doCleanups()


if __name__ == "__main__":
    assert os.name == "posix" and os.environ.get("P3_CORE")
    main()
