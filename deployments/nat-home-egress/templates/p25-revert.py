"""Root-only backup copy. Move just the verified P2.5 additions out of service."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


def require(ok):
    if not ok:
        raise SystemExit("Stop and compare the private P2.5 backup")


def ctl(*args):
    subprocess.run(["/usr/bin/systemctl", *args], check=True, timeout=30, capture_output=True)


def main():
    os.umask(0o077)
    folder = Path(__file__).resolve().parent
    require(os.geteuid() == 0 and folder.stat().st_uid == 0 and not folder.stat().st_mode & 0o077)
    require(sys.argv[1:] in (["watchdog"], ["revert"]))
    if (folder / "reverted").exists():
        return
    if sys.argv[1] == "watchdog" and (folder / "accepted").exists():
        return
    manifest = json.loads((folder / "targets").read_text())
    site = folder.name.split("-")[0]
    require(site in ("cs", "lc"))
    service = site + "-home-hy2.service"
    unit = Path("/etc/systemd/system") / service
    config = Path("/etc") / service.removesuffix(".service")
    names = ["stream.conf"] if site == "cs" else ["server.json", "server.crt", "server.key", "preflight.py"]
    expected = [unit] + [config / f for f in names]
    require(set(manifest) == {str(f) for f in expected} and not config.is_symlink())
    for f in expected:
        require(not f.is_symlink())
        if f.exists():
            require(f.stat().st_uid == 0 and hashlib.sha256(f.read_bytes()).hexdigest() == manifest[str(f)])
    if unit.exists():
        ctl("disable", "--now", service)
        state = subprocess.check_output(["/usr/bin/systemctl", "show", service, "-p", "ActiveState", "--value"])
        require(state.strip() in (b"inactive", b"failed"))
    for f in expected:
        if f.exists():
            f.rename(folder / ("removed-" + f.name))
    if config.is_dir():
        config.rmdir()
    ctl("daemon-reload")
    (folder / "reverted").touch()


if __name__ == "__main__":
    main()
