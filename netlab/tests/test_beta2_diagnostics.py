from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import sys
import tempfile
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run(mbps=10.0, *, status="complete", path="verified", family="IPv4", excluded=False):
    return {
        "id": "sensitive-run-id",
        "mode": "quick",
        "status": status,
        "revision": "private-revision",
        "settings": {"device_id": "private-device", "line_id": "line", "node_id": "node", "network_id": "net",
                     "name": "私人节点", "protocol": "hysteria2", "transport": "quic_udp", "tun": "off",
                     "nominal_down_mbps": 10, "entry": "192.0.2.21"},
        "details": {"path_verification": path, "runtime": {"path": "C:/Users/private/key.pem"}},
        "sample": {"target": "https_download", "target_url": "https://example.test/?token=SEKRIT",
                   "direction": "download", "family": family, "method": "HTTPS / SOCKS5h / stdlib",
                   "expected_bytes": 4_000_000, "actual_bytes": 4_000_000, "status": "ok",
                   "mbps": mbps, "total_s": 32 / mbps, "ttfb_s": 0.2},
        "excluded": excluded,
    }


class DiagnosticTests(unittest.TestCase):
    def test_reference_identifies_which_record_has_missing_or_different_fields(self):
        from diagnostics import analysis

        current, old, changed = run(), run(), run()
        current["settings"]["network_id"] = None
        old["settings"]["network_id"] = None
        changed["settings"]["tun"] = "on"
        changed["details"]["entry_method"] = "http_connect"
        result = analysis(current, [run(), old, changed])
        self.assertEqual(result["current_missing_fields"], ["接入网络"])
        known, incomplete, different = result["reference_samples"]
        self.assertEqual(known["reason"], "current_conditions_unknown")
        self.assertEqual((incomplete["reason"], incomplete["missing_fields"]), ("conditions_unknown", ["接入网络"]))
        self.assertEqual((different["reason"], different["different_fields"]), ("conditions_differ", ["TUN 声明", "检测入口"]))
        self.assertEqual(result["historical"]["count"], 0)

    def test_metrics_thresholds_and_baseline_exclusions_are_independent(self):
        from diagnostics import analysis

        current = run(8)
        candidates = [run(20) for _ in range(5)] + [run(1, excluded=True), run(1, status="partial"),
                     run(1, status="cancelled"), run(1, family="IPv6"), run(1, path="unknown")]
        result = analysis(current, candidates)
        self.assertEqual(result["nominal_percent"], 80)
        self.assertEqual(result["retention_percent"], 40)
        self.assertEqual(result["historical"]["count"], 5)
        self.assertEqual(result["grade"], "severe")
        self.assertEqual(analysis(current, candidates[:4])["grade"], "establishing")
        current["settings"]["nominal_down_mbps"] = 100
        self.assertEqual(analysis(current, candidates)["nominal_percent"], 8)

    def test_unknown_path_or_family_never_generates_an_automatic_grade(self):
        from diagnostics import analysis

        declared = analysis(run(8, path="unknown"), [run(20, path="unknown") for _ in range(6)])
        self.assertEqual(declared["mode"], "declared")
        self.assertEqual(declared["historical"]["count"], 6)
        self.assertIsNone(declared["grade"])
        unknown = analysis(run(8, path="unknown", family=None), [run(20, path="unknown") for _ in range(6)])
        self.assertEqual(unknown["mode"], "raw")
        self.assertIsNone(unknown["retention_percent"])
        self.assertIsNone(unknown["grade"])

    def test_share_bundle_allowlists_values_and_preserves_relationships(self):
        from diagnostics import analysis
        from share_export import export_run

        current = run(8)
        sample = current["sample"]
        sample.update(error="192.0.2.21 2001:db8::a C:/Users/private id_ed25519 PASS-123",
                      sample_id="PRIVATE-ID-123")
        current["details"]["windows_queries"] = [
            {"query": "counters", "status": "ok", "seconds": 0.03, "reason": "PASS-123"}]
        current["details"]["interface_usage"] = {"seconds": 4, "rows": [
            {"id": "PRIVATE-ID-123", "name": "私人节点", "scope": "physical", "rx": 446_000, "tx": 82_000}]}
        evidence = analysis(current, [run(20) for _ in range(5)])
        with tempfile.TemporaryDirectory() as temp:
            path = export_run(Path(temp), current, [sample], evidence, "0.1.0-beta.2")
            self.assertNotIn("sensitive-run-id", path.name)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read("manifest.json"))
                raw = b"".join(archive.read(name) for name in archive.namelist()).decode("utf-8")
                for name, digest in manifest["sha256"].items():
                    self.assertEqual(sha256(archive.read(name)).hexdigest(), digest)
                rows = json.loads(archive.read("diagnostics.json"))["reference_samples"]
                diag = json.loads(archive.read("diagnostics.json"))
                samples = json.loads(archive.read("run.json"))["samples"]
        for sentinel in ("192.0.2.21", "2001:db8::a", "C:/Users/private", "id_ed25519", "PASS-123", "SEKRIT",
                         "私人节点", "private-revision", "PRIVATE-ID-123", "sensitive-run-id"):
            self.assertNotIn(sentinel, raw)
        self.assertEqual(samples[0]["sample"], "S1")
        self.assertEqual(samples[0]["actual_bytes"], 4_000_000)
        self.assertAlmostEqual(samples[0]["mbps"], samples[0]["actual_bytes"] * 8 / samples[0]["total_s"] / 1e6)
        self.assertEqual(diag["historical"]["median_mbps"], median(row["mbps"] for row in rows if row["included"]))

    def test_reference_preferences_and_anomaly_flags_do_not_rewrite_old_runs(self):
        from contextlib import closing
        from diagnostics import read_analysis
        from storage import Store
        from test_beta1_data import old_database

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            old_database(root)
            store = Store(root)
            store.set_reference_thresholds(45.0, 75.0)
            with self.assertRaises(ValueError):
                store.set_reference_thresholds(85.0, 75.0)
            before = store.details("r0")
            store.set_run_excluded("r0", True)
            self.assertTrue(store.run_excluded("r0"))
            self.assertEqual(store.details("r0"), before)
            self.assertEqual(read_analysis(store, before, store.samples("r0"))["thresholds"], [45.0, 75.0])
            store.set_run_excluded("r0", False)
            with closing(store.connect()) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 4)
            self.assertFalse(store.run_excluded("r0"))
