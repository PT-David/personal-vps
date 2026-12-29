"""#22. Official Windows editor, SQLite NULL, real Xray outbound and the shipped Tk picker.

No credentials or network endpoints in logs or screenshots. Windows runs only on fresh CI data.
"""

import gc
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from copy import deepcopy
from pathlib import Path

import desktop
import official


def save_synthetic(root, pid):
    import sources

    script = Path(__file__).resolve().with_name("clipboard.ps1")
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    subprocess.run(
        [
            str(shell),
            "-NoProfile",
            "-STA",
            "-NonInteractive",
            "-File",
            str(script),
            "-AppId",
            str(pid),
            "-Activate",
            "A3 HY2 inherited",
            "-SaveSyntheticHy2",
        ],
        timeout=60,
        check=True,
    )
    for _ in range(80):
        row = sources.profiles(root, ["3"])["3"]
        if row.get("Remarks") == "A3 HY2 saved":
            assert row["CoreType"] is None and row["ConfigVersion"] == 4
            return
        time.sleep(0.1)
    raise AssertionError("Edit not saved by WPF")


def exercise_picker(root, loc, folder, evidence, index, expected, label):
    import editor
    import nodes
    import sources
    import verification_ui
    from common import packed

    before = desktop.snapshot(root)
    settings = sources.app_settings(root)
    if not (folder / "draft.json").exists():
        draft = editor.Draft(folder)
        p = deepcopy(draft.p)
        p["location"] = loc
        for key, row in sources.profiles(root, ["1", "2"]).items():
            node = nodes.candidate(
                nodes.from_profile(row, settings),
                "LC" if key == "1" else "HOME",
                "示例线路 · VLESS " + key,
                key,
            )
            nodes.put(p, node, confirmed=True)
        draft.change(p)
    original = (folder / "draft.json").read_bytes()
    driver = desktop.Driver(folder, evidence)
    app = driver.app
    try:
        driver.tab(1)
        driver.click("add")
        picker = app.extra_picker
        picker.tree.selection_set(index)
        driver.wait()
        driver.click("home")
        assert picker.groups == {index: "HOME"}
        driver.click("ok", fail=bool(expected))
        if expected:
            assert expected in app.error
            assert original == (folder / "draft.json").read_bytes()
            assert picker.tree.selection() == (index,)
        else:
            assert "继承" in app.status.get() and "Xray" in app.status.get()
            assert not nodes.audit(app.draft.project)
            assert {v["source"] for v in app.p["nodes"].values()} == {"1", "2", "3"}
        report = packed(verification_ui.redacted(app))
        row = sources.profiles(root, [index])[index]
        assert "GrpcMode" in report and "XhttpMode" in report
        for key in ("Remarks", "Address", "Sni", "CertSha", "Password"):
            assert row[key] not in report
        assert desktop.snapshot(root) == before and sources.app_settings(root) == settings
        driver.snap(label)
    finally:
        app.close()
    del driver, app, picker
    gc.collect()


