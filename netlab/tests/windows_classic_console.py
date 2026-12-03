"""Read visible cells and send fixture keys in a classic Win32 console."""
import ctypes as c
from ctypes import wintypes as w
import json
import sys


class Coord(c.Structure):
    _fields_ = [("x", c.c_short), ("y", c.c_short)]


class Rect(c.Structure):
    _fields_ = [(field, c.c_short) for field in ("left", "top", "right", "bottom")]


class BufferInfo(c.Structure):
    _fields_ = [("size", Coord), ("cursor", Coord), ("attributes", w.WORD),
                ("window", Rect), ("maximum", Coord)]


class ConsoleChar(c.Union):
    _fields_ = [("utf16", c.c_uint16), ("ansi", c.c_char)]


class CharInfo(c.Structure):
    _fields_ = [("char", ConsoleChar), ("attributes", w.WORD)]


def decode_row(cells):
    # Trailing cells belong to the previous full-width glyph, and may repeat it.
    characters = "".join(chr(cell.char.utf16 or 32) for cell in cells if not cell.attributes & 0x0200)
    return characters.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace").rstrip()


class KeyEvent(c.Structure):
    _fields_ = [("down", w.BOOL), ("repeat", w.WORD), ("virtual_key", w.WORD),
                ("scan_code", w.WORD), ("character", w.WCHAR), ("modifiers", w.DWORD)]


class InputRecord(c.Structure):
    _fields_ = [("event_type", w.WORD), ("event", KeyEvent)]


def expect(result):
    if not result:
        raise c.WinError(c.get_last_error())


def bind_console_streams():
    """Use the attached console even when the launcher inherits redirected stdio."""
    import msvcrt

    kernel = c.WinDLL("kernel32.dll", use_last_error=True, winmode=0x0800)
    kernel.GetConsoleMode.argtypes = [w.HANDLE, c.POINTER(w.DWORD)]
    kernel.GetConsoleMode.restype = w.BOOL
    kernel.SetStdHandle.argtypes = [w.DWORD, w.HANDLE]
    kernel.SetStdHandle.restype = w.BOOL

    source = open("CONIN$", "r", encoding="utf-8")
    display = open("CONOUT$", "w", encoding="utf-8", buffering=1)
    input_handle = msvcrt.get_osfhandle(source.fileno())
    output_handle = msvcrt.get_osfhandle(display.fileno())
    for handle in (input_handle, output_handle):
        expect(kernel.GetConsoleMode(handle, c.byref(w.DWORD())))
    for slot, handle in ((-10, input_handle), (-11, output_handle), (-12, output_handle)):
        expect(kernel.SetStdHandle(slot, handle))
    sys.stdin = sys.__stdin__ = source
    sys.stdout = sys.__stdout__ = display
    sys.stderr = sys.__stderr__ = display


class RecordingInput:
    def __init__(self, path, width, height, commands):
        self.path = path
        self.commands = iter(commands)
        self.frames = []
        self.console = c.WinDLL("kernel32.dll", use_last_error=True, winmode=0x0800)
        signatures = {
            "GetStdHandle": (w.HANDLE, w.DWORD),
            "GetConsoleScreenBufferInfo": (w.BOOL, w.HANDLE, c.POINTER(BufferInfo)),
            "GetConsoleWindow": (w.HWND,),
            "GetConsoleMode": (w.BOOL, w.HANDLE, c.POINTER(w.DWORD)),
            "SetConsoleScreenBufferSize": (w.BOOL, w.HANDLE, Coord),
            "SetConsoleWindowInfo": (w.BOOL, w.HANDLE, w.BOOL, c.POINTER(Rect)),
            "ReadConsoleOutputW": (w.BOOL, w.HANDLE, c.POINTER(CharInfo), Coord, Coord, c.POINTER(Rect)),
            "WriteConsoleInputW": (w.BOOL, w.HANDLE, c.POINTER(InputRecord), w.DWORD, c.POINTER(w.DWORD)),
        }
        for name, (result, *arguments) in signatures.items():
            function = getattr(self.console, name)
            function.restype = result
            function.argtypes = arguments
        self.output = self.console.GetStdHandle(-11)
        self.input = self.console.GetStdHandle(-10)
        actual = BufferInfo()
        expect(self.console.GetConsoleScreenBufferInfo(self.output, c.byref(actual)))
        if actual.size.x < width or actual.size.y < height:
            expect(self.console.SetConsoleScreenBufferSize(
                self.output, Coord(max(width, actual.size.x), max(height, actual.size.y))))
        window = Rect(0, 0, width - 1, height - 1)
        expect(self.console.SetConsoleWindowInfo(self.output, True, c.byref(window)))
        expect(self.console.SetConsoleScreenBufferSize(self.output, Coord(width, height)))
        user = c.WinDLL("user32.dll", use_last_error=True, winmode=0x0800)
        user.IsWindowVisible.argtypes = [w.HWND]
        user.IsWindowVisible.restype = w.BOOL
        self.window_visible = bool(user.IsWindowVisible(self.console.GetConsoleWindow()))

    def isatty(self):
        return sys.stdin.isatty()

    def snapshot(self):
        actual = BufferInfo()
        mode = w.DWORD()
        expect(self.console.GetConsoleScreenBufferInfo(self.output, c.byref(actual)))
        expect(self.console.GetConsoleMode(self.output, c.byref(mode)))
        window = actual.window
        width = window.right - window.left + 1
        height = window.bottom - window.top + 1
        region = Rect(window.left, window.top, window.right, window.bottom)
        buffer = (CharInfo * (width * height))()
        expect(self.console.ReadConsoleOutputW(self.output, buffer, Coord(width, height), Coord(0, 0),
                                               c.byref(region)))
        if (region.left, region.top, region.right, region.bottom) != (window.left, window.top,
                                                                     window.right, window.bottom):
            raise RuntimeError("Win32 clipped the captured console viewport")
        rows = []
        for index in range(height):
            cells = buffer[index * width:(index + 1) * width]
            rows.append({"text": decode_row(cells), "attributes": [cell.attributes for cell in cells]})
        self.frames.append({"width": width, "height": len(rows), "vt_enabled": bool(mode.value & 4), "rows": rows})
        self.path.write_text(json.dumps({"source": "Win32 console screen buffer",
                                        "console_window_visible": self.window_visible,
                                        "frames": self.frames},
                                       indent=2, ensure_ascii=False), encoding="utf-8")

    def readline(self):
        self.snapshot()
        keys = next(self.commands) + "\r"
        records = (InputRecord * len(keys))(*(InputRecord(1, KeyEvent(
            True, 1, ord(char.upper()), 0, char, 0)) for char in keys))
        actual = w.DWORD()
        expect(self.console.WriteConsoleInputW(self.input, records, len(records), c.byref(actual)))
        if actual.value != len(records):
            raise OSError("Fixture keystrokes were not all written")
        return sys.stdin.readline()
