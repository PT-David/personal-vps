"""Exercise the shipped Tk widgets through input events on disposable data only."""

import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
import tkinter as tk
import uuid
import zlib
from contextlib import closing
from copy import deepcopy
from pathlib import Path

import official


def demo_rules():
    rows = [
        ("限制 UDP", "block", dict(network="udp", port="22340")),
        ("内部网络", "direct", dict(ip=["192.0.2.0/24"], port="53")),
        ("常用网站", "proxy", dict(domain=["full:docs.example"])),
        ("常用网站", "A2 家宽", dict(domain=["domain:media.example"])),
        (
            "限定应用",
            "proxy",
            dict(
                domain=["full:work.example"],
                ip=["192.0.2.10"],
                process=["demo.exe"],
                network="tcp",
                port="8000-8010",
                inboundTag=["socks"],
                protocol=["tls"],
                ruleType=1,
            ),
        ),
        ("旧例外", "direct", dict(domain=["full:retired.example"])),
        ("测试-直连", "direct", dict(domain=["full:a.example"])),
        ("测试-代理", "proxy", dict(domain=["full:b.example"])),
        ("测试-直连1", "direct", dict(domain=["full:c.example"])),
        ("其余流量", "proxy", dict(network="tcp,udp", port="1-65535")),
    ]
    return [
        dict(id="row" + str(i), remarks=name, enabled=i != 6, outboundTag=tag, **fields)
        for i, (name, tag, fields) in enumerate(rows, 1)
    ]


def prepare_synthetic(root):
    """Called before first launch. Custom slots model v2rayN's manual import destination."""
    assert not (root / "guiConfigs").exists()
    port, first = official.fixtures(root, 0, "1", demo_rules())
    files = [first]
    with closing(sqlite3.connect(root / "guiConfigs/guiNDB.db")) as db:
        for i in range(1, 7):
            note = "莱卡云+%23#" if i % 2 else "家宽"
            db.execute("UPDATE ProfileItem SET Remarks=? WHERE IndexId=?", (f"A{i} {note}", str(i)))
        db.execute("UPDATE ProfileItem SET Password=Password||? WHERE ConfigType=7", ("+/&:%3A?#@=",))
        from http.client import HTTPS_PORT

        db.execute("UPDATE ProfileItem SET Port=? WHERE IndexId='3'", (HTTPS_PORT,))
        if os.name == "nt":
            # Remove the matrix placeholder BEFORE first start. The UI alone adds the three custom profiles.
            db.execute("DELETE FROM ProfileItem WHERE IndexId='7'")
            db.commit()
            return port, []
        db.execute("UPDATE ProfileItem SET Remarks=? WHERE IndexId='7'", ("智能 VLESS",))
        for j, label in enumerate(("智能 HY2", "智能 HY2-hop"), 8):
            filename = str(uuid.uuid4()) + ".json"
            files.append(first.with_name(filename))
            official.insert(
                db,
                "ProfileItem",
                dict(
                    IndexId=str(j),
                    ConfigType=2,
                    CoreType=2,
                    ConfigVersion=4,
                    Address=filename,
                    Port=0,
                    Subid="",
                    Remarks=label,
                    DisplayLog=1,
                ),
            )
        db.commit()
    return port, files


def snapshot(root):
    import sources

    with sources.reader(root) as db:

        def rows(query):
            return [dict(r) for r in db.execute(query)]

        routing = rows("SELECT * FROM RoutingItem ORDER BY Id")
        regular = rows("SELECT * FROM ProfileItem WHERE ConfigType IN (5,7) ORDER BY IndexId")
        assert len(regular) == 6 and len(routing) >= 2
    return (routing, regular, sources.live_path(root).read_bytes(), sources.app_settings(root)["IndexId"])


