import io
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class TerminalTests(unittest.TestCase):
    def test_narrow_plain_screen_wraps_chinese_and_lists_one_action_per_line(self):
        from terminal import Terminal, columns

        display = io.StringIO()
        ui = Terminal(io.StringIO("2\n"), display, plain=True, width=34)
        ui.screen("主菜单", "当前线路 示例线路 · Hysteria 2 · SOCKS 10808 · TUN 未知")
        self.assertEqual(ui.menu({"1": "快测当前线路", "2": "切换线路", "0": "退出"}, "1"), "2")
        text = display.getvalue()
        self.assertIn("[1] 快测当前线路\n", text)
        self.assertIn("[2] 切换线路\n", text)
        self.assertNotIn("\x1b", text)
        self.assertTrue(all(columns(line) <= 34 for line in text.splitlines()))
