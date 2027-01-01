"""Compare 8.6 and the final 8.7 trial, including the return guidance fix, on one isolated desktop."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

TESTS = Path(__file__).resolve().parents[2] / "tests"
SAMPLES = 30
VERSIONS = {"old": "8.6", "new": "8.7"}


def pack(data):
    return json.dumps(data, ensure_ascii=True, separators=(",", ":"), sort_keys=True)


def main():
    sys.path.insert(0, str(TESTS))
    from matrix19 import TRIALS
    from measure26 import CLIENT, stats, unpack

    assert __debug__ and os.environ.get("P3_CORE")
    result = dict(trials={}, environments={}, controls={}, measurements={}, startup={})
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        out = base / "out"
        out.mkdir()
        for name, version in VERSIONS.items():
            trial = f"Workbench-r{version}.zip"
            result["trials"][name] = [
                trial,
                unpack(CLIENT / "trials" / trial, base / name, TRIALS[trial]),
            ]

        def run(name, mode, scale=100):
            args = (base, out, name, mode, scale, SAMPLES)
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-X",
                    "utf8",
                    str(TESTS / "bench26.py"),
                    *map(str, args),
                ],
                cwd=base,
                check=True,
                timeout=720,
            )

        run("old", "seed")
        for scale in (100, 150):
            pair = []
            for name in ("old", "new") if scale == 100 else ("new", "old"):
                key = f"{name}-{scale}"
                print("Fixture", key, flush=True)
                run(name, "warm", scale)
                if scale == 100:
                    run(name, "io", scale)
                sample = json.loads((out / f"{key}.json").read_bytes())
                data = sample.pop("ms")
                pair.append(sample)
                assert len(data) == (20 if scale == 100 else 8)
                for action, series in data.items():
                    want = (
                        6 * SAMPLES
                        if action == "filter"
                        else 3
                        if action.startswith("slow-")
                        else SAMPLES
                    )
                    assert len(series) == want and all(
                        0 <= gap <= elapsed for elapsed, gap in series
                    )
                    print(
                        "ms",
                        key,
                        action,
                        *[stats(v) for v in zip(*series, strict=True)],
                        flush=True,
                    )
                result["measurements"][key] = data
            left, right = pair
            assert left == right and len(left["controls"]) == 9
            result["environments"][str(scale)] = left["environment"]
            result["controls"][str(scale)] = {
                k: len(v) for k, v in left["controls"].items()
            }
        cold = result["startup"] = {"old": [], "new": []}
        for i in range(SAMPLES):
            for name in ("old", "new") if i % 2 == 0 else ("new", "old"):
                start = time.perf_counter()
                run(name, "cold")
                ready = float((base / "ready").read_text(encoding="ascii"))
                assert start < ready <= time.perf_counter()
                cold[name].append(round(1000 * (ready - start), 3))
        for name, series in cold.items():
            print("startup", name, stats(series))
    # Only hard-coded action names, GUI environment, visual counts, trial hashes and timings.
    payload = pack(result)
    for i in range(0, len(payload), 1500):
        print("TIMINGS", i, payload[i : i + 1500])
    print("SHA256", hashlib.sha256((payload + "\n").encode("ascii")).hexdigest())


if __name__ == "__main__":
    main()