def print_window(win, path, flags):
    """Print just this synthetic Tk client area. Never read the desktop or other apps."""
    import ctypes as c
    from ctypes import wintypes as w

    u, g = c.windll.user32, c.windll.gdi32
    u.GetAncestor.restype = u.GetDC.restype = g.CreateCompatibleDC.restype = g.CreateDIBSection.restype = (
        g.SelectObject.restype
    ) = c.c_void_p
    hwnd = w.HWND(u.GetAncestor(w.HWND(win.winfo_id()), 2))
    rect = w.RECT()
    assert u.GetClientRect(hwnd, c.byref(rect))
    width, height = rect.right, rect.bottom
    assert 100 < width < 2400 and 80 < height < 1800
    dc = w.HDC(u.GetDC(hwnd))
    mem = w.HDC(g.CreateCompatibleDC(dc))
    info = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, width * height * 4, 0, 0, 0, 0)
    bits = c.c_void_p()
    bitmap = c.c_void_p(g.CreateDIBSection(dc, info, 0, c.byref(bits), None, 0))
    assert mem and bitmap
    old = c.c_void_p(g.SelectObject(mem, bitmap))
    try:
        if not u.PrintWindow(hwnd, mem, flags):
            return False
        g.GdiFlush()
        raw = c.string_at(bits, width * height * 4)
    finally:
        g.SelectObject(mem, old)
        g.DeleteObject(bitmap)
        g.DeleteDC(mem)
        u.ReleaseDC(hwnd, dc)
    rgb = bytearray(width * height * 3)
    for i in range(3):
        rgb[i::3] = raw[2 - i :: 4]
    if len(set(rgb)) <= 20:
        return False

    def chunk(label, content):
        return (
            struct.pack(">I", len(content))
            + label
            + content
            + struct.pack(">I", zlib.crc32(label + content))
        )

    stride = 3 * width
    pixels = b"".join(b"\x00" + rgb[q : q + stride] for q in range(0, len(rgb), stride))
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(pixels, 9))
        + chunk(b"IEND", b"")
    )

    return True


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def find(parent, name):
    options = [w for w in descendants(parent) if w.winfo_name() == name and w.winfo_viewable()]
    assert len(options) == 1, (parent.winfo_name(), name, len(options))
    return options[0]