def main():
    assert os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true" and not sys.flags.optimize
    tmp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    original = Path(os.environ["P3_CORE"]).resolve(strict=True).parents[2]
    trial = (tmp / "中文 双出口 P3D").resolve(strict=True)
    assert trial.is_relative_to(tmp) and original.is_relative_to(tmp)
    assert not (original / "guiConfigs/guiNDB.db").exists()
    sys.path.insert(0, str(trial))
    import hy2_core
    import nodes
    import sources
    import verify_windows as verify
    from common import packed
    from test_workbench import site

    base = Path(tempfile.mkdtemp(dir=tmp))
    root = base / "仅合成 HY2"
    folder = base / "工作台草稿"
    evidence = tmp / "evidence22"
    evidence.mkdir(exist_ok=True)
    shutil.copytree(original, root, ignore=shutil.ignore_patterns("guiConfigs", "binConfigs"))
    port, _ = official.fixtures(root, 0, "3", [site("business.example.org", "proxy")])
    loc = sources.location(root, root)
    cfg = root / "guiConfigs/guiNConfig.json"
    with closing(sqlite3.connect(sources.database(root))) as db:
        for index, core, remark, extra in (
            ("3", None, "A3 HY2 inherited", dict(GrpcMode="multi", XhttpMode="auto")),
            ("4", 2, "A4 HY2 explicit", dict(GrpcMode="gun")),
            ("5", 24, "A5 HY2 other", dict(XhttpMode="auto")),
            ("6", None, "A6 HY2 default", {}),
        ):
            db.execute(
                "UPDATE ProfileItem SET CoreType=?, Remarks=?, TransportExtra=? WHERE IndexId=?",
                (core, remark, packed(extra), index),
            )
        db.commit()
    assert sources.profiles(root, ["3"])["3"]["CoreType"] is None

    def options(index, choices):
        settings = sources.app_settings(root)
        assert settings["SystemProxyItem"]["SysProxyType"] == 2 and not settings["TunModeItem"]["EnableTun"]
        settings.update(IndexId=index, CoreTypeItem=[dict(ConfigType=7, CoreType=x) for x in choices])
        if not choices:
            del settings["CoreTypeItem"]
        official.write(cfg, settings)

    def run(index, choices, basis, edit=False):
        options(index, choices)

        def observe(live, pid):
            settings = sources.app_settings(root)
            assert settings["IndexId"] == index == verify.observe(loc)["index"]
            row = sources.profiles(root, [index])[index]
            assert row["CoreType"] == (2 if index == "4" else None) and row["ConfigVersion"] == 4
            before = desktop.snapshot(root)
            if index == "3":
                transport = json.loads(row["TransportExtra"])
                assert all(
                    isinstance(transport.get(k), str) and transport[k] for k in ("GrpcMode", "XhttpMode")
                )
                if not edit:
                    assert row["Remarks"] == "A3 HY2 saved"
                    print(
                        "native22 official editor saved & reopened NULL, non-empty fields only",
                        sorted(k for k, v in transport.items() if v is not None),
                        sorted(k for k, v in json.loads(row["ProtoExtra"]).items() if v is not None),
                        flush=True,
                    )
            notes = []
            nodes.check_adapter(loc, [row])
            predicted = nodes.from_profile(row, settings, evidence=notes)
            assert len(notes) == 1 and notes[0].basis == basis and notes[0].core == "Xray"
            actual = live["outbounds"][0]
            official.verify_outbound(actual, predicted)
            stream = actual["streamSettings"]
            assert (
                stream["network"] == "hysteria"
                and stream["tlsSettings"]["pinnedPeerCertSha256"] == row["CertSha"]
            )
            assert not stream.get("grpcSettings") and not stream.get("xhttpSettings")
            assert desktop.snapshot(root) == before
            print(
                "native22 WPF Xray, core basis",
                basis,
                "pin + auth + mask + hysteria matched, no gRPC/XHTTP",
                flush=True,
            )
            if edit:
                save_synthetic(root, pid)

        official.run(root, port, observe)

    run("3", [2], hy2_core.INHERITED, edit=True)
    run("3", [2], hy2_core.INHERITED)
    exercise_picker(root, loc, folder, evidence, "3", "", "win-added")
    exercise_picker(root, loc, folder, evidence, "5", "sing-box", "win-other")
    run("4", [24], hy2_core.NODE)
    run("6", [], hy2_core.DEFAULT)
    run("3", [], hy2_core.DEFAULT)
    # Offline ambiguity fixture only. The WPF process is closed before writing the synthetic settings.
    options("3", [2, 24])
    exercise_picker(root, loc, folder, evidence, "6", "无法判断", "win-unknown")
    print(
        "native22 picker success, unsupported and ambiguous, no mutation to six synthetic sources or routes",
        flush=True,
    )


if __name__ == "__main__":
    main()
