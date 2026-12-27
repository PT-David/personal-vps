"""Installed only inside a private snapshot. No changes to either existing Nginx instance."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


def check(ok):
    if not ok:
        raise SystemExit("Check P3C snapshot or unit state before continuing")


def main():
    os.umask(0o077)
    saved = Path(__file__).resolve().parent
    check(os.geteuid() == 0 and saved.stat().st_uid == 0 and not saved.stat().st_mode & 0o077)
    check(sys.argv[1:] in (["withdraw"], ["watchdog"]))
    if (saved / "withdrawn").exists():
        return
    if sys.argv[1:] == ["watchdog"] and (saved / "accepted").exists():
        return
    unit = Path("/etc/systemd/system/cs-hy2-hop.service")
    config = Path("/etc/cs-hy2-hop/stream.conf")
    manifest = json.loads((saved / "new.json").read_bytes())
    check(set(manifest) == {unit.name, config.name} and not config.parent.is_symlink())
    for file in (unit, config):
        check(not file.is_symlink())
        if file.exists():
            check(file.stat().st_uid == 0 and hashlib.sha256(file.read_bytes()).hexdigest() == manifest[file.name])
    if unit.exists():
        subprocess.run(["/usr/bin/systemctl", "disable", "--now", unit.name], check=True, timeout=40)
        state = subprocess.check_output(["/usr/bin/systemctl", "show", unit.name, "-p", "ActiveState", "--value"])
        check(state.strip() in (b"inactive", b"failed"))
    for file in (unit, config):
        if file.exists():
            file.rename(saved / ("removed-" + file.name))
    if config.parent.exists():
        config.parent.rmdir()
    subprocess.run(["/usr/bin/systemctl", "daemon-reload"], check=True, timeout=40)
    (saved / "withdrawn").touch()


if __name__ == "__main__":
    main()
