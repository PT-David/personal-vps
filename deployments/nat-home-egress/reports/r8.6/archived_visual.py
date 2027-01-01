"""Check archived Windows screens across two different runner temporary directories."""

import json
from pathlib import Path
import struct
import zlib

HERE = Path(__file__).resolve().parent
A = HERE.parent / "r8.4" / "visual27"
B = HERE / "visual27"


def pixels(path):
    png = path.read_bytes()
    w, h = struct.unpack(">II", png[16:24])
    offset = png.index(b"IDAT")
    size = int.from_bytes(png[offset - 4 : offset], "big")
    rows = zlib.decompress(png[offset + 4 : offset + 4 + size])
    stride = 3 * w + 1
    assert len(rows) == h * stride and not any(rows[::stride])
    return [rows[i + 1 : i + stride] for i in range(0, len(rows), stride)]


def bounds(points):
    if not points:
        return []
    x, y = zip(*points)
    return [min(x), min(y), max(x), max(y)]


def compare():
    assert __debug__
    result = {}
    baseline = "42875f7540b3016ba94b3fcda4a77b3c462796279878225eb88388770a820f70"
    for directory, digest in [
        (A, "4f0a46930eae55e7961be8f87b0bb36f0c39f257ec5ff192038b320524438986"),
        (B, "2ec5b1172a11698006852168fa14ac48763d5e38d8e94847983dcdcfc386a527"),
    ]:
        assert json.loads((directory / "trials.json").read_bytes()) == {
            "old": baseline,
            "new": digest,
        }
    for scale in (100, 150):
        paths = [(d, f"{label}-{scale}") for d in (A, B) for label in ("old", "new")]
        samples = [json.loads((d / (name + ".json")).read_bytes()) for d, name in paths]
        first = samples[0]
        assert len(first["controls"]) == 9 and all(
            v["controls"] == first["controls"]
            and v["environment"] == first["environment"]
            for v in samples
        )
        for page, widgets in first["controls"].items():
            frames = [pixels(d / f"{name}-{page}.png") for d, name in paths]
            titles, inputs = [], []
            for y, rows in enumerate(zip(*frames, strict=True)):
                assert len(set(map(len, rows))) == 1
                if rows.count(rows[0]) == len(rows):
                    continue
                for i in range(0, len(rows[0]), 3):
                    x = i // 3
                    old_a, a, old_b, b = [r[i : i + 3] for r in rows]
                    # All four raw RGB values are examined. Only the exact version digit
                    # box measured by the original runs may differ within a host.
                    if page != "add" and 225 <= x <= 234 and 22 <= y <= 31:
                        assert old_a == old_b
                        if a != b:
                            titles.append((x, y))
                    else:
                        assert old_a == a and old_b == b, (scale, page, x, y)
                        if a != b:
                            assert page in ("settings", "long")
                            inputs.append((x, y))
            assert bool(titles) == (page != "add")
            result[f"{scale}-{page}"] = dict(
                controls=len(widgets),
                allChanged=len(titles) + len(inputs),
                versionPixels=len(titles),
                versionBounds=bounds(titles),
                alreadyDifferentIn82=len(inputs),
                inputBounds=bounds(inputs),
            )
    return result


if __name__ == "__main__":
    print(json.dumps(compare(), indent=2))
