"""Actual unmodified ServiceLib dispatch. No WPF, listeners, driver or config modifications."""

from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
CORE = {
    "nt": "accbc95197799903338d59796dff54f79e854cea6cfc87be9c9949211f9a96e6",
    "posix": "4cca4de3ab8c16b3803a70e9ebe0570d2a72480c716d89aa91603ec568bf0f44",
}


def matrix(work):
    import publish
    from test_variants27 import Options

    rows = {}
    case = Options()
    try:
        case.setUp()
        for label, mid in (("VLESS", case.vl), ("HY2", case.hy), ("HY2-hop", case.hop)):
            path = work / label
            path.mkdir()
            case.activate(mid)
            child = case.add(mid, bind=False)
            source = publish.current(case.folder)[0] / "import"
            for mode, key in (("ordinary", mid), ("native", child)):
                target = path / (mode + ".json")
                shutil.copyfile(source / (key + ".json"), target)
                publish.syntax(case.d.saved["location"], target)
            out = work / (label + ".json")
            subprocess.run(
                [
                    "dotnet",
                    "oracle/bin/Release/net10.0/Fixture.dll",
                    str(path),
                    str(out),
                ],
                cwd=work,
                check=True,
                timeout=60,
            )
            records = json.loads(out.read_bytes())
            expected = [
                dict(
                    shape=shape,
                    port=port,
                    enabled=flag,
                    mixed=2,
                    native=int(shape == "native"),
                    sameId=True,
                    bytesEqual=True,
                    front=False,
                )
                for shape in ("ordinary", "native")
                for port in (None, 0)
                for flag in (False, True, False)
            ]
            assert records == expected
            rows[label] = records
    finally:
        case.doCleanups()
    return rows


def run(source, evidence):
    from run_oracle27 import unpack

    assert sys.flags.isolated and not sys.flags.optimize
    core = Path(os.environ["P3_CORE"]).resolve(strict=True)
    assert hashlib.sha256(core.read_bytes()).hexdigest() == CORE[os.name]
    client = HERE.parent / "client"
    if os.name == "nt":
        root = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
        client = (root / "中文 双出口 P3D").resolve(strict=True)
        assert os.environ.get("GITHUB_ACTIONS") == "true" and client.is_relative_to(
            root
        )
        assert core.is_relative_to(root) and evidence.is_relative_to(root)
    sys.path.insert(0, str(client))
    with tempfile.TemporaryDirectory() as scratch:
        work = Path(scratch).resolve()
        unpack(source, work / "upstream")
        oracle = work / "oracle"
        oracle.mkdir()
        shutil.copyfile(HERE / "oracle/Fixture.csproj", oracle / "Fixture.csproj")
        shutil.copyfile(HERE / "oracle/Custom32.cs", oracle / "Program.cs")
        subprocess.run(
            ["dotnet", "build", "oracle/Fixture.csproj", "-c", "Release"],
            cwd=work,
            check=True,
            timeout=480,
        )
        rows = matrix(work)
    evidence.mkdir(exist_ok=True)
    with (evidence / "static-custom.json").open(
        "x", encoding="ascii", newline="\n"
    ) as f:
        json.dump(rows, f, ensure_ascii=True, indent=2)
        f.write("\n")
    print(
        "custom32 36 exact copies, null or zero extra port, 18 switch/file mismatches, no front-end context"
    )


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
