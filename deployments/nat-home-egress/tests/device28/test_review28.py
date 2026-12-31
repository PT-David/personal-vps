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
