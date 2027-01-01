"""Package only the new offline verifier, its manual, tests and four approved inputs."""

from pathlib import Path
import hashlib
import sys
from zipfile import ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from matrix_device28 import PINS, inputs  # noqa: E402

FILES = (
    "README.md",
    "EVIDENCE.md",
    "open.cmd",
    "matrix_device28.py",
    "review28.py",
    "examples28.py",
    "test_review28.py",
    "desk28.py",
)
ZIP = HERE / "Workbench-28-offline-review.zip"


def contents():
    inputs()
    sources = {}
    for name in FILES:
        data = (HERE / name).read_text(encoding="utf-8")
        if name == "open.cmd":
            data = data.replace("\n", "\r\n")
        sources[name] = data.encode()
    sources.update({"inputs/" + name: (HERE / "inputs" / name).read_bytes() for name in PINS})
    sources["SHA256SUMS"] = "".join(
        hashlib.sha256(sources[name]).hexdigest() + "  " + name + "\n" for name in sorted(sources)
    ).encode()
    return sources


def verify(destination=None):
    assert sys.flags.isolated and not sys.flags.optimize and not ZIP.is_symlink()
    expected = contents()
    with ZipFile(ZIP) as z:
        assert z.namelist() == sorted(expected)
        for name, data in expected.items():
            assert z.getinfo(name).file_size == len(data) and z.read(name) == data
        assert z.testzip() is None
        if destination:
            destination.mkdir(parents=True, exist_ok=False)
            for name in sorted(expected):
                out = destination / name
                out.parent.mkdir(exist_ok=True)
                with out.open("xb") as f:
                    f.write(z.read(name))
    print(
        "device28 package",
        len(expected),
        ZIP.stat().st_size,
        hashlib.sha256(ZIP.read_bytes()).hexdigest(),
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["--build"]:
        assert sys.flags.isolated and not sys.flags.optimize
        sources = contents()
        with ZipFile(ZIP, "x") as z:
            for name in sorted(sources):
                info = ZipInfo(name, (2026, 12, 31, 0, 0, 0))
                info.create_system = 0
                info.external_attr = 0x20
                z.writestr(info, sources[name])
        verify()
    elif len(sys.argv) == 3 and sys.argv[1] == "--extract":
        verify(Path(sys.argv[2]))
    elif len(sys.argv) == 1:
        verify()
    else:
        raise SystemExit("Use --build or --extract NEW_DIRECTORY")
