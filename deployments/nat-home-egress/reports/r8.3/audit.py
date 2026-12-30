"""Recompute the #26 evidence locally, without Tk, a client, a display or network access."""

import hashlib
import json
import math
from pathlib import Path
from statistics import median
import sys
import zipfile

HERE = Path(__file__).resolve().parent
WINDOWS = HERE / "windows"
TRIALS = HERE.parents[1] / "client" / "trials"


def load(name):
    return json.loads((WINDOWS / (name + ".json")).read_text(encoding="utf-8"))


def stats(times):
    ordered = sorted(times)
    return [round(x, 3) for x in (median(times), ordered[math.ceil(len(times) * 0.95) - 1], ordered[-1])]


def run():
    assert not sys.flags.optimize, "Run without -O"
    for label, edition, pin, count in [
        ("old", "8.2", "42875f7540b3016ba94b3fcda4a77b3c462796279878225eb88388770a820f70", 93),
        ("new", "8.3", "d375cde4b421d3cddd08c40fb2d1faf45cfceb6162ef979c197ef2fbbfcc030d", 95),
    ]:
        zip_path = TRIALS / f"Workbench-r{edition}.zip"
        assert hashlib.sha256(zip_path.read_bytes()).hexdigest() == load("trials")[label] == pin
        with zipfile.ZipFile(zip_path) as archive:
            assert (
                archive.testzip() is None and len(archive.namelist()) == len(set(archive.namelist())) == count
            )
    comparison = load("comparison")
    summary = load("summary")
    assert len(comparison) == 18
    pages = {"home", "nodes", "rules", "settings", "add", "focus", "hover", "pressed", "long"}
    for scale in (100, 150):
        old, new = [load(f"{v}-{scale}") for v in ("old", "new")]
        assert old["environment"] == new["environment"] and old["controls"] == new["controls"]
        assert set(old["controls"]) == pages
        for page in pages:
            key = f"{scale}-{page}"
            assert comparison[key] == dict(same=True, controls=len(new["controls"][page]), pixels=0)
            left, right = [(WINDOWS / (v + "-" + key + ".png")).read_bytes() for v in ("old", "new")]
            assert left == right and left.startswith(b"\x89PNG\r\n\x1a\n")
    for v in ("old", "new"):
        values = load("cold")[v]
        assert len(values) == 30 and stats(values) == summary["fresh-process"][v]
    measures = 0
    assert set(summary) == {
        "fresh-process",
        "old-100",
        "old-150",
        "new-100",
        "new-150",
        "tile-100",
        "release-100",
        "border-100",
        "restored-100",
    }
    for key, groups in summary.items():
        if key == "fresh-process":
            continue
        data = load(key)["ms"]
        assert data.keys() == groups.keys()
        for name, rows in data.items():
            expected = groups[name]
            assert len(rows) == expected["n"] >= (3 if name.startswith("slow-") else 30)
            for i, field in enumerate(("total", "ui")):
                assert stats([row[i] for row in rows]) == expected[field], (key, name, field)
            measures += len(rows)
    print(
        f"2 pinned archives, 18 identical PNG and control pairs, {measures} measured actions, 60 cold starts"
    )


if __name__ == "__main__":
    run()
