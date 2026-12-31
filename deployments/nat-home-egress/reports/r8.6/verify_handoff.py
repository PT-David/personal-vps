"""Re-read the exact handoff archive with the Workbench matcher. No PPM or live clients."""

from pathlib import Path
import hashlib
import json
import sys
from unittest.mock import patch
from zipfile import ZipFile

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "client"))
import matcher  # noqa: E402
import ppm_plan  # noqa: E402

ARCHIVE = "0c320eea6d2a3b37fce08ef9a43a056bdbb603108e9964f3a87fe858586a7ad2"


def check(path):
    assert sys.flags.isolated and not sys.flags.optimize
    assert hashlib.sha256(path.read_bytes()).hexdigest() == ARCHIVE
    with ZipFile(path) as archive:
        assert not archive.testzip()
        sums = {s[66:]: s[:64] for s in archive.read("SHA256SUMS").decode("ascii").splitlines()}
        assert len(sums) == 20 and archive.namelist() == sorted(["SHA256SUMS", *sums])
        for name, digest in sums.items():
            assert hashlib.sha256(archive.read(name)).hexdigest() == digest
        catalog = ppm_plan.catalog(archive.read("catalog/lines.json"))
        directory = {x["nodeId"]: x["kind"] for x in catalog["nodes"]}
        result = []
        first_b = None
        for filename in sorted(k for k in sums if k.startswith("plans/")):
            step = int(filename[6:8])
            doc = ppm_plan.validate(archive.read(filename))
            books = {b["id"]: b["policy"] for b in doc["ruleSets"]}
            for combo in doc["combinations"]:
                key = combo["id"][0]
                if key == "e":
                    if first_b is None:
                        first_b = combo
                    assert combo == first_b
                p = books[combo["ruleSetId"]]
                refs = combo["bindings"]
                assert all(directory[item["nodeId"]] == item["kind"] for item in refs.values())
                if step == 8:
                    tags = sorted(refs)
                    expect = [(f"place{i}.example", item, i + 3) for i, item in enumerate(tags)]
                    expect += [
                        ("private.example", "block", 2),
                        ("child.private.example", "block", 2),
                        ("notprivate.example", tags[-1], None),
                        ("other.example", tags[-1], None),
                    ]
                else:
                    initial_a = key in ("9", "d") and step in (1, 6)
                    a, b = ("HOME", "LC") if initial_a else ("LC", "HOME")
                    expect = [
                        ("example.org", a, 1),
                        ("example.net", b, None),
                        ("sub.example.org", b, None),
                    ]
                for dest, expected, ordinal in expect:
                    decision = matcher.analyze(p, dest)
                    assert (decision.tag, decision.number) == (expected, ordinal)
                    label = expected if expected == "block" else refs[expected]["nodeId"][-2:]
                    result.append(
                        dict(
                            plan=step, mode=key, host=dest, row=ordinal, action=expected, reference=label
                        )
                    )
    return result


if __name__ == "__main__":
    f = (
        Path(sys.argv[1])
        if len(sys.argv) == 2
        else BASE / "tests/handoff33/Workbench-PPM-fixtures-v1.zip"
    )
    with (
        patch("socket.getaddrinfo", side_effect=AssertionError),
        patch("socket.socket", side_effect=AssertionError),
    ):
        rows = check(f)
    print(json.dumps(dict(workbenchOnly=True, calls=len(rows), rows=rows), sort_keys=True, indent=2))
