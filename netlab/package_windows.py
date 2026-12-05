"""Create the independent Windows ZIP from a fixed, reviewable set of files."""
from argparse import ArgumentParser
from hashlib import sha256
import json
import os
import subprocess
import sys
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from version import VERSION


ROOT = Path(__file__).resolve().parent
FILES = {
    "Start.cmd": "Start.cmd",
    "Quick.cmd": "Quick.cmd",
    "Self-Check.cmd": "Self-Check.cmd",
    "README.txt": "docs/Windows-README.txt",
    "docs/runtime.md": "docs/runtime.md",
    "docs/dependencies.lock.json": "dependencies.lock.json",
    **{f"app/{name}": name for name in (
        "netlab-launch.cmd", "netlab.py", "https_probe.py", "probes.py", "profiles.py", "report.py", "storage.py",
        "windows_native.py", "windows_metrics.py", "local_check.py", "backup.py", "history.py", "data_menu.py", "windows_icmp.py",
        "terminal.py", "profile_ui.py", "session_ui.py", "diagnostics.py", "analysis_ui.py", "share_export.py",
        "run_context.py", "profile_delete.py", "environment_ui.py", "version.py",
        "quick_summary.py", "profile_service.py", "local_lock.py", "app_service.py", "web_server.py", "monitor.py", "gateway.py",
        "preferences.py", "service_activity.py", "data_usage.py", "monitor_analysis.py", "monitor_archive.py",
        "monitor_report.py", "report_names.py",
    )},
}


def dependency_lock():
    return json.loads((ROOT / "dependencies.lock.json").read_text(encoding="utf-8"))


def fetch_dependencies(wheels):
    wheels.mkdir(parents=True, exist_ok=True)
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as folder:
        requirements = Path(folder) / "requirements.txt"
        requirements.write_text("".join(f"{item['name']}=={item['version']} --hash=sha256:{item['sha256']}\n"
                                        for item in dependency_lock()), encoding="ascii")
        subprocess.run([sys.executable, "-m", "pip", "download", "--only-binary=:all:", "--no-deps",
                        "--require-hashes", "--platform", "win_amd64", "--implementation", "cp",
                        "--python-version", "3.10", "--abi", "cp310", "--dest", str(wheels),
                        "-r", str(requirements)], check=True)


def dependency_contents(wheels):
    for item in dependency_lock():
        wheel = wheels / item["wheel"]
        if not wheel.is_file() or sha256(wheel.read_bytes()).hexdigest() != item["sha256"]:
            raise ValueError(f"Missing or mismatched wheel {item['wheel']}; use the locked --fetch step.")
        with ZipFile(wheel) as archive:
            for name in archive.namelist():
                if name.endswith(("/", ".pyd", "/RECORD")):
                    continue
                path = PurePosixPath(name)
                if not path.parts or path.is_absolute() or ".." in path.parts or chr(92) in name:
                    raise ValueError(f"Unsafe path in {wheel.name}")
                yield name, archive.read(name)


def extract_dependencies(wheels, destination):
    for name, content in dependency_contents(wheels):
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


def build(destination, wheels=None):
    wheels = wheels or Path(os.environ.get("NETLAB_WHEEL_DIR", ROOT / "wheelhouse"))
    destination.mkdir(parents=True, exist_ok=True)
    archive = destination / f"VPS-NetLab-{VERSION}-windows-x64.zip"
    temporary = archive.with_suffix(".tmp")
    sources = {**FILES, **{f"app/web/{f.name}": f"web/{f.name}" for f in (ROOT / "web").iterdir()
                         if f.is_file() and f.suffix in {".html", ".css", ".js"}}}
    dependencies = {f"app/vendor/{name}": data for name, data in dependency_contents(wheels)}
    names = sorted((*sources, *dependencies))
    try:
        with ZipFile(temporary, "w") as package:
            for name in names:
                content = (ROOT / sources[name]).read_bytes() if name in sources else dependencies[name]
                if name in sources and name.endswith((".cmd", ".txt")):
                    content = content.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
                info = ZipInfo(name, date_time=(2026, 12, 3, 0, 0, 0))
                info.external_attr = 0o100644 << 16
                package.writestr(info, content, compress_type=ZIP_DEFLATED, compresslevel=9)
        with ZipFile(temporary) as package:
            if package.namelist() != names or package.testzip() is not None:
                raise ValueError("Package content or CRC verification failed")
        temporary.replace(archive)
    finally:
        temporary.unlink(missing_ok=True)
    digest = sha256(archive.read_bytes()).hexdigest()
    (destination / "SHA256SUMS.txt").write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    return archive, digest


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument("--wheels", type=Path, default=Path(os.environ.get("NETLAB_WHEEL_DIR", ROOT / "wheelhouse")))
    parser.add_argument("--fetch", action="store_true", help="fetch locked wheels at build time")
    parser.add_argument("--vendor-only", type=Path, help="extract dependencies for source verification")
    arguments = parser.parse_args()
    if arguments.fetch:
        fetch_dependencies(arguments.wheels)
    if arguments.vendor_only:
        extract_dependencies(arguments.wheels, arguments.vendor_only)
    else:
        path, checksum = build(arguments.out, arguments.wheels)
        print(f"{checksum}  {path}")
