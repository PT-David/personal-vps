"""Replay #22 against the actual r8 and candidate ZIPs. No installed client is read.

From client/, set P3_CORE to the verified Xray 26.10.10 binary. Use a new
display on Linux. Windows runs only on an isolated GitHub Actions runner.
"""

import hashlib
import os
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

CLIENT = Path(__file__).resolve().parents[1] / "client"


def replay(path, label):
    sys.path.insert(0, str(path))
    import nodes
    import sources
    import test_sources19
    from common import Refused, atomic
    from test_workbench import snapshot

    for module in (nodes, sources, test_sources19):
        assert Path(module.__file__).resolve().parent == path
    fx = test_sources19.Drift()
    try:
        fx.setUp()
        fx.add_fixture()
        fx.app["CoreTypeItem"] = [dict(ConfigType=7, CoreType=2)]
        atomic(fx.root / "guiConfigs/guiNConfig.json", fx.app)
        _, app, idle = fx.open_gui()
        initial = sources.profiles(fx.root, ["7"])["7"]
        assert initial["ConfigVersion"] == 4 and initial["ConfigType"] == 7
        projected = nodes.from_profile(initial, fx.app)

        def run(core, expected):
            # Only the synthetic nullable column changes, before the picker reads it.
            with closing(sqlite3.connect(sources.database(fx.root))) as db:
                db.execute("UPDATE ProfileItem SET CoreType=? WHERE IndexId='7'", (core,))
                db.commit()
            assert sources.profiles(fx.root, ["7"])["7"] == dict(initial, CoreType=core)
            protected = snapshot(fx.root)
            before = snapshot(fx.folder)
            app.node_picker()
            picker = app.extra_picker
            picker.tree.selection_set("7")
            picker.assign_group("HOME")
            with patch.object(app, "commit", wraps=app.commit) as commit:
                if expected:
                    picker.accept.invoke()
                    idle()
                    (new,) = [item for item in app.p["nodes"].values() if item["source"] == "7"]
                    assert new["outbound"] == projected and new["exit"] == "HOME"
                else:
                    try:
                        picker.done()
                    except Refused as exc:
                        assert "TransportExtra" in str(exc) and "核对节点核心" in str(exc)
                    else:
                        raise AssertionError("r8 must reproduce the reported rejection")
                    picker.dialog.destroy()
                    idle()
                    assert before == snapshot(fx.folder)
                assert commit.call_count == expected
            assert protected == snapshot(fx.root)
            print(
                "replay22",
                label,
                "explicit" if core else "NULL",
                "draft commits",
                expected,
                "all synthetic client files and bound copies unchanged",
                flush=True,
            )

        run(None, int(label != "r8"))
        if label == "r8":
            run(2, 1)
    finally:
        assert fx.doCleanups()


def main():
    assert not sys.flags.optimize and sys.flags.isolated
    core = Path(os.environ["P3_CORE"]).resolve(strict=True)
    if os.name == "nt":
        assert os.environ.get("GITHUB_ACTIONS") == "true"
        assert core.is_relative_to(Path(os.environ["RUNNER_TEMP"]).resolve(strict=True))
    if len(sys.argv) == 3:
        replay(Path(sys.argv[1]).resolve(strict=True), sys.argv[2])
        return
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import matrix19

    for label in ("r8", "r8.1", "r8.2"):
        archive = CLIENT / "trials" / f"Workbench-{label}.zip"
        assert hashlib.sha256(archive.read_bytes()).hexdigest() == matrix19.TRIALS[archive.name]
        with tempfile.TemporaryDirectory() as tmp:
            with zipfile.ZipFile(archive) as z:
                assert z.testzip() is None
                z.extractall(tmp)
            subprocess.run(
                [sys.executable, "-I", "-B", "-X", "utf8", __file__, tmp, label],
                check=True,
                timeout=110,
            )


if __name__ == "__main__":
    main()
