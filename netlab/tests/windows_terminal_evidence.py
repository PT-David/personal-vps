"""Capture interactive Chinese CLI frames using the Windows ConPTY API."""
import argparse
import ctypes as c
from ctypes import wintypes as w
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import Thread


class Coord(c.Structure):
    _fields_ = [("x", c.c_short), ("y", c.c_short)]


class StartupInfo(c.Structure):
    _fields_ = [
        ("cb", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR),
        *[(name, w.DWORD) for name in ("x", "y", "width", "height", "cols", "rows", "fill", "flags")],
        ("show", w.WORD), ("reserved_count", w.WORD), ("reserved_buffer", c.c_void_p),
        ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE),
    ]


class StartupInfoEx(c.Structure):
    _fields_ = [("startup", StartupInfo), ("attributes", c.c_void_p)]


class ProcessInfo(c.Structure):
    _fields_ = [
        ("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD),
    ]


def functions():
    dll = c.WinDLL("kernel32.dll", use_last_error=True, winmode=0x0800)
    handle_pointer = c.POINTER(w.HANDLE)
    dword_pointer = c.POINTER(w.DWORD)
    size_pointer = c.POINTER(c.c_size_t)
    signatures = {
        "CloseHandle": (w.BOOL, w.HANDLE),
        "CreatePipe": (w.BOOL, handle_pointer, handle_pointer, c.c_void_p, w.DWORD),
        "CreatePseudoConsole": (c.c_long, Coord, w.HANDLE, w.HANDLE, w.DWORD, handle_pointer),
        "ClosePseudoConsole": (None, w.HANDLE),
        "InitializeProcThreadAttributeList": (w.BOOL, c.c_void_p, w.DWORD, w.DWORD, size_pointer),
        "DeleteProcThreadAttributeList": (None, c.c_void_p),
        "UpdateProcThreadAttribute": (w.BOOL, c.c_void_p, w.DWORD, c.c_size_t, c.c_void_p,
                                      c.c_size_t, c.c_void_p, size_pointer),
        "CreateProcessW": (w.BOOL, w.LPCWSTR, w.LPWSTR, c.c_void_p, c.c_void_p, w.BOOL,
                           w.DWORD, c.c_void_p, w.LPCWSTR, c.POINTER(StartupInfo), c.POINTER(ProcessInfo)),
        "ReadFile": (w.BOOL, w.HANDLE, c.c_void_p, w.DWORD, dword_pointer, c.c_void_p),
        "WriteFile": (w.BOOL, w.HANDLE, c.c_void_p, w.DWORD, dword_pointer, c.c_void_p),
        "GetExitCodeProcess": (w.BOOL, w.HANDLE, dword_pointer),
        "WaitForSingleObject": (w.DWORD, w.HANDLE, w.DWORD),
        "TerminateProcess": (w.BOOL, w.HANDLE, w.UINT),
    }
    for name, (result, *arguments) in signatures.items():
        function = getattr(dll, name)
        function.restype = result
        function.argtypes = arguments
    return dll


def expect(result):
    if not result:
        raise c.WinError(c.get_last_error())


def capture(kernel, command, size, commands):
    pseudo = w.HANDLE()
    source, keyboard, display, output = (w.HANDLE() for _ in range(4))
    attributes = None
    initialized = False
    handles = (source, keyboard, display, output)
    process = ProcessInfo()
    worker = None
    chunks = []
    errors = []
    try:
        expect(kernel.CreatePipe(c.byref(source), c.byref(keyboard), None, 0))
        expect(kernel.CreatePipe(c.byref(display), c.byref(output), None, 0))
        result = kernel.CreatePseudoConsole(Coord(*size), source, output, 0, c.byref(pseudo))
        if result:
            raise OSError(f"CreatePseudoConsole: {result & 0xffffffff:#x}")
        for handle in (source, output):
            kernel.CloseHandle(handle)
            handle.value = None

        length = c.c_size_t()
        kernel.InitializeProcThreadAttributeList(None, 1, 0, c.byref(length))
        attributes = c.create_string_buffer(length.value)
        expect(kernel.InitializeProcThreadAttributeList(attributes, 1, 0, c.byref(length)))
        initialized = True
        # PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE and EXTENDED_STARTUPINFO_PRESENT
        expect(kernel.UpdateProcThreadAttribute(attributes, 0, 0x00020016, pseudo, c.sizeof(pseudo), None, None))
        startup = StartupInfoEx()
        startup.startup.cb = c.sizeof(startup)
        startup.attributes = c.cast(attributes, c.c_void_p)
        quoted = c.create_unicode_buffer(subprocess.list2cmdline(command))
        expect(kernel.CreateProcessW(None, quoted, None, None, False, 0x00080000, None, None,
                                     c.byref(startup.startup), c.byref(process)))

        def drain():
            buffer = c.create_string_buffer(8192)
            count = w.DWORD()
            while kernel.ReadFile(display, buffer, len(buffer), c.byref(count), None):
                if not count.value:
                    return
                chunks.append(buffer.raw[:count.value])
            if c.get_last_error() not in {6, 38, 109, 232}:
                errors.append(c.WinError(c.get_last_error()))

        worker = Thread(target=drain, daemon=True)
        worker.start()
        data = b"".join(line.encode("utf-8") + b"\r" for line in commands)
        expect(kernel.WriteFile(keyboard, data, len(data), c.byref(w.DWORD()), None))
        if kernel.WaitForSingleObject(process.process, 15_000) != 0:
            kernel.TerminateProcess(process.process, 1)
            raise TimeoutError(f"Interactive fixture did not return: {command[-1]}")
        exit_code = w.DWORD()
        expect(kernel.GetExitCodeProcess(process.process, c.byref(exit_code)))
    finally:
        if process.thread:
            kernel.CloseHandle(process.thread)
        if process.process:
            kernel.CloseHandle(process.process)
        if initialized:
            kernel.DeleteProcThreadAttributeList(attributes)
        if pseudo:
            kernel.ClosePseudoConsole(pseudo)
        if worker:
            worker.join(timeout=5)
        for handle in handles:
            if handle:
                kernel.CloseHandle(handle)

    transcript = b"".join(chunks)
    if errors:
        raise errors[0]
    return transcript, exit_code.value


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--classic", action="store_true", help="capture a classic Win32 console window instead of a ConPTY stream")
    args = parser.parse_args()
    if os.name != "nt":
        parser.exit(1, "Windows is required for a native ConPTY recording.\n")
    args.output.mkdir(parents=True, exist_ok=True)
    kernel = None if args.classic else functions()
    script = Path(__file__).resolve().with_name("alpha1_cli_evidence.py")
    recordings = []
    cases = [
        ("main", (80, 25), False, ["0"], ("主菜单", "快测当前线路")),
        ("result", (80, 25), False, ["q"], ("正在快测", "本次快测", "6.51 Mbps", "打开本次报告")),
        ("profile", (80, 25), False, ["n", "0"], ("完整档案预览", "本地代理端口")),
        ("history", (108, 30), False, ["0"], ("最近运行", "CS 日常")),
        ("result", (46, 25), True, ["q"], ("本次快测", "打开本次报告")),
    ]
    os.environ.pop("NO_COLOR", None)
    for screen, size, plain, commands, expected in cases:
        name = f"{screen}-{size[0]}x{size[1]}" + ("-plain" if plain else "")
        command = [sys.executable, str(script), screen, "--native-console", "--size", *map(str, size)]
        if plain:
            command.append("--plain")
        recording = {"width": size[0], "height": size[1], "plain": plain, "markers": expected}
        if args.classic:
            classic = args.output / f"{name}-classic.json"
            subprocess.run([*command, "--classic-capture", str(classic), "--keys", *commands],
                           creationflags=subprocess.CREATE_NEW_CONSOLE, timeout=20, check=True)
            capture_data = json.loads(classic.read_text(encoding="utf-8"))
            found = "\n".join(row["text"] for frame in capture_data["frames"] for row in frame["rows"])
            path = classic
            recording["frames"] = len(capture_data["frames"])
            print(f"{name}: recorded {recording['frames']} Win32 console frames")
        else:
            transcript, exit_code = capture(kernel, command, size, commands)
            path = args.output / f"{name}.vt"
            path.write_bytes(transcript)
            found = transcript.decode("utf-8", errors="replace")
            if exit_code:
                raise RuntimeError(f"{name}: child exited with {exit_code}. VT output: {found!r}; see {path}")
            formats = re.findall(rb"\x1b\[([\d;]*)m", transcript)
            foreground = any(parameter in format_codes.split(b";")
                             for format_codes in formats
                             for parameter in (b"31", b"32", b"33", b"36", b"38", b"91", b"92", b"93", b"96"))
            if foreground == plain:
                raise AssertionError(f"{name}: foreground color does not match --plain={plain}; see {path}")
            recording["bytes"] = len(transcript)
            print(f"{name}: recorded {len(transcript)} VT bytes")
        for marker in expected:
            if marker not in found:
                if args.classic:
                    previews = [[row["text"][:100] for row in frame["rows"] if row["text"].strip()][:8]
                                for frame in capture_data["frames"][:3]]
                    print(f"{name}: console_window_visible={capture_data['console_window_visible']}; "
                          f"synthetic rows: {previews!r}")
                raise AssertionError(f"{name}: missing {marker!r}; see {path}")
        recordings.append({**recording, "capture": path.name})
    evidence = {
        "source": "Win32 console screen buffer" if args.classic else "Windows ConPTY / console host VT",
        "captured_utc": datetime.now(timezone.utc).isoformat(),
        "python": sys.version,
        "data": "Synthetic CS profiles and results",
        "recordings": recordings,
    }
    (args.output / "index.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
