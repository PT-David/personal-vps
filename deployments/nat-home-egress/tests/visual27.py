"""Re-run the #26 Windows UI fixture on both pinned packages, allowing just one version digit."""

import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zlib

HERE = Path(__file__).resolve().parent


def changed_pixels(a, b, header):
    def load(path):
        data = path.read_bytes()
        width, height = struct.unpack(">II", data[16:24])
        offset = data.index(b"IDAT")
        size = int.from_bytes(data[offset - 4 : offset], "big")
        rows = zlib.decompress(data[offset + 4 : offset + 4 + size])
        stride = 3 * width + 1
        assert not any(rows[::stride]) and len(rows) == stride * height
        return [rows[n + 1 : n + stride] for n in range(0, len(rows), stride)]

    diff = []
    for y, (left, right) in enumerate(zip(load(a), load(b), strict=True)):
        if left != right:
            assert len(left) == len(right)
            for pos in range(0, len(left), 3):
                if left[pos : pos + 3] != right[pos : pos + 3]:
                    diff.append((pos // 3, y))
    if header is None:
        assert not diff
        return 0, []
    x, y, w, h = header[2:6]
    assert diff and all(x <= i < x + w and y <= j < y + h for i, j in diff)
    xx, yy = zip(*diff)
    assert max(xx) - min(xx) < 14 and max(yy) - min(yy) < 19
    return len(diff), [min(xx), min(yy), max(xx), max(yy)]


def audit(out):
    results = {}
    for scale in (100, 150):
        a, b = [json.loads((out / f"{k}-{scale}.json").read_text(encoding="utf8")) for k in ("old", "new")]
        assert a["environment"] == b["environment"] and a["controls"] == b["controls"]
        assert len(a["controls"]) == 9
        for page, controls in a["controls"].items():
            header = controls[3] if page != "add" else None
            if header:
                assert header[:2] == ["TLabel", "!label2"]
            count, box = changed_pixels(
                out / f"old-{scale}-{page}.png", out / f"new-{scale}-{page}.png", header
            )
            results[f"{scale}-{page}"] = dict(sameControls=len(controls), pixels=count, bounds=box)
            print(
                "visual27",
                scale,
                page,
                len(controls),
                "controls match; changed pixels/box",
                count,
                box,
                flush=True,
            )
    return results


def main(out):
    from matrix19 import TRIALS
    from bundle import TRIAL
    from measure26 import unpack, CLIENT, save

    assert os.name == "nt" and os.environ.get("P3_CORE")
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory).resolve()
        trials = {}
        for key, version in (("old", "8.2"), ("new", TRIAL)):
            path = CLIENT / "trials" / f"Workbench-r{version}.zip"
            trials[key] = unpack(path, work / key, TRIALS[path.name])
        save(out, "trials", trials)

        def run(key, mode, scale):
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-X",
                    "utf8",
                    str(HERE / "bench26.py"),
                    str(work),
                    str(out),
                    key,
                    mode,
                    str(scale),
                    "1",
                ],
                cwd=work,
                check=True,
                timeout=240,
            )

        run("old", "seed", 100)
        for scale in (100, 150):
            for key in ("old", "new"):
                run(key, "warm", scale)  # includes the long-name capture after an actual edit
        save(out, "comparison", audit(out))


if __name__ == "__main__":
    assert sys.flags.isolated and not sys.flags.optimize
    sys.path.insert(0, str(HERE))
    main(Path(sys.argv[1]).resolve())
