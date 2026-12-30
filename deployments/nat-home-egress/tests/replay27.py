"""Compare the old and revised saves on the same synthetic input. No network or adapter."""

import hashlib
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import zipfile


def replay(archive, old):
    sys.path.insert(0, str(archive))
    import compose
    import editor
    import gui
    import policy
    import publish
    import sources
    import test_inbound23
    import test_modes
    import test_workbench
    import workbench_ui
    from common import Refused, atomic, file_json

    assert all(Path(m.__file__).parent == archive for m in (compose, editor, publish, gui, sources))
    f = test_workbench.Workbench()
    test_modes.Cases.setUp(f)
    try:
        f.add_nodes("3456")
        hy, hop = policy.presets(f.p)
        f.app["IndexId"] = "1"
        test_inbound23.switch(f, tun=False)
        publish.save(f.p, f.folder)
        f.copies = {}
        f.bind([f.vl, hy, hop])
        before = {k: p.read_bytes() for k, p in f.copies.items()}
        bindings = publish.managed(f.folder)
        original = publish.state(f.folder)
        d = editor.Draft(f.folder)
        assert not d.dirty
        live = test_inbound23.switch(f, tun=True)
        plan = d.plan()
        root = gui.tk.Tk()
        app = gui.App(root, f.folder, auto=False)
        try:
            root.update()
            ui = workbench_ui.Review(app, plan)
            root.update()
            selected = set(ui.included)
            assert not app.error
        finally:
            app.close()
        assert len(plan["changed"]) == len(plan["eligible"]) == len(selected) == (3 if old else 0)
        result = d.publish(plan, [hy] if old else [], True)
        directory, _, _ = publish.current(f.folder)
        changed = sum(
            any(i["tag"] == "tun" for i in file_json(p)["inbounds"])
            for p in (directory / "import").glob("*.json")
        )
        writes = sum(p.read_bytes() != before[k] for k, p in f.copies.items())
        assert changed == (3 if old else 0) and writes == int(old)
        if old:
            try:
                publish.apply(f.folder, hy, True, restore=True)
            except Refused as e:
                assert "防护基线变化" in str(e)
            else:
                raise AssertionError("old restore expected to reject the opposite baseline")
        else:
            assert not result["published"] and publish.state(f.folder) == original
            assert publish.managed(f.folder) == bindings
        f.app["TunModeItem"]["EnableIPv6Address"] = True
        settings = live["inbounds"][-1]["settings"]
        settings.update(gateway=[*settings["gateway"], "2001:db8::1/126"])
        settings["autoSystemRoutingTable"].append("2001:db8::/64")
        atomic(f.root / "guiConfigs/guiNConfig.json", f.app)
        atomic(sources.live_path(f.root), live)
        try:
            compose.generate(f.p)
            accepted = True
        except Refused as e:
            assert "IPv6" in str(e)
            accepted = False
        assert accepted == old
        print(
            archive.name,
            "planned",
            len(plan["changed"]),
            "eligible",
            len(plan["eligible"]),
            "checked",
            len(selected),
            "local-with-TUN",
            changed,
            "external-written",
            writes,
            "restore",
            "blocked" if old else "not-needed",
            "partial-v6-accepted",
            accepted,
            flush=True,
        )
    finally:
        f.doCleanups()


if __name__ == "__main__":
    assert sys.flags.isolated and not sys.flags.optimize and os.environ.get("P3_CORE")
    if len(sys.argv) == 3:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(sys.argv[1])
            folder = Path(tmp).resolve(strict=True) / path.stem
            with zipfile.ZipFile(path) as z:
                assert not z.testzip() and all(
                    (folder / n).resolve().is_relative_to(folder) for n in z.namelist()
                )
                z.extractall(folder)
            replay(folder, sys.argv[2] == "old")
    else:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from matrix19 import TRIALS

        for label in ("r8.2", "r8.3", "r8.4"):
            path = Path(__file__).resolve().parents[1] / "client" / "trials" / f"Workbench-{label}.zip"
            assert hashlib.sha256(path.read_bytes()).hexdigest() == TRIALS[path.name]
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-X",
                    "utf8",
                    __file__,
                    str(path),
                    "new" if label == "r8.4" else "old",
                ],
                check=True,
                timeout=120,
            )
