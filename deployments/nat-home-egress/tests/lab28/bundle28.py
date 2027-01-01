"""Reproducible verification-only archive. Include only named inputs and the unchanged 8.4 trial."""

import argparse
import hashlib
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[2]
VERSION = "client/trials/Workbench-r8.4.zip"
PIN = "4f0a46930eae55e7961be8f87b0bb36f0c39f257ec5ff192038b320524438986"
REUSED = """stage2.py sniff23.py dns27.py initial23.b64 official.py desktop.py interaction.py
custom.ps1 independent.py win27.py""".split()
LAB = """README.md run28.py matrix28.py audit28.py events28.py scope28.py observe28.ps1
receivers28.py fixture28.py stock28.py capture28.py bundle28.py checks28.py http328.py qh3-pins.txt""".split()
FILES = sorted([VERSION] + ["tests/" + n for n in REUSED] + ["tests/lab28/" + n for n in LAB])


def contents():
    if not __debug__:
        raise SystemExit("Verification requires assertions")
    result = {}
    for name in FILES:
        p = ROOT / name
        assert p.is_file() and p.resolve() == p
        data = p.read_bytes()
        if name == VERSION:
            assert hashlib.sha256(data).hexdigest() == PIN
        else:
            assert len(data) < 250000
            data = data.decode("utf8").replace("\r\n", "\n").encode("utf8")
        result[name] = data
    result["README.md"] = result["tests/lab28/README.md"]
    checks = "".join(
        hashlib.sha256(data).hexdigest() + "  " + name + "\n" for name, data in sorted(result.items())
    )
    result["SHA256SUMS"] = checks.encode("ascii")
    return result


def build(path):
    with zipfile.ZipFile(path, "x") as archive:
        for name, data in contents().items():
            info = zipfile.ZipInfo(name, (2026, 12, 30, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100600 << 16
            info.compress_type = zipfile.ZIP_STORED if name == VERSION else zipfile.ZIP_DEFLATED
            archive.writestr(info, data)


def verify(path, destination=None):
    files = contents()
    with zipfile.ZipFile(path) as archive:
        assert archive.namelist() == list(files)
        assert all(archive.getinfo(k).file_size == len(v) and archive.read(k) == v for k, v in files.items())
        assert not archive.testzip()
        if destination is not None:
            destination.mkdir(parents=True, exist_ok=False)
            archive.extractall(destination)
    print(
        "bundle28",
        len(files),
        "entries, pinned product, exact sources and CRC",
        hashlib.sha256(path.read_bytes()).hexdigest(),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    command = parser.add_mutually_exclusive_group()
    command.add_argument("--build", action="store_true")
    command.add_argument("--extract", type=Path)
    opt = parser.parse_args()
    if opt.build:
        build(opt.archive)
    verify(opt.archive, opt.extract)
