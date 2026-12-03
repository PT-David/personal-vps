"""Shared Rich terminal components with a plain fallback and native screen clearing."""
import os
import shutil
import sys
from unicodedata import category, east_asian_width

try:
    from rich import box
    from rich.console import Console
    from rich.padding import Padding
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
except ImportError:
    Console = None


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
    MARGIN = 2
    PALETTE = {"heading": "bold cyan", "action": "cyan", "ok": "bold green",
               "warn": "bold yellow", "error": "bold red"}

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
        self.console = Console(file=self.destination, force_terminal=self.colors, legacy_windows=False,
                               markup=False, emoji=False, highlight=False) if Console else None
        self.screen_seen = False
        self.last_line_blank = True

    @property
    def width(self):
        available = self.width_override or shutil.get_terminal_size((80, 25)).columns - 1
        return max(12, min(132, available))

    @property
    def height(self):
        return self.height_override or shutil.get_terminal_size((80, 25)).lines

    @property
    def label_width(self):
        return min(18, max(6, self.width // 3))

    @staticmethod
    def clean(message):
        return "".join(c if c == "\n" or category(c) != "Cc" else " " for c in str(message))

    def text(self, message, role=None):
        return Text(self.clean(message), style=self.PALETTE.get(role, ""))

    def render(self, item, indent=0):
        self.console.width = self.width
        self.console.height = self.height
        if indent:
            item = Padding(item, (0, 0, 0, indent), expand=False)
        self.console.print(item)
        self.destination.flush()
        self.last_line_blank = False

    def write(self, message="", role=None, *, indent=0):
        if self.console is not None:
            if message == "":
                self.console.print()
                self.destination.flush()
                self.last_line_blank = True
            else:
                self.render(self.text(message, role), indent)
            return
        for line in split_lines(message, max(1, self.width - indent)):
            print(" " * indent + line, file=self.destination, flush=True)
            self.last_line_blank = not line

    def screen(self, title, subtitle=None, notice=None):
        if self.vt:
            self.destination.write("\033[2J\033[H")
        elif self.legacy_clear:
            self.legacy_clear()
        elif self.screen_seen:
            self.write()
            self.write("=" * min(44, self.width - 2), indent=self.MARGIN)
        self.screen_seen = True
        name = f"NetLab  /  {title}"
        if self.console is not None:
            self.render(Panel(self.text(name, "heading"), border_style="cyan",
                              box=box.ROUNDED if self.colors else box.ASCII, padding=(0, 1)))
        else:
            self.write(name, "heading", indent=self.MARGIN)
            self.write("-" * min(44, self.width - 2), indent=self.MARGIN)
        if subtitle:
            self.write(subtitle, indent=self.MARGIN)
        if notice:
            self.write(notice, "warn", indent=self.MARGIN)

    def section(self, title):
        self.write()
        self.write(title, "heading", indent=self.MARGIN)

    def field(self, title, value):
        self.fields(((title, value),))

    def fields(self, entries):
        if self.console is not None and self.width >= 24:
            grid = Table.grid(padding=(0, 2))
            grid.add_column(width=self.label_width, style="cyan")
            grid.add_column()
            for label, value in entries:
                grid.add_row(self.text(label), self.text(value))
            self.render(grid, self.MARGIN)
            return
        for label, value in entries:
            self.write(f"{label}：{value}", indent=self.MARGIN)

    def text_lines(self, message, *, width=None):
        width = width or self.width - self.MARGIN
        if self.console is None:
            return len(list(split_lines(message, width)))
        self.console.width = self.width
        return len(self.console.render_lines(self.text(message), self.console.options.update(
            width=width, height=None), pad=False))

    def field_lines(self, label, value):
        """Count the rows used by a field when allocating a page."""
        if self.console is None or self.width < 24:
            return self.text_lines(f"{label}：{value}")
        available = self.width - self.label_width - self.MARGIN * 2
        return max(self.text_lines(label, width=self.label_width), self.text_lines(value, width=available))

    def table(self, headers, rows, *, card_below=54, numeric=()):
        rows = list(rows)
        if not rows:
            return
        if self.console is not None and self.width >= card_below:
            table = Table(box=box.SIMPLE_HEAD if self.colors else box.ASCII2, padding=(0, 1),
                          pad_edge=False, header_style="bold cyan", border_style="dim", show_edge=False)
            for name in headers:
                table.add_column(name, justify="right" if name in numeric else "left",
                                 min_width=columns(name))
            for row in rows:
                table.add_row(*(self.text(value) for value in row))
            self.render(table, self.MARGIN)
            return
        for row in rows:
            self.write(f"{row[0]}  {row[1]}", "heading", indent=self.MARGIN)
            self.fields(zip(headers[2:], row[2:]))
            self.write()

    def ask(self, label, default="", convert=str, *, back=False):
        while True:
            prompt = f"{label} [{default or '回车跳过'}]"
            if back:
                prompt += "  :q 返回"
            self.write(prompt, indent=self.MARGIN)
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
                self.write(str(error), "warn", indent=self.MARGIN)

    def menu(self, choices, default="0", *, label="选择", compact=False, direct=()):
        # Legacy callers may still pass 'compact'. Actions always occupy individual rows.
        if not self.last_line_blank:
            self.write()
        primary = [(key, title) for key, title in choices.items() if key not in {"0", "q"}]
        navigation = [(key, title) for key, title in choices.items() if key in {"0", "q"}]
        for key, title in primary:
            self.write(f"[{key}] {title}", "action", indent=self.MARGIN)
        if primary and navigation:
            self.write()
        for key, title in navigation:
            self.write(f"[{key}] {title}", indent=self.MARGIN)

        def validate(key):
            key = key.lower()
            if key not in choices and key not in direct:
                raise ValueError("请输入本页列出的选项。")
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
