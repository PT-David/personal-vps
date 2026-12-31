"""PR #30. The only Xray invocation in this matrix is version or run -test."""

import unittest
from copy import deepcopy
from unittest.mock import patch

import editor
import history
import native_tun
import policy
import publish
import sources
import test_modes
import test_variants27
import variants
from common import Refused, atomic
from test_workbench import site, snapshot


STATES = ("three", "cancel", "unbound", "bound", "unbound_after")
CONDITIONS = ("baseline", "ipv6_up", "ipv6_down", "mtu")


def setup(state, condition, *, factory=test_variants27.Options):
    x = factory()
    try:
        x.setUp()
        if condition == "ipv6_down":
            x.family.return_value = native_tun.Families(True, True, True, False)
        child = None
        if state == "cancel":
            variants.prepare(x.d, x.hy)
        if state in ("unbound", "bound", "unbound_after"):
            child = x.add(bind=state != "unbound")
            if state == "unbound_after":
                publish.unbind(x.folder, [child], True)
                x.d = editor.Draft(x.folder)
        return x, child
    except BaseException:
        x.doCleanups()
        raise


def environment(x, condition):
    if condition.startswith("ipv6_"):
        x.family.return_value = native_tun.Families(True, True, condition == "ipv6_up", False)
    if condition == "mtu":
        x.app["TunModeItem"]["Mtu"] = 1380
        atomic(x.root / "guiConfigs/guiNConfig.json", x.app)


def edit(d, host="abc.example.org"):
    p = deepcopy(d.p)
    editor.edit_rule(p, site(host, "HOME"), index=0)
    d.change(p)


def cell(x, child, condition):
    edit(x.d)
    environment(x, condition)
    frozen = bool(child and condition != "baseline")
    before = snapshot(x.folder.parent)
    old = x.contents()
    copies = {k: f.read_bytes() for k, f in x.copies.items()}
    auth = publish.managed(x.folder)
    plan = x.d.plan()
    x.assertEqual(snapshot(x.folder.parent), before)
    x.assertEqual(set(plan["deferred"]), {child} if frozen else set())
    expected = {x.vl, x.hy, x.hop}
    if child and not frozen:
        expected.add(child)
    x.assertEqual(set(plan["changed"]), expected)
    x.assertEqual(set(plan["eligible"]), expected.intersection(auth))
    if frozen:
        x.assertRaises(Refused, x.d.publish, plan, [child], True)
        x.assertEqual(before, snapshot(x.folder.parent))
    x.assertRaises(Refused, x.d.publish, plan, [x.hy], False)
    x.assertEqual(before, snapshot(x.folder.parent))
    former = x.d.info.get("artifacts", {}).get(child)
    result = x.d.publish(plan, [x.hy], True)
    d = editor.Draft(x.folder)
    x.assertFalse(d.dirty)
    x.assertEqual(result["updated"], [x.hy])
    x.assertEqual(d.base, result["version"])
    x.assertIn("full:abc.example.org", str(d.p["rules"]))
    x.assertTrue(all(d.generated(mid) for mid in (x.hy, x.hop, x.vl)))
    x.assertEqual({m for m in x.copies if x.copies[m].read_bytes() != copies[m]}, {x.hy})
    x.assertEqual({m for m, v in x.contents().items() if v[0] != old[m][0]}, expected)
    if child:
        x.assertEqual(publish.managed(x.folder).get(child), auth.get(child))
        x.assertEqual(d.generated(child), not frozen)
        if frozen:
            x.assertEqual(old[child], x.contents()[child])
            x.assertEqual(d.info["artifacts"][child], former)
            x.assertEqual(publish.scan(x.folder)[child]["status"], "deferred")
            x.assertNotEqual(x.verify.inspect_mode(x.folder, child)["code"], "ready")
    x.activate(x.hy)
    x.assertEqual(x.verify.inspect_mode(x.folder, x.hy)["code"], "ready")
    return dict(held=frozen, ordinary=3, updated=1, reopened=True, otherCopiesIntact=True)


