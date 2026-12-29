"""Exercise the pinned Windows app using only a newly created throw-away fixture."""

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from time import sleep
from urllib.parse import parse_qsl, unquote, urlsplit

import desktop
import official


@contextmanager
def native_sample(tmp):
    """Retry only the disposable WPF directory cleanup after its process has exited."""
    sample = tempfile.TemporaryDirectory(dir=tmp)
    try:
        yield Path(sample.name)
    finally:
        # Windows can briefly retain the executable's image mapping even after
        # the WPF process tree has exited. A persistent lock must still fail CI.
        for attempt in range(7):
            try:
                sample.cleanup()
                break
            except PermissionError as exc:
                if getattr(exc, "winerror", None) != 32 or attempt == 6:
                    raise
                sleep(0.1 * (2**attempt))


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
            assert unquote(u.fragment).startswith(f"A{i} ")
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
        stderr=subprocess.PIPE,
        timeout=48,
    )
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

    # Prepare exact duplicate sample identities before first use, in separate portable roots.
    # Only a native launch can tell us the actual Xray outbound for each special-character profile.
    from http.client import HTTPS_PORT

    import nodes
    import sources

    native = {}
    for index in (3, 5):
        with native_sample(tmp) as space:
            sample = space / "原生 样例"
            shutil.copytree(root, sample)
            settings = sources.app_settings(sample)
            settings["IndexId"] = str(index)
            settings["Inbound"][0]["LocalPort"] = other = official.free()
            official.write(sample / "guiConfigs/guiNConfig.json", settings)
            native[index] = official.run(sample, other, lambda live, pid: None)["outbounds"][0]

    def run(live, pid):
        native[1] = live["outbounds"][0]
        links = copy_links(tmp, pid)
        loc = sources.location(root, root)
        assert len(links) == 3
        for index, pair in links.items():
            for value in pair:
                official.verify_outbound(
                    native[index], nodes.from_text(value, sources.app_settings(root), root, location=loc)
                )
            print("confirmed real clipboard and matching native Xray fields", index, flush=True)
        parsed = urlsplit(links[3][0])
        assert parsed.port in (None, HTTPS_PORT)
        missing = parsed._replace(netloc=parsed.netloc.removesuffix(":" + str(HTTPS_PORT))).geturl()
        official.verify_outbound(native[3], nodes.from_text(missing, sources.app_settings(root), root, location=loc))
        print("confirmed fixed HY2 default port in URI without explicit port", flush=True)
        desktop.drive(root, files, links, tmp / "evidence", lambda src, label: import_file(pid, src, label))

    official.run(root, port, run)


if __name__ == "__main__":
    main()
