from io import StringIO
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from alpha1_cli_evidence import fixture
from profile_ui import edit_profile
from session_ui import RESULT_OPTIONS, result_screen
from storage import Store
from terminal import Back, Terminal, columns


class Alpha1TerminalTests(unittest.TestCase):
    def test_legacy_compact_argument_cannot_produce_horizontal_actions(self):
        log = StringIO()
        ui = Terminal(StringIO("0\n"), log, plain=True, width=112)
        self.assertEqual(ui.menu({"1": "运行", "2": "选择", "0": "返回"}, compact=True), "0")
        for action in ("[1] 运行", "[2] 选择", "[0] 返回"):
            self.assertIn(action, [line.strip() for line in log.getvalue().splitlines()])

    def test_complete_profile_catalog_search_finds_tun_and_distinguishes_bandwidth(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            profile = store.save_profile({
                "name": "演示档案", "port": 10808, "protocol": "hysteria2",
            }, None)
            log = StringIO()
            ui = Terminal(StringIO("f\n带宽\nf\nTUN\n0\n"), log, plain=True, width=48, height=25)
            with self.assertRaises(Back):
                edit_profile(store, ui, profile)
            output = log.getvalue()
            self.assertIn("完整档案预览", output)
            self.assertIn("客户端上传带宽", output)
            self.assertIn("客户端下载带宽", output)
            self.assertIn("套餐标称上行", output)
            self.assertIn("套餐标称下行", output)
            self.assertIn("TUN 声明", output)
            self.assertTrue(all(columns(line) <= 48 for line in output.splitlines()))
            self.assertEqual(store.latest_profile()["revision"], profile["revision"])

    def test_inapplicable_hy2_fields_still_exist_in_catalog(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            profile = store.save_profile({"name": "演示档案", "port": 10808, "protocol": "vless"}, None)
            log = StringIO()
            ui = Terminal(StringIO("f\nHY2\n0\n"), log, plain=True, width=80, height=25)
            with self.assertRaises(Back):
                edit_profile(store, ui, profile)
            self.assertIn("仅适用 Hysteria 2", log.getvalue())

    def test_edit_from_a_search_result_keeps_the_same_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            profile = store.save_profile({"name": "演示档案", "port": 10808, "protocol": "vless"}, None)
            ui = Terminal(StringIO("f\n端口\n12\n10809\ns\n1\n"), StringIO(), plain=True, width=80, height=25)
            changed = edit_profile(store, ui, profile)
            self.assertEqual(changed["id"], profile["id"])
            self.assertEqual(changed["settings"]["port"], 10809)

    def test_result_and_actions_fit_standard_and_narrow_terminals(self):
        with tempfile.TemporaryDirectory() as directory:
            profile, result = fixture(Store(directory))
            for width in (46, 80, 112):
                with self.subTest(width=width):
                    log = StringIO()
                    ui = Terminal(StringIO("0\n"), log, plain=True, width=width, height=25)
                    result_screen(ui, profile, result, None)
                    self.assertEqual(ui.menu(RESULT_OPTIONS), "0")
                    output = log.getvalue()
                    for marker in ("6.51 Mbps", "367 ms", "9.0 ms", "HTTPS", "打开本次报告", "再测一次", "测量详情"):
                        self.assertIn(marker, output)
                    self.assertLessEqual(len(output.splitlines()), 25)
                    self.assertTrue(all(columns(line) <= width for line in output.splitlines()))