@unittest.skipUnless(test_modes.CORE, "pinned core required")
class Isolation(unittest.TestCase):
    def fixture(self, state="bound", condition="mtu"):
        x, child = setup(state, condition)
        self.addCleanup(x.doCleanups)
        return x, child

    def test_shared_twenty_real_commits_and_reopen(self):
        for state in STATES:
            for condition in CONDITIONS:
                with self.subTest(state=state, condition=condition):
                    x, child = setup(state, condition)
                    try:
                        cell(x, child, condition)
                    finally:
                        x.doCleanups()

    def test_drift_and_wrong_global_version_never_become_permission(self):
        x, child = self.fixture()
        edit(x.d)
        environment(x, "mtu")
        for component, name in ((sources, "check_version"), (publish, "syntax")):
            with patch.object(component, name, side_effect=Refused("incompatible")):
                self.assertRaises(Refused, x.d.plan)
        with patch("nodes.resolve", side_effect=Refused("changed identity")):
            self.assertRaises(Refused, x.d.plan)
        before = snapshot(x.folder)
        for mid in (x.hy, child):
            body = x.copies[mid].read_bytes()
            x.copies[mid].write_bytes(x.copies[x.vl].read_bytes())
            self.assertRaises(Refused, x.d.plan)
            x.copies[mid].write_bytes(body)
        self.assertEqual(before, snapshot(x.folder))

    def test_environment_reversal_needs_review_and_stale_plan_refused(self):
        x, child = self.fixture()
        edit(x.d)
        old = x.d.plan()
        environment(x, "mtu")
        self.assertRaises(Refused, x.d.publish, old, [x.hy], True)
        x.d.publish(x.d.plan(), [x.hy], True)
        x.app["TunModeItem"]["Mtu"] = 1400
        x.activate(x.hy)
        d = editor.Draft(x.folder)
        self.assertEqual(d.plan()["changed"], [])
        self.assertFalse(d.generated(child))
        self.assertRaises(Refused, publish.apply, x.folder, child, True)
        before = snapshot(x.folder.parent)
        plan = variants.recheck(d, child)
        self.assertEqual(plan["changed"], [child])
        self.assertFalse(plan["eligible"])
        self.assertEqual(snapshot(x.folder.parent), before)
        x.front.return_value = "未核实"
        self.assertRaises(Refused, d.publish, plan, [], True)
        x.front.return_value = "未见同源前置进程"
        self.assertEqual(snapshot(x.folder.parent), before)
        d.publish(variants.recheck(d, child), [], True)
        self.assertTrue(d.generated(child))
        self.assertEqual(publish.scan(x.folder)[child]["status"], "outdated")
        d.publish(d.plan(), [child], True)
        self.assertEqual(publish.scan(x.folder)[child]["status"], "bound")
        self.assertTrue(publish.apply(x.folder, child, True, restore=True))
        self.assertEqual(publish.scan(x.folder)[child]["status"], "outdated")

    def test_ordinary_local_rollback_preserves_hold_and_never_changes_previous_snapshot(self):
        x, child = self.fixture()
        before = x.d.base
        previous = snapshot(x.folder / "versions" / before)
        edit(x.d)
        environment(x, "mtu")
        x.d.publish(x.d.plan(), [x.hy], True)
        held = x.d.info["deferred"][child]
        grants = publish.managed(x.folder)
        root = snapshot(x.root)
        publish.rollback(x.folder, workspace=x.d)
        d = editor.Draft(x.folder)
        self.assertNotIn("full:abc.example.org", str(d.p["rules"]))
        self.assertEqual(d.info["deferred"][child], held)
        self.assertFalse(d.generated(child))
        self.assertEqual(snapshot(x.folder / "versions" / before), previous)
        self.assertEqual(snapshot(x.root), root)
        self.assertEqual(publish.managed(x.folder), grants)
        self.assertEqual(publish.scan(x.folder)[x.hy]["status"], "outdated")
        self.assertTrue(publish.apply(x.folder, x.hy, True, restore=True))
        self.assertEqual(publish.scan(x.folder)[x.hy]["status"], "bound")
        self.assertTrue(history.preview(x.folder, 1)["protected"])

    def test_native_build_only_failure_and_history(self):
        x, child = self.fixture()
        edit(x.d)
        x.d.publish(x.d.plan(), [child, x.hy], True)
        original = x.contents()[child]
        auth = publish.managed(x.folder)[child]
        backup = x.folder / "backups" / (auth["backup"] + ".json")
        body = backup.read_bytes()
        x.build.side_effect = Refused("wrong native build")
        for n in range(3):
            edit(x.d, f"again-{n}.example.org")
            plan = x.d.plan()
            self.assertEqual(plan["deferred"][child]["reason"], "build")
            x.d.publish(plan, [x.hy], True)
        self.assertEqual(original, x.contents()[child])
        self.assertEqual(auth, publish.managed(x.folder)[child])
        self.assertEqual(body, backup.read_bytes())
        self.assertRaises(Refused, publish.apply, x.folder, child, True, True)
        self.assertTrue(history.preview(x.folder, 1)["protected"])
        self.assertRaises(Refused, variants.recheck, x.d, child)
        publish.rollback(x.folder)
        self.assertFalse(editor.Draft(x.folder).generated(child))

    def test_independent_rules_keep_unpublished_set_and_rebuild_under_new_mtu(self):
        x, child = self.fixture()
        d = x.d
        first = d.sid
        second = d.add_set("独立", copy=True)
        p = deepcopy(d.p)
        new = policy.put_mode(p, "独立 VLESS", d.saved["modes"][x.vl]["selected"], rule_set=second)
        d.change(p)
        edit(d, "second.example.org")
        d.select(first)
        edit(d, "pending.example.org")
        pending = deepcopy(d.p["rules"])
        environment(x, "mtu")
        plan = d.plan({second}, False)
        self.assertEqual(set(plan["changed"]), {new})
        self.assertIn(child, plan["deferred"])
        d.publish(plan, [], True)
        d = editor.Draft(x.folder)
        d.select(first)
        self.assertEqual(d.p["rules"], pending)
        self.assertTrue(d.dirty)
        self.assertRaises(Refused, variants.recheck, d, child)
        d.publish(d.plan(), [x.hy], True)
        x.activate(x.hy)
        prior = x.contents()
        d.publish(variants.recheck(d, child), [], True)
        self.assertEqual({k for k, v in x.contents().items() if prior[k] != v}, {child})
        cfg = publish.anchors(*publish.current(x.folder)[::2])[child]
        self.assertEqual(cfg["inbounds"][-1]["settings"]["MTU"], 1380)
        self.assertEqual(cfg["routing"]["rules"][:5], native_tun.guard_rules())
        self.assertEqual(x.contents()[child][0] != x.copies[child].read_bytes(), True)
        self.assertEqual(d.plan()["changed"], [])

    def test_interrupted_save_keeps_old_child_pointer_grants_and_draft(self):
        x, child = self.fixture()
        edit(x.d)
        environment(x, "ipv6_up")
        old = x.contents(), snapshot(x.root), publish.managed(x.folder), x.d.path.read_bytes()
        original = publish.atomic

        def stop(path, value):
            if path == x.copies[x.hop]:
                raise KeyboardInterrupt
            original(path, value)

        plan = x.d.plan()
        with patch.object(publish, "atomic", side_effect=stop), self.assertRaises(KeyboardInterrupt):
            x.d.publish(plan, [x.hy, x.hop], True)
        self.assertRaises(Refused, x.d.plan)
        publish.recover(x.folder, True)
        self.assertEqual(
            old, (x.contents(), snapshot(x.root), publish.managed(x.folder), x.d.path.read_bytes())
        )
        self.assertTrue(editor.Draft(x.folder).dirty)
        self.assertEqual(publish.scan(x.folder)[child]["status"], "bound")
