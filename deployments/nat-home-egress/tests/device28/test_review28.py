"""Negative controls for the offline handoff. No network, process or interface access."""

from copy import deepcopy
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import examples28
import review28 as check


class Gates(unittest.TestCase):
    def setUp(self):
        self.data = examples28.records()

    def inspect(self, seq):
        return check.review([check.encode(d) for d in seq])

    def test_replay_does_not_complete_a_real_device_stage(self):
        self.assertEqual(check.review([])["next"], "workbench")
        for i in range(1, 4):
            report = self.inspect(self.data[:i])
            self.assertEqual(len(report["consistent"]), i)
            self.assertEqual(report["next"], "workbench")
            self.assertFalse(report["accepted"])
            self.assertEqual(report["origin"], "simulation")

    def frame(self, data, point):
        return next(f for f in data["observations"] if f["point"] == point)

    def receipt(self, data, point, case):
        return next(r for r in self.frame(data, point)["receipts"] if r["case"] == case)

    def test_old_requires_designated_success_in_the_previous_frame(self):
        for lane, point, label, wrong in (
            (0, "reload", "old-stream", 5),  # refused-sni
            (0, "reload", "old-stream", 3),  # another successful request
            (1, "change-A", "B-previous", 9),  # this frame
            (2, "change-A", "B-previous", 18),
        ):
            with self.subTest(lane=lane, wrong=wrong):
                record = deepcopy(self.data[lane])
                row = self.receipt(record["scenarios"][0], point, label)
                self.assertEqual(row["connection"], (4, 5, 8)[lane])
                row["connection"] = wrong
                self.assertRaises(check.Rejected, self.inspect, [*self.data[:lane], record])
        for lane in (1, 2):
            with self.subTest(lane=lane, origin="wrong phase"):
                record = deepcopy(self.data[lane])
                scene = record["scenarios"][0]
                row = self.receipt(scene, "reload", "B-previous")
                row["connection"] = self.receipt(scene, "change-A", "B-fixed" if lane == 1 else "B-org")[
                    "connection"
                ]
                self.assertRaises(check.Rejected, self.inspect, [*self.data[:lane], record])

    def test_port_reuse_never_keeps_a_previous_stream_alive(self):
        for lane in (1, 2):
            for point in ("change-A", "reload"):
                with self.subTest(lane=lane, point=point):
                    record = deepcopy(self.data[lane])
                    scene = record["scenarios"][0]
                    old = next(p for p in scene["timeline"] if p["role"] == "ppm")
                    boundary = self.frame(scene, point)["ms"] - 100
                    replacement = dict(old, key=71, fromMs=boundary)
                    old["untilMs"] = boundary
                    scene["timeline"].append(replacement)
                    for frame in scene["observations"]:
                        if frame["ms"] >= boundary and frame["ppm"]:
                            for obs in frame["ppm"]["ports"].values():
                                obs["owner"] = replacement["key"]
                    self.assertRaises(check.Rejected, self.inspect, [*self.data[:lane], record])

    def test_legitimate_close_and_no_reusing_closed_connection(self):
        for lane in (1, 2):
            record = deepcopy(self.data[lane])
            scene = record["scenarios"][0]
            row = self.receipt(scene, "change-A", "A-previous")
            row["evidence"].update(
                received="closed",
                echoed=False,
                upstreams=0,
                protocol="none",
                serverRef=0,
                receiverRef=0,
                observations=0,
            )
            prefix = [*self.data[:lane], record]
            self.assertEqual(len(self.inspect(prefix)["consistent"]), lane + 1)
            self.receipt(scene, "reload", "A-previous")["connection"] = row["connection"]
            self.assertRaises(check.Rejected, self.inspect, prefix)

    def test_recovery_timeline_requires_the_requested_restart(self):
        for lane in range(3):
            record = deepcopy(self.data[lane])
            scene = record["scenarios"][0]
            key = self.frame(scene, "return")["instance"]
            service = next(p for p in scene["timeline"] if p["key"] == key)
            reload_ms = scene["recovery"]["reloadMs"]
            prefix = [*self.data[:lane], record]
            for created in (scene["recovery"]["selectOrdinaryMs"] - 50, reload_ms - 1):
                with self.subTest(lane=lane, created=created):
                    service["fromMs"] = created
                    self.assertRaises(check.Rejected, self.inspect, prefix)
            service["fromMs"] = reload_ms
            self.assertEqual(len(self.inspect(prefix)["consistent"]), lane + 1)
            # Turning the GUI switch off may reload the ordinary file a second time.
            switch = scene["recovery"]["disableMs"]
            again = dict(service, key=72, fromMs=switch)
            service["untilMs"] = switch - 50
            scene["timeline"].append(again)
            self.frame(scene, "off").update(instance=72, owners=[72, 72])
            self.assertEqual(len(self.inspect(prefix)["consistent"]), lane + 1)
            again["fromMs"] -= 1
            self.assertRaises(check.Rejected, self.inspect, prefix)

    def test_each_trial_requires_one_complete_unchanged_chain(self):
        def chain(pins):
            previous = ""
            for doc, value in zip(self.data, pins, strict=True):
                doc.update(trial=value, previous=previous)
                previous = check.sha(check.encode(doc))
            return self.inspect(self.data)

        base = self.data[0]["trial"]
        candidate = "216be72a3bdf5a9998c7e8e088bfd71aedb8c29a3435c528c721cde831af0000"
        for trial in (base, candidate):
            self.assertEqual(len(chain([trial] * 3)["consistent"]), 3)
        for pins in ([candidate, base, base], [base, candidate, candidate],
                     [candidate, candidate, base], ["0" * 64] * 3, [[base]] * 3):
            with self.subTest(pins=pins):
                self.assertRaises(check.Rejected, chain, pins)

    def test_hard_stops(self):
        seen = set()
        for name, index, example in examples28.faults(self.data):
            with self.subTest(name=name):
                self.assertNotIn(name, seen)
                seen.add(name)
                self.assertRaises(check.Rejected, self.inspect, [*self.data[:index], example])
        self.assertEqual(len(seen), 108)

    def test_not_repackaged_as_real_and_no_lane_skipping(self):
        for sequence in (self.data[1:], self.data[2:], [self.data[0], self.data[2]], [self.data[0]] * 2):
            self.assertRaises(check.Rejected, self.inspect, sequence)
        bad = deepcopy(self.data[0])
        bad["origin"] = "isolated"
        self.assertRaises(check.Rejected, self.inspect, [bad])

    def test_unknown_and_untrusted_fields_never_echoed(self):
        raw = check.encode(self.data[0])
        for candidate in (
            raw[:1] + b'"version":1,' + raw[1:],
            raw[:1] + b'"config":"PRIVATE-FIELD",' + raw[1:],
            b"[" * 1500,
            b"{",
            b"\xff",
            b'{"x":NaN}',
            b'{"x":1e900}',
            raw.ljust(check.MAX_BYTES + 1),
        ):
            with self.assertRaises(check.Rejected) as exc:
                check.review([candidate])
            self.assertNotIn("PRIVATE-FIELD", str(exc.exception))

    def test_hash_linked_stages_and_real_manual_review_boundary(self):
        # Change only the anonymized external metadata inside this in-memory parser test.
        # No real record is produced. It must never translate structural success into acceptance.
        previous = ""
        for record in self.data:
            record.update(origin="isolated", run=3, os="10.0.00001", previous=previous)
            previous = check.sha(check.encode(record))
        self.assertFalse(self.inspect(self.data)["accepted"])
        self.assertEqual(self.inspect(self.data)["next"], "independent-review")
        self.data[0]["run"] += 1
        self.assertRaises(check.Rejected, self.inspect, self.data)


if __name__ == "__main__":
    unittest.main()
