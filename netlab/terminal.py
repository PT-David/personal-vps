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

    def __init__(self, source=None, destination=None, *, plain=False, interactive=None, width=None, height=None):
        self.source = sys.stdin if source is None else source
        self.destination = sys.stdout if destination is None else destination
        live = self.source.isatty() and self.destination.isatty()
        self.interactive = live if interactive is None else interactive
        self.width_override = width
        self.height_override = height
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
        return max(12, min(132, available - (0 if self.width_override else 1)))

    @property
    def height(self):
        return self.height_override or shutil.get_terminal_size((80, 25)).lines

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
        self.write(f"NetLab   {title}", "heading", indent=2)
        self.write("-" * (min(56, self.width) - 4), indent=2)
        if subtitle:
            self.write(subtitle, indent=2)
        if notice:
            self.write(notice, "warn", indent=2)
        self.write()

    def section(self, title):
        self.write()
        self.write(title, "heading", indent=2)

    def field(self, title, value):
        size = max(18, columns(title))
        if self.width < size + 16:
            self.write(title, "heading", indent=2)
            self.write(value, indent=4)
            return
        lines = iter(split_lines(value, self.width - size - 4))
        self.write(title + " " * (size - columns(title) + 2) + next(lines, ""), indent=2)
        for line in lines:
            self.write(line, indent=size + 4)

    def fields(self, entries):
        entries = list(entries)
        half = (self.width - 6) // 2
        label_width = max((columns(label) for label, _ in entries), default=0)
        if self.width < 50 or any(label_width + columns(str(value)) + 2 > half for _, value in entries):
            for label, value in entries:
                self.field(label, value)
            return
        for index in range(0, len(entries), 2):
            cells = [label + " " * (label_width - columns(label) + 2) + str(value)
                     for label, value in entries[index:index + 2]]
            if len(cells) == 2:
                cells[0] += " " * (half - columns(cells[0]) + 2)
            self.write("".join(cells), indent=2)

    def table(self, headers, rows, *, card_below=54):
        rows = [[str(value) for value in row] for row in rows]
        if not rows:
            return
        sizes = [max(columns(name), *(columns(row[index]) for row in rows))
                 for index, name in enumerate(headers)]
        space = self.width - 2 * len(sizes)
        minimums = [max(columns(name), min(size, 6)) for name, size in zip(headers, sizes)]
        if self.width >= card_below and sum(minimums) <= space:
            flexible = [i for i, name in enumerate(headers) if name in {"档案名称", "线路", "协议", "字段", "当前值", "纳入依据"}]
            while sum(sizes) > space:
                options = [i for i in flexible if sizes[i] > minimums[i]] or list(range(len(sizes)))
                index = max(options, key=lambda i: sizes[i] - minimums[i])
                sizes[index] -= 1
            for row, role in [(headers, "heading"), *((row, None) for row in rows)]:
                cells = [list(split_lines(value, size)) for value, size in zip(row, sizes)]
                for line in range(max(map(len, cells))):
                    values = [cell[line] if line < len(cell) else "" for cell in cells]
                    self.write("  ".join(value + " " * (size - columns(value))
                                         for value, size in zip(values, sizes)).rstrip(), role, indent=2)
            return
        for row in rows:
            self.write(f"{row[0]}  {row[1]}", "heading", indent=2)
            for title, value in zip(headers[2:], row[2:]):
                self.field(title, value)
            self.write()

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
            if not self.source.isatty():
                self.destination.write("\n")
            entered = line.strip()
            if back and entered == ":q":
                raise Back
            try:
                return convert(entered if entered else default)
            except ValueError as error:
                self.write(str(error), "warn", indent=2)

    def menu(self, choices, default="0", *, label="选择", compact=False):
        row = ""
        for key, title in choices.items():
            item = f"[{key}] {title}"
            if row and (not compact or columns(row) + columns(item) + 4 > self.width - 2):
                self.write(row, "action", indent=2)
                row = ""
            row = f"{row}    {item}" if row else item
        if row:
            self.write(row, "action", indent=2)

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
