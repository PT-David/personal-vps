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
            "ReadConsoleOutputCharacterW": (w.BOOL, w.HANDLE, w.LPWSTR, w.DWORD, Coord, c.POINTER(w.DWORD)),
            "ReadConsoleOutputAttribute": (w.BOOL, w.HANDLE, c.POINTER(w.WORD), w.DWORD, Coord, c.POINTER(w.DWORD)),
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
        buffer = c.create_unicode_buffer(width)
        attrs = (w.WORD * width)()
        count = w.DWORD()
        rows = []
        for line in range(window.top, window.bottom + 1):
            start = Coord(window.left, line)
            expect(self.console.ReadConsoleOutputCharacterW(self.output, buffer, width, start, c.byref(count)))
            expect(self.console.ReadConsoleOutputAttribute(self.output, attrs, width, start, c.byref(count)))
            cells = [(char, attr) for char, attr in zip(buffer[:], attrs) if not attr & 0x0200]
            rows.append({"text": "".join(char for char, _ in cells).rstrip(),
                         "attributes": [attr for _, attr in cells]})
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
