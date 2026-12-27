"""Exercise the pinned Windows app using only a newly created throw-away fixture."""

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

import desktop
import official


def prepare(tmp):
    original = Path(os.environ["P3_CORE"]).resolve().parents[2]
    assert original.is_relative_to(tmp) and not (original / "guiConfigs/guiNDB.db").exists()
    root = Path(tempfile.mkdtemp(dir=tmp)) / "v2rayN 测试"
    shutil.copytree(original, root, ignore=shutil.ignore_patterns("guiConfigs", "binConfigs"))
    port, files = desktop.prepare_synthetic(root)
    return root, port, files


def copy_links(tmp, app_id):
    tests = Path(__file__).resolve().parent
    links = {}
    with tempfile.TemporaryDirectory(dir=tmp) as d:
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        result = subprocess.run(
            [
                str(shell),
                "-NoProfile",
                "-STA",
                "-NonInteractive",
                "-File",
                str(tests / "clipboard.ps1"),
                "-AppId",
                str(app_id),
                "-ResultDir",
                d,
            ],
            capture_output=True,
            timeout=90,
        )
        for line in result.stdout.decode(errors="replace").splitlines():
            if line.startswith("probe "):
                print(line, flush=True)
        if result.returncode:
            # Keep raw clipboard, role labels, and exception values out of CI logs.
            import re

            error = result.stderr.decode(errors="replace")
            print(
                "probe menu failure",
                re.findall(r"clipboard\.ps1:(\d+)", error),
                re.findall(r"\w+Exception", error)[:3],
                flush=True,
            )
            raise AssertionError("official clipboard interaction incomplete")
        for i in (1, 3, 5):
            standard, inner = [
                (Path(d) / f"{k}-{i}.txt").read_text(encoding="utf8").strip()
                for k in ("standard", "internal")
            ]
            u = urlsplit(standard)
            assert u.scheme in ("vless", "hy2", "hysteria2")
            assert unquote(u.fragment).startswith(f"Fixture{i} ")
            v = urlsplit(inner)
            assert v.scheme == "v2rayn"
            encoded = v.path[1:]
            obj = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
            assert obj["Remarks"] == unquote(u.fragment) and obj["Password"] == unquote(u.username)
            q = dict(parse_qsl(u.query, keep_blank_values=True))
            print(
                "confirmed official clipboard encoding",
                i,
                "standard mask",
                bool(q.get("fm")),
                "internal mask",
                bool(obj.get("Finalmask")),
                "pin carried",
                bool(q.get("pinSHA256")),
                flush=True,
            )
            links[i] = (standard, inner)
    return links


def import_file(app_id, src, label):
    assert os.environ.get("GITHUB_ACTIONS") == "true" and os.name == "nt"
    assert src.resolve().is_relative_to(Path(os.environ["RUNNER_TEMP"]).resolve())
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run(
        [
            str(shell),
            "-NoProfile",
            "-STA",
            "-NonInteractive",
            "-File",
            str(Path(__file__).with_name("custom.ps1")),
            "-AppId",
            str(app_id),
            "-ImportFile",
            str(src),
            "-Label",
            label,
        ],
        capture_output=True,
        timeout=75,
    )
    for line in result.stdout.decode(errors="replace").splitlines():
        if line.startswith("probe import:"):
            print(line, flush=True)
    if result.returncode:
        import re

        error = result.stderr.decode(errors="replace")
        print(
            "probe import failure",
            re.findall(r"custom\.ps1:(\d+)", error),
            re.findall(r"\w+Exception", error)[:3],
            flush=True,
        )
        raise AssertionError("official custom configuration import incomplete")


def main():
    assert os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true"
    tmp = Path(os.environ["RUNNER_TEMP"]).resolve()
    sys.path.insert(0, str(tmp / "中文 双出口 P3D"))
    root, port, files = prepare(tmp)

    def run(live, pid):
        links = copy_links(tmp, pid)
        assert len(links) == 3
        desktop.drive(root, files, links, tmp / "evidence", lambda src, label: import_file(pid, src, label))

    official.run(root, port, run)


if __name__ == "__main__":
    main()
