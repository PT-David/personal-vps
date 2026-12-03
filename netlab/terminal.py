"""Readable terminal screens using the standard Windows console and VT APIs."""
import os
import shutil
import sys
from unicodedata import category, east_asian_width


class Back(Exception):
    """Leave the current screen without saving."""


def cell_width(char):
    if category(char) in {"Mn", "Me", "Cf"}:
        return 0
    return 2 if east_asian_width(char) in {"W", "F"} else 1


def columns(text):
    return sum(cell_width(char) for char in text)


def split_lines(text, width):
    for raw in str(text).split("\n"):
        line, used = [], 0
        for char in raw:
            if category(char) == "Cc":
                char = " "
            size = cell_width(char)
            if used + size > width and line:
                yield "".join(line).rstrip()
                line, used = [], 0
            line.append(char)
            used += size
        yield "".join(line).rstrip()


def windows_console():
    import ctypes as c
    from ctypes import wintypes as w

    kernel = c.WinDLL("kernel32.dll", winmode=0x0800)
    kernel.GetStdHandle.argtypes = [w.DWORD]
    kernel.GetStdHandle.restype = w.HANDLE
    output = kernel.GetStdHandle(-11)
    kernel.GetConsoleMode.argtypes = [w.HANDLE, c.POINTER(w.DWORD)]
    kernel.SetConsoleMode.argtypes = [w.HANDLE, w.DWORD]
    mode = w.DWORD()
    if not kernel.GetConsoleMode(output, c.byref(mode)):
        return False, None
    if kernel.SetConsoleMode(output, mode.value | 4):  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
        return True, None

    class Coord(c.Structure):
        _fields_ = [("x", c.c_short), ("y", c.c_short)]

    class Rect(c.Structure):
        _fields_ = [(name, c.c_short) for name in ("left", "top", "right", "bottom")]

    class BufferInfo(c.Structure):
        _fields_ = [("size", Coord), ("cursor", Coord), ("attributes", w.WORD),
                    ("window", Rect), ("max_size", Coord)]

    kernel.GetConsoleScreenBufferInfo.argtypes = [w.HANDLE, c.POINTER(BufferInfo)]
    kernel.FillConsoleOutputCharacterW.argtypes = [w.HANDLE, w.WCHAR, w.DWORD, Coord, c.POINTER(w.DWORD)]
    kernel.SetConsoleCursorPosition.argtypes = [w.HANDLE, Coord]

    def clear():
        info = BufferInfo()
        if kernel.GetConsoleScreenBufferInfo(output, c.byref(info)):
            origin = Coord(0, info.window.top)
            count = info.size.x * (info.window.bottom - info.window.top + 1)
            kernel.FillConsoleOutputCharacterW(output, " ", count, origin, c.byref(w.DWORD()))
            kernel.SetConsoleCursorPosition(output, origin)

    return False, clear


class Terminal:
    PALETTE = {"heading": "1;36", "action": "36", "ok": "1;32", "warn": "1;33", "error": "1;31"}

    def __init__(self, source=None, destination=None, *, plain=False, interactive=None, width=None):
        self.source = sys.stdin if source is None else source
        self.destination = sys.stdout if destination is None else destination
        live = self.source.isatty() and self.destination.isatty()
        self.interactive = live if interactive is None else interactive
        self.width_override = width
        self.vt = False
        self.legacy_clear = None
        if live and self.interactive:
            if os.name == "nt":
                try:
                    self.vt, self.legacy_clear = windows_console()
                except (AttributeError, OSError):
                    pass
            else:
                self.vt = os.environ.get("TERM") != "dumb"
        self.colors = self.vt and not plain and "NO_COLOR" not in os.environ
        self.screen_seen = False

    @property
    def width(self):
        available = self.width_override or shutil.get_terminal_size((80, 25)).columns
        return max(12, min(88, available - (0 if self.width_override else 1)))

    def write(self, message="", role=None, *, indent=0):
        prefix = " " * indent
        color = self.PALETTE.get(role) if self.colors else None
        for line in split_lines(message, self.width - indent):
            print(prefix + (f"\033[{color}m{line}\033[0m" if color else line), file=self.destination, flush=True)

    def screen(self, title, subtitle=None, notice=None):
        if self.vt:
            self.destination.write("\033[2J\033[H")
        elif self.legacy_clear:
            self.legacy_clear()
        elif self.screen_seen:
            self.write()
        self.screen_seen = True
        self.write(f"NetLab  /  {title}", "heading", indent=2)
        self.write("-" * (min(48, self.width) - 4), indent=2)
        if subtitle:
            self.write(subtitle, indent=2)
        if notice:
            self.write(notice, "warn", indent=2)
        self.write()

    def section(self, title):
        self.write()
        self.write(title, "heading", indent=2)

    def field(self, title, value):
        self.write(f"{title}  {value}", indent=2)

    def ask(self, label, default="", convert=str, *, back=False):
        while True:
            prompt = f"{label} [{default or '回车跳过'}]"
            if back:
                prompt += "  :q 返回"
            self.write(prompt, indent=2)
            self.destination.write("  > ")
            self.destination.flush()
            try:
                line = self.source.readline()
            except KeyboardInterrupt:
                if back:
                    raise Back from None
                raise
            if not line:
                raise EOFError
            entered = line.strip()
            if back and entered == ":q":
                raise Back
            try:
                return convert(entered if entered else default)
            except ValueError as error:
                self.write(str(error), "warn", indent=2)

    def menu(self, choices, default="0", *, label="选择"):
        for key, title in choices.items():
            self.write(f"[{key}] {title}", "action", indent=2)

        def validate(key):
            key = key.lower()
            if key not in choices:
                raise ValueError("请输入菜单中列出的选项。")
            return key

        return self.ask(label, default, validate)

    def choose(self, label, options, default=None, *, back=True):
        keys = list(options)
        choices = {str(index): options[key] for index, key in enumerate(keys, 1)}
        if back:
            choices["0"] = "返回"
        if not keys:
            raise Back
        index = self.menu(choices, str(keys.index(default) + 1) if default in keys else ("0" if back else "1"),
                          label=label)
        if index == "0":
            raise Back
        return keys[int(index) - 1]


if __name__ == "__main__":
    terminal = Terminal(plain=True, width=40)
    terminal.screen("主菜单", "演示线路 · Hysteria 2 · SOCKS 10808\nTUN 未知 · 节点未核验")
    terminal.menu({"1": "快测当前线路", "2": "切换线路", "3": "历史与报告", "0": "退出"}, "0")