class Driver:
    def __init__(self, folder, evidence):
        self.folder, self.evidence = folder, evidence
        self.clicks = []
        self.start()

    def start(self):
        import gui

        self.root = tk.Tk()
        self.app = gui.App(self.root, self.folder)
        self.root.update()
        self.root.focus_force()
        self.wait(lambda: self.app.stage != 1 or self.modal("error"))
        self.ensure()

    def reopen(self):
        self.app.close()
        self.start()

    def scope(self):
        return self.root.grab_current() or self.app.tabs.nametowidget(self.app.tabs.select())

    def modal(self, key):
        return self.scope().winfo_name() == key

    def wait(self, until=lambda: True):
        deadline = time.monotonic() + 55
        while True:
            self.root.update()
            if not self.app.busy and until():
                return
            if time.monotonic() > deadline:
                raise AssertionError(("UI wait", self.app.stage, self.scope().winfo_name()))
            time.sleep(0.02)

    def ensure(self, fail=False):
        if self.modal("error") != fail:
            raise AssertionError(
                (
                    "UI unexpected",
                    self.clicks[-4:],
                    self.app.error if self.modal("error") else "expected failure",
                )
            )

    def snap(self, label):
        self.wait()
        assert self.evidence.is_dir()
        win = self.root.grab_current() or self.root
        win.lift()
        win.update()
        path = self.evidence / (label + ".png")
        if os.name == "nt":
            for attempt in range(8):
                win.lift()
                ready = time.monotonic() + 0.13
                self.wait(lambda: win.winfo_viewable() and time.monotonic() >= ready)
                if print_window(win, path, 3 if attempt % 2 == 0 else 1):
                    break
            else:
                raise AssertionError(("unable to capture nonempty test window", label))
        else:
            subprocess.run(["import", "-window", str(win.winfo_id()), str(path)], check=True, timeout=8)
        print("UI evidence", label, win.winfo_width(), win.winfo_height(), flush=True)

    def send(self, w, x, y, state=0, fail=False):
        assert w.winfo_viewable() and not w.instate(["disabled"]), w.winfo_name()
        for event in ("<Enter>", "<ButtonPress-1>", "<ButtonRelease-1>"):
            w.event_generate(
                event,
                x=x,
                y=y,
                time=2000 + len(self.clicks) * 900,
                state=state | (256 if "Release" in event else 0),
            )
        self.wait()
        self.ensure(fail)

    def click(self, key, fail=False):
        w = find(self.scope(), key)
        self.clicks.append(key)
        self.send(w, w.winfo_width() // 2, w.winfo_height() // 2, fail=fail)

    def tab(self, n):
        w = self.app.tabs
        for x in range(12, w.winfo_width(), 6):
            if w.index(f"@{x},12") == n:
                self.clicks.append("tab" + str(n))
                self.send(w, x, 12)
                assert w.index("current") == n
                return
        raise AssertionError("tab not found")

    def row(self, tree, key, state=0):
        tree.see(key)
        tree.focus_force()
        self.root.update()
        x, y, width, height = tree.bbox(key, "#1")
        self.clicks.append("row")
        self.send(tree, x + width // 2, y + height // 2, state)

    def select_all(self, tree):
        tree.focus_force()
        self.root.update()
        tree.event_generate("<Control-a>")
        self.wait()
        assert tree.selection() == tree.get_children() and tree.selection()

    def choose(self, key, index):
        box = find(self.scope(), key)
        assert not box.instate(["disabled"])
        box.current(index)
        box.event_generate("<<ComboboxSelected>>")
        self.clicks.extend((key, "option"))
        self.wait()
        self.ensure()

    def fill(self, key, value):
        entry = find(self.scope(), key)
        entry.delete(0, "end")
        entry.insert(0, value)
        self.wait()
        self.ensure()

    def confirm(self, key="confirm", fail=False):
        assert self.modal(key), (self.scope().winfo_name(), key)
        self.click("ok", fail)

    def setup(self, root):
        assert self.app.stage == 2 and self.app.data().samefile(root)
        assert len(self.app.picker.tree.get_children()) == 6
        self.click("suggest")
        assert len(self.app.picker.groups) == 6
        self.snap("01-groups")
        self.click("next")
        assert self.app.stage == 3
        assert len(self.app.importer.rows) == 10 and self.app.importer.tree.selection() == ("3",), (
            self.app.importer.msg.get()
        )
        assert find(self.scope(), "next").instate(["disabled"])
        self.choose("dest", 1)
        self.click("map")
        self.snap("02-import")
        self.click("next")
        assert self.app.stage == 4 and len(self.app.suggested) == 3
        assert len(self.app.p["nodes"]) == 6 and len(self.app.p["rules"]) == 10 and not self.app.p["modes"]
        assert find(self.scope(), "next")["text"] == "创建3个智能节点"
        assert self.app.book.generate.instate(["disabled"])
        saved = deepcopy(self.app.p)
        self.first = deepcopy(saved)
        self.reopen()
        assert self.app.p == saved and self.app.stage == 4
        self.snap("03-presets")
        self.click("next")
        self.confirm("publish")
        assert (
            self.app.stage == 5
            and len(self.app.p["modes"]) == 3
            and self.app.primary["text"] == "保存并更新"
        )
        assert not self.app.draft.dirty and self.app.draft.base
        print(
            "UI startup",
            len(self.clicks),
            self.clicks,
            "incl dropdown open+choice, auto locate, draft restored 6/10/0",
            flush=True,
        )
        self.snap("04-import-guide")

    def bind(self, files, importer):
        import publish

        app = self.app
        paths = {}
        start = len(self.clicks)
        for j, mid in enumerate(app.modes.get_children()):
            if app.mode_id() != mid:
                self.row(app.modes, mid)
            key = "copy_path"
            assert find(self.scope(), key)["text"] == "复制导入路径"
            self.click(key)
            src = Path(self.root.clipboard_get())
            assert src.name == mid + ".json" and src.parent.name == "import"
            if importer:
                label = app.p["modes"][mid]["name"]
                # Keep Tk responsive while the external native modal is up.
                from concurrent.futures import ThreadPoolExecutor

                with ThreadPoolExecutor(max_workers=1) as pool:
                    job = pool.submit(importer, src, label)
                    self.wait(job.done)
                    job.result()

                # The official app first copies under a temporary alias and later saves
                # the final metadata asynchronously. Wait for the real UI's own refresh.
                def recognized():
                    matches = app.scanned.get(mid, {}).get("matches", [])
                    return len(matches) == 1 and matches[0]["Remarks"] == label

                self.wait(recognized)
                copies = publish.copies(self.folder, mid)
                assert len(copies) == 1 and copies[0]["Remarks"] == label
                path = app.data() / "guiConfigs" / copies[0]["Address"]
                assert path.read_bytes() == src.read_bytes()
                print("UI verified committed GUID copy, core, alias and bytes", j + 1, flush=True)
                self.root.lift()
                self.root.focus_force()
                self.wait()
            else:
                path = files[j]
                assert not path.exists()
                shutil.copyfile(src, path)
            paths[mid] = path
        self.wait(
            lambda: app.quick_bind.instate(["!disabled"])
            and all(v["status"] == "found" for v in app.scanned.values())
        )
        assert not publish.managed(self.folder) and not app.loaded
        self.click("bind")
        assert len(find(self.scope(), "bindings").selection()) == 3
        self.snap("05-bind")
        self.confirm("bind")
        assert set(publish.managed(self.folder)) == set(paths) and not app.loaded
        print(
            "UI import guidance",
            len(self.clicks) - start,
            "tool clicks; external import "
            + ("through official WPF dialogs" if importer else "simulated on Linux")
            + ", auto-detected and bound 3",
            flush=True,
        )
        return paths

    def first_failure(self):
        import editor
        import publish

        self.app.close()
        self.folder = self.folder.parent / "失败后重开"
        editor.Draft(self.folder).change(self.first)
        self.start()
        self.tab(2)
        self.row(self.app.book.tree, self.app.p["rule_ids"][2])
        self.click("edit")
        self.click("advanced")
        self.fill("inboundTag", "missing-inbound")
        self.confirm("rule_edit")
        self.tab(0)
        assert self.app.stage == 4
        self.click("next", fail=True)
        assert "入站不存在" in self.app.error
        self.confirm("error")
        failed = deepcopy(self.app.p)
        assert not publish.state(self.folder)["active"] and len(failed["modes"]) == 3
        self.reopen()
        assert self.app.p == failed and self.app.stage == 5 and self.app.draft.dirty
        self.click("rules")
        self.row(self.app.book.tree, self.app.p["rule_ids"][2])
        self.click("edit")
        self.click("advanced")
        self.fill("inboundTag", "socks")
        self.confirm("rule_edit")
        self.click("save")
        self.confirm("publish")
        assert self.app.draft.base and len(self.app.p["modes"]) == 3 and len(self.app.p["rules"]) == 10
        assert not publish.managed(self.folder)
        print(
            "UI failed first generation retained 6/10/3 across restart; corrected one rule and generated without reimport",
            flush=True,
        )

    def exercise_rules(self):
        import editor

        app = self.app
        self.click("rules")
        before = deepcopy(app.p)
        ids = before["rule_ids"]
        tree = app.book.tree
        for n in range(3):
            self.choose("mode", n)
            mode = app.p["modes"][app.book.mid]
            assert len(tree.get_children()) == 10
            for key, row in zip(ids, before["rules"], strict=True):
                line = tree.item(key, "values")
                tag = row["outboundTag"]
                assert line[4] == editor.EXITS[tag]
                if not row["enabled"]:
                    assert line[5] == "已停用"
                elif tag in ("direct", "block"):
                    assert line[5] == line[4]
                else:
                    item = before["nodes"][mode["selected"][tag]]
                    assert item["alias"] in line[5] and editor.KINDS[item["kind"]] in line[5]
                assert line[6] == "v2rayN"
        assert before == app.p and not app.draft.dirty
        self.row(tree, ids[3])
        assert "A2 家宽" in app.book.detail.get()
        self.snap("06-rules")
        self.click("match")
        self.fill("domain", "media.example")
        self.fill("port", "8080")
        self.confirm("match")
        match = self.scope()
        assert match.title_label.winfo_viewable() and match.title_label.cget("text") == "预计走家宽"
        assert any(
            "第 4 条「常用网站」先命中" in str(w.cget("text"))
            for w in descendants(match.content)
            if w.winfo_class() in ("Label", "TLabel") and w.winfo_viewable()
        )
        self.click("details")
        assert match.expanded and any(
            "第 4 条" in str(w.cget("text")) and "家宽出口" in str(w.cget("text"))
            for w in descendants(match.more)
            if w.winfo_class() in ("Label", "TLabel") and w.winfo_viewable()
        )
        self.click("cancel")
        self.row(tree, ids[2])
        self.row(tree, ids[4], 4)
        assert tree.selection() == (ids[2], ids[4])
        self.row(tree, ids[4])
        self.row(tree, ids[6], 1)
        assert tree.selection() == tuple(ids[4:7]), (
            self.scope().winfo_name(),
            [ids.index(i) for i in tree.selection()],
        )
        self.row(tree, ids[4])
        self.click("edit")
        self.click("advanced")
        assert find(self.scope(), "process").get() == "demo.exe"
        self.click("json")
        assert "demo.exe" in find(self.scope(), "data").get("1.0", "end-1c")
        self.confirm("raw_rule")
        self.confirm("rule_edit")
        assert app.p == before
        self.fill("query", "测试-")
        assert tree.get_children() == tuple(ids[6:9])
        self.select_all(tree)
        self.snap("07-filter")
        self.click("disable")
        self.confirm()
        assert not any(r["enabled"] for r in app.p["rules"][6:9])
        assert tree.selection() == tuple(ids[6:9])
        self.click("enable")
        self.confirm()
        assert app.p["rules"] == before["rules"]
        self.click("undo")
        self.click("undo")
        assert app.p == before
        self.choose("dest", 1)
        self.confirm()
        assert {r["outboundTag"] for r in app.p["rules"][6:9]} == {"HOME"}
        assert app.p["rules"][:6] == before["rules"][:6] and app.p["rules"][9] == before["rules"][9]
        self.click("undo")
        self.row(tree, ids[8])
        self.click("top")
        self.confirm()
        assert app.p["rule_ids"] == ids[:6] + [ids[8], ids[6], ids[7], ids[9]]
        self.click("undo")
        self.click("more_rules")
        self.click("clear_rows")
        self.confirm()
        assert app.p["rule_ids"] == ids[:6] + ids[9:]
        self.click("undo")
        assert app.p == before
        self.select_all(tree)
        self.click("delete")
        self.snap("08-confirm")
        self.confirm()
        assert app.p["rules"] == before["rules"][:6] + before["rules"][9:]
        assert app.p["rule_ids"] == ids[:6] + ids[9:]
        self.click("clear")
        print(
            "UI 30/30 preview cells, offline match, advanced fields, Ctrl/Shift/Ctrl+A, filtered batch + undo, removed only rows 7-9",
            flush=True,
        )
        saved = deepcopy(app.p)
        self.reopen()
        assert self.app.p == saved and self.app.draft.dirty
        self.click("rules")
        self.click("undo")
        assert self.app.p == before
        self.fill("query", "测试-")
        self.select_all(self.app.book.tree)
        self.click("delete")
        self.confirm()
        self.click("clear")
        assert self.app.p == saved

    def publish(self, paths):
        import publish

        first = {k: p.read_bytes() for k, p in paths.items()}
        start = len(self.clicks)
        self.click("save")
        assert self.modal("publish")
        assert all(find(self.scope(), "changes").item(k, "values")[0] == "✓" for k in paths)
        self.snap("09-publish")
        self.confirm("publish")
        app = self.app
        assert len(self.clicks) == start + 2 and not app.draft.dirty and not app.loaded
        assert all(v["status"] == "bound" for v in app.scanned.values())
        second = {k: p.read_bytes() for k, p in paths.items()}
        assert all(second[k] != first[k] for k in first)
        assert all(
            (self.folder / "backups" / (record["backup"] + ".json")).read_bytes() == first[k]
            for k, record in publish.managed(self.folder).items()
        )
        self.snap("10-reload")
        print("UI 2 clicks: preflight, review, backup and update all 3. No activation assumed", flush=True)
        self.tab(3)
        self.choose("mode", 0)
        mid = app.mode_choices[app.pick.get()]
        self.click("restore")
        self.confirm()
        assert paths[mid].read_bytes() == first[mid] and app.scanned[mid]["status"] == "outdated"
        assert all(paths[k].read_bytes() == second[k] for k in paths if k != mid)
        self.click("primary")
        assert not self.scope().included
        self.row(self.scope().changes, mid)
        self.confirm("publish")
        assert all(paths[k].read_bytes() == second[k] for k in paths)
        version = publish.state(self.folder)
        self.click("rules")
        self.row(app.book.tree, app.p["rule_ids"][2])
        self.click("edit")
        self.click("advanced")
        self.fill("inboundTag", "missing-inbound")
        self.confirm("rule_edit")
        self.click("save", fail=True)
        assert "入站不存在" in app.error and publish.state(self.folder) == version
        self.confirm("error")
        invalid = deepcopy(app.p)
        self.reopen()
        assert self.app.p == invalid and self.app.draft.dirty
        self.click("rules")
        self.click("undo")
        assert not self.app.draft.dirty
        self.row(self.app.book.tree, self.app.p["rule_ids"][2])
        self.click("disable")
        self.confirm()
        self.click("save")
        assert self.modal("publish")
        # External drift AFTER the preview in a disposable, non-active GUID file.
        middle = list(paths)[1]
        paths[middle].write_bytes(b"{}")
        with_drift = {k: p.read_bytes() for k, p in paths.items()}
        self.confirm("publish", fail=True)
        assert "外部" in self.app.error
        self.confirm("error")
        assert publish.state(self.folder) == version and with_drift == {
            k: p.read_bytes() for k, p in paths.items()
        }
        self.tab(2)
        self.click("save", fail=True)
        self.confirm("error")
        assert publish.state(self.folder) == version and with_drift == {
            k: p.read_bytes() for k, p in paths.items()
        }
        paths[middle].write_bytes(second[middle])
        self.click("undo")
        assert not self.app.draft.dirty
        print(
            "UI single rollback + reapply; failure retained draft across restart; drift at and after preflight blocked, 0 overwrites",
            flush=True,
        )

    def links(self, root, links):
        import nodes
        import sources

        app = self.app
        self.tab(1)
        native = sources.profiles(root, ["1", "3", "5"])
        settings = sources.app_settings(root)
        original = deepcopy(app.p)
        tree = app.library
        self.select_all(tree)
        assert len(tree.selection()) == 6
        self.click("delete")
        assert self.modal("confirm") and len(tree.selection()) == 6
        self.click("cancel")
        assert app.p == original
        if not links:
            return
        self.click("add")
        for value in (
            "",
            links[1][0] + "\n" + links[3][0],
            "https://subscription.example/",
            "wrong-link",
            links[1][0].split("#")[0] + "&unknown=not-allowed",
        ):
            self.root.clipboard_clear()
            if value:
                self.root.clipboard_append(value)
            self.click("paste", fail=True)
            assert app.p == original
            self.confirm("error")
        self.click("cancel")
        for i, pair in links.items():
            raw = native[str(i)]
            ob = nodes.from_profile(raw, settings)
            nid = next(k for k, v in app.p["nodes"].items() if v["source"] == str(i))
            for j, value in enumerate(pair):
                for action in ("add", "replace"):
                    if action == "replace":
                        self.row(tree, nid)
                    self.click(action)
                    self.root.clipboard_clear()
                    self.root.clipboard_append(value)
                    self.click("paste")
                    assert self.modal("paste_preview")
                    if action == "add":
                        assert find(self.scope(), "alias").get().startswith(raw["Remarks"])
                        assert find(self.scope(), "group").get() == "莱卡云出口"
                    else:
                        assert any(
                            "关联将解除" in w.cget("text")
                            for w in descendants(self.scope())
                            if w.winfo_class() == "TLabel"
                        )
                    if i == 5 and j == 0 and action == "add":
                        self.snap("11-clipboard")
                    self.root.clipboard_clear()  # Later clipboard changes must not affect this confirmation.
                    self.confirm("paste_preview")
                    added = set(app.p["nodes"]) - set(original["nodes"])
                    assert len(added) == (1 if action == "add" else 0)
                    key = next(iter(added)) if added else nid
                    item = app.p["nodes"][key]
                    assert (
                        item["outbound"] == ob and not item["source"] and app.p["modes"] == original["modes"]
                    )
                    assert item["kind"] == {1: "VLESS", 3: "HY2", 5: "HY2-hop"}[i]
                    if action == "replace":
                        check = app.draft.plan(shared=True)
                        assert key in check["node_refs"]
                        assert not check["changed"] and check["eligible"] == []
                    self.click("undo")
                    assert app.p == original
                print(
                    "UI verified link",
                    i,
                    ("standard", "internal")[j],
                    "add+replace, native fields, source detached, stable ID + modes, Xray",
                    flush=True,
                )
        self.row(tree, nid)
        self.click("replace")
        self.row(app.extra_picker.tree, "5")
        self.confirm("pick")
        if self.modal("confirm"):
            self.confirm()
        assert app.p == original and app.p["nodes"][nid]["source"] == "5"
        print(
            "UI rejected empty, multiple, subscription, unknown and malformed. Same-source selection retained association",
            flush=True,
        )


def drive(root, files, links, evidence, importer=None):
    evidence.mkdir(exist_ok=True)
    assert all(p.parent == root / "guiConfigs" and not p.exists() for p in files)
    before = snapshot(root)
    driver = Driver(root.parent / "工具 空白库", evidence)
    try:
        driver.setup(root)
        paths = driver.bind(files, importer)
        if importer:
            driver.click("check")
            assert len(driver.app.loaded) == 3 and set(driver.app.loaded.values()) == {"未匹配"}
            assert driver.app.report["steps"]["主 mixed 与进程归属"] == "通过"
            print(
                "UI ordinary profile remains active, checked 3 imported profiles: none falsely marked loaded",
                flush=True,
            )
        driver.exercise_rules()
        driver.publish(paths)
        driver.links(root, links)
        driver.first_failure()
        after = snapshot(root)
        assert all(a == b for a, b in zip(before, after, strict=True)), [
            a == b for a, b in zip(before, after, strict=True)
        ]
        print(
            "UI unchanged: all original routing rows, all 6 normal profile rows, active selection and runtime bytes",
            flush=True,
        )
    finally:
        driver.app.close()


if __name__ == "__main__":
    assert os.name != "nt"  # Windows runs via interaction.py and an isolated upstream copy.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))
    with tempfile.TemporaryDirectory() as d:
        root = Path(d) / "v2rayN"
        root.mkdir()
        os.environ["LOCALAPPDATA"] = d
        (root / "v2rayN.exe").touch()
        core = root / "bin/xray/xray.exe"
        core.parent.mkdir(parents=True)
        core.symlink_to(os.environ["P3_CORE"])
        port, files = prepare_synthetic(root)
        (root / "binConfigs").mkdir()
        official.write(
            root / "binConfigs/config.json",
            dict(
                inbounds=[
                    dict(
                        protocol="mixed",
                        listen="127.0.0.1",
                        port=port,
                        tag="socks",
                        settings=dict(udp=True),
                        sniffing=dict(enabled=True, destOverride=["http", "tls"], routeOnly=False),
                    )
                ],
                log=dict(loglevel="warning"),
            ),
        )
        drive(root, files, {}, Path(os.getenv("P3_SHOTS", d)))
