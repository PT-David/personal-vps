"""Create the independent Windows ZIP from a fixed, reviewable set of files."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from netlab import VERSION


ROOT = Path(__file__).resolve().parent
FILES = {
    "Start.cmd": "Start.cmd",
    "Quick.cmd": "Quick.cmd",
    "Self-Check.cmd": "Self-Check.cmd",
    "README.txt": "docs/Windows-README.txt",
    "docs/runtime.md": "docs/runtime.md",
    **{f"app/{name}": name for name in (
        "netlab-launch.cmd", "netlab.py", "https_probe.py", "probes.py", "profiles.py", "report.py", "storage.py",
        "windows_native.py", "windows_metrics.py", "local_check.py", "backup.py", "history.py", "data_menu.py", "windows_icmp.py",
        "terminal.py", "profile_ui.py", "session_ui.py", "diagnostics.py", "analysis_ui.py", "share_export.py", "run_context.py", "profile_delete.py", "environment_ui.py",
    )},
}


def build(destination):
    destination.mkdir(parents=True, exist_ok=True)
    archive = destination / f"VPS-NetLab-{VERSION}-windows-x64.zip"
    temporary = archive.with_suffix(".tmp")
    with ZipFile(temporary, "w") as package:
        for name, source in sorted(FILES.items()):
            content = (ROOT / source).read_bytes()
            if name.endswith((".cmd", ".txt")):
                content = content.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            info = ZipInfo(name, date_time=(2026, 12, 3, 0, 0, 0))
            info.external_attr = 0o100644 << 16
            package.writestr(info, content, compress_type=ZIP_DEFLATED, compresslevel=9)
    with ZipFile(temporary) as package:
        if package.namelist() != sorted(FILES) or package.testzip() is not None:
            raise ValueError("Package content or CRC verification failed")
    temporary.replace(archive)
    digest = sha256(archive.read_bytes()).hexdigest()
    (destination / "SHA256SUMS.txt").write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    return archive, digest


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    arguments = parser.parse_args()
    path, checksum = build(arguments.out)
    print(f"{checksum}  {path}")
