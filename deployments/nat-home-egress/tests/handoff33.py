"""Rebuild #33 handoff files with the actual Workbench exporter under synthetic profiles.

Pass a *new* target directory. Only the candidate catalog and negative derivatives are constructed.
The positive plans are bytes copied unchanged from Session.export in the application.
"""

import hashlib
import json
import os
import sys
import tempfile
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent


def configure():
    assert sys.flags.isolated and not sys.flags.optimize
    sys.path.insert(0, str(HERE))
    from custom32 import CORE

    core = Path(os.environ["P3_CORE"]).resolve(strict=True)
    assert hashlib.sha256(core.read_bytes()).hexdigest() == CORE[os.name]
    client = HERE.parent / "client"
    if os.environ.get("P3_BUNDLE"):
        client = Path(os.environ["RUNNER_TEMP"]) / "中文 双出口 P3D"
    sys.path.insert(0, str(client.resolve(strict=True)))


def emit(doc):
    return (json.dumps(doc, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def events(x, files):
    import exchange
    import policy
    import ppm_plan
    import publish
    from common import Refused
    from test_exchange33 import A, B, AH, FOUR, SA, SB, NAMES, key, book, session, site

    def send(filename, entries, **options):
        name = filename + ".json"
        doc = x.send(name, entries, **options)
        data = (x.root / name).read_bytes()
        assert data.endswith(b"\n") and ppm_plan.validate(data) == doc
        files["plans/" + name] = data
        return {m["id"]: m for m in doc["combinations"]}

    def refused(label, preview):
        dest = x.root / "must-not-exist.json"
        assert preview.issues and not preview.blob
        before = x.session.store.file
        contents = before.read_bytes() if before.exists() else None
        try:
            x.session.export(preview, dest, confirmed=True)
        except Refused:
            pass
        else:
            raise AssertionError("unexpected delivery")
        assert not dest.exists() and (before.read_bytes() if before.exists() else None) == contents
        files["producer/" + label + ".json"] = emit(
            dict(written=False, issues=preview.issues, missing=len(preview.missing))
        )

    files["catalog/lines.json"] = x.listing.read_bytes()
    x.session = session(x.folder)
    listed = exchange.read_catalog(x.listing)
    refused("missing-mapping", x.session.preview([A, B], listed, {x.lc: key(1)}, NAMES))
    first = send("01-original", [A, B], names=NAMES)
    assert first[A]["name"] == first[B]["name"] == "同名"
    assert first[A]["revision"] == first[B]["revision"] == 1
    x.update()
    updated = send("02-update-A", [A], new=False)
    assert updated[A]["revision"] == updated[A]["ruleSetRevision"] == 2
    assert send("03-both-after-update", [B, A], new=False) == {**first, **updated}
    x.binding()
    bound = send("04-binding-only", [A])
    assert bound[A]["revision"] == 3 and bound[A]["ruleSetRevision"] == 2
    assert bound[A]["bindings"]["LC"]["nodeId"] == key(7)
    x.hop()
    pair = send("05-add-hop", [A, AH])
    assert pair[A] == bound[A] and pair[AH]["revision"] == 1
    assert pair[AH]["bindings"]["HOME"]["kind"] == "HY2-hop"
    x.project["rule_sets"][SA] = book("组b", "LC", [site("example.org", "HOME")])
    x.project["rule_sets"][SA]["revision"] = 3
    x.generate()
    refused("shared-dependency", x.preview([A], new=False))
    change = send("06-shared", [A, AH], new=False)
    assert [change[k]["revision"] for k in (A, AH)] == [4, 2]
    assert all(row["ruleSetRevision"] == 3 for row in change.values())
    publish.rollback(x.folder)
    x.project = deepcopy(publish.current(x.folder)[1])
    restored = send("07-republish-after-rollback", [A, AH], new=False)
    assert [restored[k]["revision"] for k in (A, AH)] == [5, 3]
    assert all(row["ruleSetRevision"] == 4 for row in restored.values())
    x.four()
    four = send("08-four-exits", [FOUR])
    assert len(four[FOUR]["bindings"]) == 4 and not {"LC", "HOME"}.intersection(four[FOUR]["bindings"])
    fixed = "7" * 32
    ids = {v: k for k, v in x.refs.items()}
    policy.put_mode(x.project, "日常 B 固定", dict(LC=ids[8], HOME=ids[9]), fixed, rule_set=SB)
    x.generate()
    bgroup = send("09-B-and-fixed", [B, fixed])
    assert bgroup[B] == first[B] and bgroup[fixed]["bindings"]["LC"]["kind"] == "HY2"
    x.daily()
    blocked = x.preview([A, AH, B], new=False)
    assert len(blocked.issues) == 6, blocked.issues
    refused("daily-rules", blocked)


def negative(files):
    """Red-team neither client nor production. These are labeled parser/state fixtures only."""
    from common import Refused
    from test_plan33 import A, key
    import ppm_plan

    def add(name, obj, *, structural):
        data = emit(obj) if isinstance(obj, dict) else obj
        try:
            ppm_plan.validate(data)
        except Refused:
            assert not structural, name
        else:
            assert structural, name
        files["reject/" + name + ".json"] = data

    raw = files["plans/01-original.json"]
    add("duplicate-field", raw.replace(b'"version":1', b'"version":1,"version":1'), structural=False)
    original = json.loads(raw)
    add("unknown-version", dict(original, version=2), structural=False)
    add("unknown-field", dict(original, extra=False), structural=False)
    unknown = deepcopy(original)
    unknown["combinations"][0]["bindings"]["LC"]["nodeId"] = key(999)
    add("unknown-reference", unknown, structural=True)
    different = deepcopy(original)
    different["combinations"][0]["name"] = "同版修改"
    add("rewrite-same-revision", different, structural=True)
    daily = deepcopy(original)
    daily["ruleSets"][0]["policy"]["rules"].insert(
        0, dict(enabled=True, ruleType=1, network="udp", port="443", outboundTag="block")
    )
    add("unsupported-udp443", daily, structural=False)
    partial = json.loads(files["plans/06-shared.json"])
    partial["combinations"] = [c for c in partial["combinations"] if c["id"] == A]
    add("omit-shared-hop", partial, structural=True)


def generate():
    from test_exchange33 import Fixture
    from test_plan33 import PROJECT

    files = {}
    # Only the new, random *public project ID* is pinned. Generated local node IDs, ports, folder
    # names and test secrets must never change a byte of the exchanged artifacts.
    x = Fixture()
    try:
        with patch("exchange_store.new_id", return_value=PROJECT):
            events(x, files)
        negative(files)
    finally:
        assert x.case.doCleanups()
    return files


def build(target):
    assert not target.exists()
    first = generate()
    assert first == generate(), "random local state affected the exported byte stream"
    inventory = "".join(f"{sha(first[k])}  {k}\n" for k in sorted(first)).encode()
    first["SHA256SUMS"] = inventory
    target.mkdir(parents=True)
    for path, content in first.items():
        f = target / path
        f.parent.mkdir(exist_ok=True)
        with f.open("xb") as fp:
            fp.write(content)
    # Store uncompressed for exact reproducibility across zlib versions.
    out = target / "Workbench-PPM-fixtures-v1.zip"
    with ZipFile(out, "x") as z:
        for path in sorted(first):
            info = ZipInfo(path, (2026, 12, 31, 0, 0, 0))
            info.create_system = 0
            info.external_attr = 0x20
            z.writestr(info, first[path])
    with ZipFile(out) as z:
        assert not z.testzip() and z.namelist() == sorted(first)
        assert all(z.read(k) == first[k] for k in first)
    print(
        "handoff33 2 independent generations identical, 9 actual exports, 3 producer refusals, 7 negative derivatives"
    )
    print("handoff33 original", sha(first["plans/01-original.json"]))
    print("handoff33 archive", sha(out.read_bytes()))


if __name__ == "__main__":
    configure()
    if len(sys.argv) == 2:
        build(Path(sys.argv[1]).resolve())
    else:
        with tempfile.TemporaryDirectory() as tmp:
            build(Path(tmp) / "handoff33")
