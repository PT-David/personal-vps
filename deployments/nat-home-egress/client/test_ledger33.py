"""One local high-water mark across reopen, cancellation, changed references and failed delivery."""

import os
import unittest
from copy import deepcopy
from unittest.mock import patch

import exchange
import exchange_store as es
import test_modes
from common import Refused, atomic, file_json, transaction
from test_exchange33 import Fixture, A, B, catalog, key, session, snapshot


@unittest.skipUnless(test_modes.CORE, "pinned core required")
class Ledger(unittest.TestCase):
    def setUp(self):
        self.x = x = Fixture()
        self.addCleanup(x.case.doCleanups)
        self.ledger = x.folder / es.LEDGER
        self.out = x.root / "交接.json"

    def test_declined_preview_and_file_failures_never_publish_a_partial_delivery(self):
        x = self.x
        x.send("original.json")
        x.update()
        p = x.preview()
        before = snapshot(x.root)
        with transaction(x.folder):
            self.assertRaises(Refused, x.session.export, p, self.out, confirmed=True)
        self.assertEqual(snapshot(x.root), before)
        with patch.object(es.os, "fsync", side_effect=OSError("disk full")):
            self.assertRaises(Refused, x.session.export, p, self.out, confirmed=True)
        self.assertEqual(snapshot(x.root), before)
        with patch.object(es, "atomic_bytes", side_effect=PermissionError()):
            self.assertRaises(Refused, x.session.export, p, self.out, confirmed=True)
        self.assertEqual(snapshot(x.root), before)
        move = "rename" if os.name == "nt" else "link"
        with patch.object(es.os, move, side_effect=OSError()):
            self.assertRaises(Refused, x.session.export, p, self.out, confirmed=True)
        self.assertEqual(snapshot(x.root), before)
        self.assertEqual(x.send("retry.json")["combinations"][0]["revision"], 2)

    def test_reservation_survives_abrupt_stop_before_and_after_the_external_file_is_visible(self):
        x = self.x
        p = x.preview()
        move = "rename" if os.name == "nt" else "link"
        with patch.object(es.os, move, side_effect=KeyboardInterrupt()):
            self.assertRaises(KeyboardInterrupt, x.session.export, p, self.out, confirmed=True)
        self.assertFalse(self.out.exists())
        self.assertEqual(session(x.folder).store.pending, p.checksum)
        retry = x.preview(new=False)
        self.assertEqual(retry.blob, p.blob)
        real = es.atomic_bytes

        def interrupt(path, raw, **kw):
            if self.out.exists():
                raise PermissionError()
            real(path, raw, **kw)

        with patch.object(es, "atomic_bytes", side_effect=interrupt):
            self.assertRaisesRegex(
                Refused, "可能已另存", x.session.export, retry, self.out, confirmed=True
            )
        self.assertEqual(self.out.read_bytes(), p.blob)
        self.assertEqual(session(x.folder).store.pending, p.checksum)
        self.assertEqual(x.preview(new=False).blob, p.blob)
        x.update()
        second = x.send("after-stop.json", new=False)
        self.assertEqual([v["revision"] for v in second["combinations"]], [2, 1])
        self.assertEqual(session(x.folder).store.pending, "")
        self.assertEqual(self.out.read_bytes(), p.blob)

    def test_changed_plan_changed_ledger_and_two_windows(self):
        x = self.x
        plan = x.preview()
        earlier = x.session
        plan.summaries[A]["name"] = "其他"
        self.assertRaises(Refused, earlier.export, plan, self.out, confirmed=True)
        self.assertFalse(self.ledger.exists())
        first = x.preview()
        earlier = x.session
        x.send("newer.json")
        self.assertRaises(Refused, earlier.export, first, self.out, confirmed=True)
        pending = x.preview()
        copy = self.ledger.with_suffix(".copy")
        copy.write_bytes(self.ledger.read_bytes())
        os.replace(copy, self.ledger)
        self.assertRaises(Refused, x.session.export, pending, self.out, confirmed=True)
        damaged = file_json(self.ledger)
        damaged["state"]["modes"][A]["revision"] = 99
        atomic(self.ledger, damaged)
        self.assertRaises(Refused, session, x.folder)
        self.assertFalse(self.out.exists())

    def test_target_race_and_linked_catalog(self):
        x = self.x
        p = x.preview()
        move = "rename" if os.name == "nt" else "link"
        real = getattr(es.os, move)

        def contest(*args, **kwargs):
            self.out.write_bytes(b"other")
            return real(*args, **kwargs)

        with patch.object(es.os, move, side_effect=contest):
            self.assertRaises(Refused, x.session.export, p, self.out, confirmed=True)
        self.assertEqual(self.out.read_bytes(), b"other")
        self.assertFalse(self.ledger.exists())
        self.assertFalse(list(x.root.glob("*.part")))
        link = x.root / "hardlink.json"
        os.link(x.listing, link)
        self.assertRaises(Refused, exchange.read_catalog, link)
        self.assertRaises(Refused, exchange.read_catalog, x.listing)

    def test_remote_identity_requires_confirmation_and_advances_every_impacted_mode_revision(self):
        x = self.x
        initial = x.send("initial.json")
        other = catalog()
        other["nodes"][0]["identityId"] = key(990)
        other["revision"] = 2
        atomic(x.listing, other)
        self.assertIn(x.lc, x.preview(new=False).missing)
        one = x.send("a.json", [A])
        self.assertEqual(one["combinations"][0], dict(initial["combinations"][0], revision=2))
        both = x.send("ab.json", new=False)
        self.assertEqual(both["combinations"][1], dict(initial["combinations"][1], revision=2))
        self.assertEqual(both["ruleSets"], initial["ruleSets"])
        self.assertEqual(both, x.send("ab2.json", new=False))

    def test_same_catalog_cannot_be_rolled_back_by_round_trip_to_a_second_machine(self):
        x = self.x
        atomic(x.listing, dict(catalog(), revision=8))
        first = x.send("initial.json")
        atomic(x.listing, dict(catalog(), catalogId=key(888)))
        self.assertEqual(len(x.preview(new=False).missing), 2)
        second = x.send("other.json")
        self.assertEqual(second["combinations"][1], dict(first["combinations"][1], revision=2))
        atomic(x.listing, catalog())
        self.assertRaisesRegex(Refused, "修订", x.preview)

    def test_catalog_omission_invalidates_unselected_confirmations_even_after_identical_return(self):
        x = self.x
        x.hop()
        from test_plan33 import AH

        x.send("initial.json", [A, B, AH])
        short = catalog()
        short["nodes"] = [r for r in short["nodes"] if r["kind"] == "VLESS"]
        atomic(x.listing, dict(short, revision=2))
        x.send("vless.json", new=False)
        atomic(x.listing, dict(catalog(), revision=3))
        self.assertEqual(set(x.preview([AH], new=False).missing), {x.h1, x.h2})

    def test_mapping_reassignment_invalidates_the_previous_workbench_node(self):
        x = self.x
        x.send("initial.json")
        x.binding()
        s = session(x.folder)
        listed = exchange.read_catalog(x.listing)
        result = s.preview([A], listed, {x.alt: key(1)})
        self.assertTrue(result.blob)
        self.assertIn("替换", result.lines[x.alt].status)
        s.export(result, self.out, confirmed=True)
        self.assertEqual(result.summaries[A]["revision"], 2)
        self.assertIn(x.lc, x.preview([B], new=False).missing)

    def test_paths_and_public_fields_must_not_copy_nodes_or_private_material(self):
        x = self.x
        p = x.preview()
        for dest in (x.root / "a.txt", x.case.root / "save.json", x.folder / "copy.json"):
            self.assertRaises(Refused, x.session.export, p, dest, confirmed=True)
            self.assertFalse(dest.exists())
        root = deepcopy(x.project)
        for value in (
            root["nodes"][x.lc]["identity"],
            root["trust"][x.lc],
            x.lc,
            root["nodes"][x.lc]["outbound"]["streamSettings"]["realitySettings"]["shortId"],
        ):
            with self.subTest(kind=len(value)):
                data = dict(
                    combinations=[],
                    ruleSets=[
                        dict(
                            name="公开名称",
                            policy=dict(rules=[dict(domain=["full:" + value + ".example"])]),
                        )
                    ],
                )
                self.assertRaises(Refused, exchange._visible, data, root)
