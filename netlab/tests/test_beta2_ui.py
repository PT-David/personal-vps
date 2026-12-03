from io import StringIO
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from netlab import QuickResult, application
from profile_ui import edit_profile, new_profile
from session_ui import run_session
from storage import Store
from terminal import Back, Terminal


def terminal(commands):
    log = StringIO()
    return Terminal(StringIO(commands), log, plain=True, interactive=True, width=48), log


class InteractionTests(unittest.TestCase):
    def test_create_edit_and_cancel_without_identity_questionnaire(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            ui, log = terminal("示例\n2\n10808\n1\n")
            profile = new_profile(store, ui)
            self.assertEqual(profile["settings"]["tun"], "未知")
            self.assertNotIn("入口地址", log.getvalue())
            self.assertNotIn("身份", log.getvalue())
            ui, log = terminal("1\n3\n99999\n10809\n0\ns\n1\n")
            changed = edit_profile(store, ui, profile)
            self.assertEqual(changed["settings"]["port"], 10809)
            self.assertEqual(changed["settings"]["device_id"], profile["settings"]["device_id"])
            self.assertIn("1–65535", log.getvalue())
            self.assertNotIn("创建新的身份", log.getvalue())
            ui, _ = terminal("1\n1\n取消的名称\n0\ns\n0\n0\n")
            with self.assertRaises(Back):
                edit_profile(store, ui, changed)
            self.assertEqual(store.latest_profile()["revision"], changed["revision"])

    def test_quick_actions_keep_run_identity_and_allow_history_after_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            ui, _ = terminal("测试线路\n2\n10808\n1\n")
            profile = new_profile(store, ui)
            path = store.root / "reports/quick/2026-12-03/this.html"
            path.parent.mkdir(parents=True)
            path.write_text("fixture", encoding="utf-8")
            statuses = iter([("r1", "partial", path), ("r2", "cancelled", None)])
            recorded = []

            def run(*args, **kwargs):
                run_id, status, report = next(statuses)
                recorded.append(run_id)
                return QuickResult(run_id, status, report, {}, [])

            # Open r1, retest, handle missing report for r2, browse history, then return.
            ui, log = terminal("1\n2\n1\n1\n4\n1\n0\n0\n5\n")
            opened = []
            self.assertEqual(run_session(store, ui, profile, run, opened.append), "5")
            self.assertEqual(opened, [path])
            self.assertEqual(recorded, ["r1", "r2"])
            self.assertIn("报告缺失或未保存", log.getvalue())

    def test_start_and_quick_stay_in_menu_and_confirm_switch(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            for name, proto in (("线路甲", 2), ("线路乙", 1)):
                ui, _ = terminal(f"{name}\n{proto}\n10808\n1\n")
                new_profile(store, ui)
            chosen = []

            def run(_store, profile, _show, **options):
                chosen.append(profile["settings"]["name"])
                return QuickResult(str(len(chosen)), "failed", None, {}, [], "夹具失败")

            ui, log = terminal("1\n5\n2\n2\n1\n1\n0\n")
            with patch("netlab.run_quick", side_effect=run):
                self.assertEqual(application(store, ui, "start"), 0)
            self.assertEqual(chosen, ["线路乙", "线路甲"])
            self.assertIn("请先在代理客户端手动", log.getvalue())
            ui, log = terminal("0\n")
            with patch("netlab.run_quick", side_effect=run):
                self.assertEqual(application(store, ui, "quick"), 0)
            self.assertIn("打开本次报告", log.getvalue())
            self.assertEqual(chosen[-1], "线路甲")
