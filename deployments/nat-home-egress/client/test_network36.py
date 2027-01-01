"""Windows tables are synthetic here. Same product parser and comparison, no system changes."""

import json
import unittest
from unittest.mock import patch

import test_handover36
import test_modes
from common import packed


def table(**overrides):
    import network_state as state

    reply = dict(
        devices=0, up=0, prefixes=[], proxy=False, pac=True, cores=1, clients=1, other=0,
        protection=True, compare={k: "a" * 64 for k in state.GROUPS},
    )
    reply.update(overrides)
    return state.parse(json.dumps(reply))


class Network(unittest.TestCase):
    def test_unknown_or_partial_coverage_cannot_clear_a_warning(self):
        import network_state as state

        native = dict(devices=1, up=1)
        for prefixes, needed, reason in (
            ([], False, "IPv4"),
            (["192.0.2.0/24"], False, "IPv4"),
            (["0.0.0.0/0"], True, "IPv6"),
            (["0.0.0.0/0", "2001:db8::/48"], True, "IPv6"),
        ):
            obs = table(prefixes=prefixes, **native)
            result = state.summary(obs, "native", needed, None)
            self.assertIn(reason, result["problem"])
            self.assertNotIn("192.0.", packed(result))
            self.assertNotIn("db8", packed(result))
        good = table(prefixes=["0.0.0.0/1", "128.0.0.0/1", "::/0"], **native)
        self.assertFalse(state.summary(good, "native", True, None)["problem"])
        self.assertIn("收包未验", state.summary(good, "native", True, None)["route"])
        self.assertFalse(state.summary(good, "native", True, None)["record"])
        for data in (None, table(devices=2), table(prefixes=["0.0.0.0/0"]), table(cores=2),
                     table(clients=2), table(other=1), table(protection=False)):
            result = state.summary(data, "ordinary", False, None)
            self.assertTrue(result["problem"])
            self.assertFalse(result["record"])

    def test_missing_invalid_or_oversharing_observations_are_unknown(self):
        import network_state as state

        for raw in ("", "null", "{}", "[]", '{"compare":{}}', '{"prefixes":{}}'):
            self.assertIsNone(state.parse(raw))
        for change in (dict(up=True), dict(devices=-1), dict(devices=0, up=1),
                       dict(compare={}), dict(extra="private"), dict(prefixes=["invalid"]),
                       dict(prefixes=[None]), dict(pac=1), dict(compare={k:"wrong" for k in state.GROUPS})):
            with self.subTest(fields=list(change)):
                self.assertIsNone(table(**change))

    def test_compare_never_persists_or_exports_identifiers(self):
        import network_state as state
        base = table()
        result = state.summary(base, "ordinary", False, base)
        self.assertIn("未见变化", result["delta"])
        self.assertIn("PAC", result["proxy"])
        self.assertTrue(result["record"])
        for k, label in state.GROUPS.items():
            with self.subTest(k=k):
                changed = table(compare={tag: ("b" if tag == k else "a") * 64 for tag in state.GROUPS})
                note = state.summary(changed, "ordinary", False, base)
                self.assertIn(label, note["delta"])
                self.assertIn("变化", note["delta"])
                self.assertNotIn("已恢复", packed(note))
                self.assertNotIn("a" * 16, packed(note))
                self.assertNotIn("b" * 16, packed(note))

    @unittest.skipUnless(test_modes.CORE, "pinned core required")
    def test_session_scoped_baseline_requires_matching_ordinary_and_no_traffic(self):
        import network_state as state
        import single_core
        import test_workbench

        case = test_handover36.Handover()
        self.addCleanup(case.doCleanups)
        x, child = case.fixture()
        before = test_workbench.snapshot(x.folder.parent)
        with patch.object(state, "read", return_value=table()) as read, patch(
            "subprocess.Popen", side_effect=AssertionError("no other process")
        ):
            first, token = single_core.inspect(x.d, x.hy, None, True)
            self.assertTrue(token)
            self.assertTrue(first["machine"]["record"])
            self.assertNotIn("a" * 32, packed(first))
            self.assertEqual(test_workbench.snapshot(x.folder.parent), before)
            case.current(x, x.hy, True)
            mid, kept = single_core.inspect(x.d, child, token, True)
            self.assertEqual(kept, token)
            self.assertTrue(mid["canEnter"])
            self.assertFalse(mid["machine"]["record"])
            read.return_value = table(compare={k: ("b" if k == "dns" else "a") * 64 for k in state.GROUPS})
            changed, kept = single_core.inspect(x.d, child, token)
            self.assertFalse(changed["canEnter"])
            self.assertIn("DNS", changed["machine"]["delta"])
            self.assertNotIn("选对应的 TUN 版", packed(changed))
            self.assertEqual(kept, token)
            read.return_value = None
            mid, kept = single_core.inspect(x.d, child, token, True)
            self.assertFalse(mid["canEnter"])
            self.assertNotIn("选对应的 TUN 版", packed(mid))
            self.assertEqual(kept, token)
            case.current(x, child, True, True)
            read.return_value = table(devices=1, up=1, prefixes=["192.0.2.0/24"])
            active, kept = single_core.inspect(x.d, child, token)
            self.assertIn("IPv4", active["machine"]["problem"])
            self.assertFalse(active["machine"]["record"])
            self.assertEqual(kept, token)
            case.current(x, x.hy, False)
            read.return_value = table()
            back, _ = single_core.inspect(x.d, x.hy, token)
            self.assertIn("未见变化", back["machine"]["delta"])
            self.assertNotIn("已恢复", packed(back))
            case.current(x, x.vl, False)
            other, _ = single_core.inspect(x.d, x.vl, token)
            self.assertNotIn("未见变化", other["machine"]["delta"])
