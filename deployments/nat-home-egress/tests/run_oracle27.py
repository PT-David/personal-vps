"""Compare native Windows-context templates with unmodified ServiceLib in a throwaway directory."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
PIN = "281e34dac217b9b831756dec21d333e050eece6b0a4d7c69f16170a9cdf4a061"
PREFIX = "v2rayN-7.25.6/v2rayN/"


def unpack(source, dst):
    assert hashlib.sha256(source.read_bytes()).hexdigest() == PIN
    with tarfile.open(source, "r:gz") as archive:
        for entry in archive:
            if not entry.name.startswith(PREFIX) or not entry.isfile():
                continue
            name = entry.name[len(PREFIX) :]
            if not (
                name.startswith(("ServiceLib/", "ServiceLib.UdpTest/"))
                or name in ("Directory.Build.props", "Directory.Packages.props")
            ):
                continue
            child = dst / name
            assert child.resolve().is_relative_to(dst)
            child.parent.mkdir(exist_ok=True, parents=True)
            child.write_bytes(archive.extractfile(entry).read())


def compare(folder):
    from oracle_cases import cases
    import native_tun

    inputs = list(cases())
    results = json.loads((folder / "expected.json").read_text(encoding="utf8"))
    assert len(inputs) == len(results) == 1536
    base = folder / "oracle" / "bin" / "Release" / "net10.0"
    companion = base / "bin" / "sing_box" / ("sing-box.exe" if os.name == "nt" else "sing-box")
    for n, (row, expected) in enumerate(zip(inputs, results)):
        cfg = row["config"]
        ordinary = dict(cfg, TunModeItem=dict(cfg["TunModeItem"], EnableTun=False))
        socks = native_tun.mixed_entries(ordinary)
        guards = []
        if cfg["TunModeItem"]["EnableTun"]:
            socks, guards = native_tun.project(
                cfg, socks, row["globalV6"], str(companion) if row["companion"] else ""
            )
        assert json.dumps(dict(inbounds=socks, rules=guards), sort_keys=True) == json.dumps(
            expected, sort_keys=True
        ), n
    print(
        "ServiceLib 7.25.6 GenInbounds + GenRouting prefix: 768 ordinary, 768 native, exact fields and order"
    )


def run(source):
    from oracle_cases import cases

    with tempfile.TemporaryDirectory() as where:
        folder = Path(where).resolve()
        unpack(source, folder / "upstream")
        test = folder / "oracle"
        test.mkdir()
        for name in ("Program.cs", "Fixture.csproj"):
            shutil.copyfile(HERE / "oracle" / name, test / name)
        (folder / "cases.json").write_text(json.dumps(list(cases())), encoding="utf8")
        subprocess.run(
            ["dotnet", "build", "oracle/Fixture.csproj", "-c", "Release"], cwd=folder, check=True, timeout=480
        )
        subprocess.run(
            ["dotnet", "oracle/bin/Release/net10.0/Fixture.dll", "cases.json", "expected.json"],
            cwd=folder,
            check=True,
            timeout=90,
        )
        compare(folder)


if __name__ == "__main__":
    assert sys.flags.isolated and not sys.flags.optimize
    sys.path[:0] = [str(HERE), str(HERE.parent / "client")]
    run(Path(sys.argv[1]))
