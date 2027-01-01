"""Mutation tests against copies of sanitized receipts. No process launch or network."""

import json
from pathlib import Path
from contextlib import redirect_stdout
from io import StringIO
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from audit28 import audit  # noqa: E402


def checks(source):
    audit(source)
    names = ["controls.json", "receipts.json"]
    if (source / "ordinary.json").exists():
        names.append("ordinary.json")
    total = 0
    with tempfile.TemporaryDirectory() as d:
        scratch = Path(d)

        def reject(name, change):
            nonlocal total
            data = json.loads((scratch / name).read_bytes())
            change(data)
            (scratch / name).write_text(json.dumps(data), encoding="utf8")
            try:
                with redirect_stdout(StringIO()):
                    audit(scratch)
            except (AssertionError, KeyError, ValueError):
                total += 1
            else:
                raise AssertionError("mutation accepted")
            finally:
                (scratch / name).write_bytes((source / name).read_bytes())

        def mutate(case, **values):
            reject("receipts.json", lambda rows: next(r for r in rows if r["case"] == case).update(values))

        for n in names:
            (scratch / n).write_bytes((source / n).read_bytes())
        reject("receipts.json", lambda rows: rows.pop())
        reject("receipts.json", lambda rows: rows[1].update(id=rows[0]["id"]))
        mutate("specified-a", received="B", expected="B")
        mutate("other-sni", core_match="->")
        mutate("udp443-denied", received="direct")
        mutate("upstream-down", received="A")
        mutate("specified-b", entry="real-device")
        mutate("existing-stream-after-hop", distinct_source_ports=1)
        mutate("existing-stream-after-hop", distinct_destination_ports=1)
        mutate("dns-failure", rcode=0)
        mutate("dns-success", dns="not-observed")
        mutate("visible-not-read", decision="rule")
        mutate("h3-visible-name", hostname_verified=False)
        mutate("h3-sniff-off", core_match="->")
        mutate("h3-no-proxy", status=401)
        mutate("prior-stream-after-client-stop", stream="nonexistent")
        mutate("quic-initial-lab-port", evidence="unverified")
        reject("controls.json", lambda doc: doc.update(adapter_test="passed"))
        reject("controls.json", lambda doc: doc.update(ppm="tested"))
        reject("controls.json", lambda doc: doc.update(core_sha256="invalid"))
        reject("controls.json", lambda doc: doc["simulated_prefixes"][4].update(accepted=True))
        if len(names) > 2:
            reject("ordinary.json", lambda rows: rows.pop())
            reject("controls.json", lambda doc: doc["views"].pop())
            reject("controls.json", lambda doc: doc["views"][2].update(ordinary_unchanged=2))
            reject("controls.json", lambda doc: doc["views"][6].update(bindings_unchanged=3))
            reject("controls.json", lambda doc: doc["views"][7]["unchanged"].update(proxy=False))
            reject("controls.json", lambda doc: doc["supervisor"][-1].update(xray=1))
            reject("controls.json", lambda doc: doc["supervisor"][-1].update(deviceCount=1))
    print("checks28", total, "independent negative controls rejected")


if __name__ == "__main__":
    checks(Path(sys.argv[1]))
