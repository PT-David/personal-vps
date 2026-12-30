"""Issue 26. Disposable installation, pinned trials, no client discovery or machine settings."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
import tempfile
import time
import zipfile

HERE = Path(__file__).resolve().parent
CLIENT = HERE.parent / "client"
OLD = "42875f7540b3016ba94b3fcda4a77b3c462796279878225eb88388770a820f70"


def unpack(path, dst, expected):
    result = hashlib.sha256(path.read_bytes()).hexdigest()
    assert result == expected, path.name
    with zipfile.ZipFile(path) as z:
        assert not z.testzip()
        assert all((dst / n).resolve().is_relative_to(dst) for n in z.namelist())
        z.extractall(dst)
    return result


def isolate(base, test, name):
    """One independent variable, only on a copy of the original trial in a temp directory."""
    shutil.copytree(base, test)
    path = test / "toolbar.py"
    s = path.read_text(encoding="utf8")
    if name == "tile":
        for a, b in [
            ("width=6, height=7", "width=196, height=48"),
            ("0, 0, 6, 7", "0, 0, 196, 48"),
            ("0, 0, 6, 3", "0, 0, 196, 3"),
            ("border=(2, 3, 2, 2),", "border=(2, 3, 2, 2), width=6, height=7,"),
        ]:
            assert s.count(a) == 1
            s = s.replace(a, b)
    elif name == "release":
        assert s.count(', "<ButtonRelease-1>"') == 1
        s = s.replace(', "<ButtonRelease-1>"', "")
    elif name == "border":
        # Only change the common button border widths, never pack or disable the controls.
        assert s.count("borderwidth=1,") == 1
        s = s.replace("borderwidth=1,", "borderwidth=0,")
        s = s.replace(
            "style = ttk.Style(root)",
            'style = ttk.Style(root)\n    style.configure("TButton", borderwidth=0)',
        )
    else:
        raise AssertionError(name)
    path.write_text(s, encoding="utf8")


def stats(values):
    return [
        round(x, 3) for x in (median(values), sorted(values)[math.ceil(0.95 * len(values)) - 1], max(values))
    ]


def save(out, key, value):
    (out / (key + ".json")).write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )


def audit(out):
    from bench26 import compare

    report = {}
    for scale in (100, 150):
        before = json.loads((out / f"old-{scale}.json").read_text(encoding="utf8"))
        after = json.loads((out / f"new-{scale}.json").read_text(encoding="utf8"))
        assert before["environment"] == after["environment"]
        assert before["controls"].keys() == after["controls"].keys()
        for page, geometry in before["controls"].items():
            tail = f"-{scale}-{page}.png"
            changed = compare(out / ("old" + tail), out / ("new" + tail)) if os.name == "nt" else None
            report[str(scale) + "-" + page] = dict(
                controls=len(geometry), same=geometry == after["controls"][page], pixels=changed
            )
    save(out, "comparison", report)
    print("visual equality", report, flush=True)
    assert all(x["same"] and x["pixels"] in (None, 0) for x in report.values())


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--rounds", type=int, default=30)
    p.add_argument("--before-only", action="store_true")
    p.add_argument("--skip-slow", action="store_true")
    p.add_argument("--visual-only", action="store_true")
    a = p.parse_args()
    assert 1 <= a.rounds <= 150 and os.environ.get("P3_CORE")
    out = a.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t).resolve()
        before = tmp / "old"
        builds = {"old": unpack(CLIENT / "trials/Workbench-r8.2.zip", before, OLD)}
        variants = ["old"]
        if not a.before_only:
            trial = CLIENT / "trials/Workbench-r8.3.zip"
            import bundle

            bundle.check(trial)
            builds["new"] = unpack(trial, tmp / "new", hashlib.sha256(trial.read_bytes()).hexdigest())
            variants.append("new")
        save(out, "trials", builds)

        def run(name, mode, scale=100, count=a.rounds):
            cmd = [
                sys.executable,
                "-I",
                "-B",
                "-X",
                "utf8",
                str(HERE / "bench26.py"),
                str(tmp),
                str(out),
                name,
                mode,
                str(scale),
                str(count),
            ]
            subprocess.run(cmd, check=True, timeout=900, cwd=tmp)

        run("old", "seed")
        summary = {}
        experiments = ("tile", "release", "border", "restored")
        if not a.visual_only:
            for v in experiments:
                if v == "restored":
                    shutil.copytree(before, tmp / v)
                else:
                    isolate(before, tmp / v, v)
        for scale in (100, 150):
            order = variants if scale == 100 else variants[::-1]
            for name in [*order, *(() if a.visual_only or scale != 100 else experiments)]:
                key = name + "-" + str(scale)
                print("running", key, flush=True)
                run(name, "shots" if a.visual_only else "warm", scale)
                if not a.visual_only and name in variants and not a.skip_slow and scale == 100:
                    run(name, "io", scale)
                data = json.loads((out / (key + ".json")).read_text(encoding="utf8"))
                summary[key] = {
                    k: dict(n=len(rows), total=stats([x[0] for x in rows]), ui=stats([x[1] for x in rows]))
                    for k, rows in data["ms"].items()
                }
                print(key, summary[key], flush=True)
                save(out, "summary", summary)
        if not a.visual_only:
            cold = {n: [] for n in variants}
            for i in range(a.rounds):
                for name in variants if i % 2 == 0 else variants[::-1]:
                    start = time.perf_counter()
                    run(name, "cold")
                    cold[name].append(
                        round(1000 * (float((tmp / "ready").read_text(encoding="ascii")) - start), 3)
                    )
            save(out, "cold", cold)
            summary["fresh-process"] = {name: stats(rows) for name, rows in cold.items()}
            save(out, "summary", summary)
        if not a.before_only:
            audit(out)


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    main()
