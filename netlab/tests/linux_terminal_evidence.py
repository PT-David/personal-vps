"""Record synthetic CLI prototypes and integrated screens from a Linux PTY."""
import argparse
import errno
import fcntl
from html import escape
import os
from pathlib import Path
import pty
import re
import select
import struct
import subprocess
import sys
import termios

from rich.console import Console
from rich.text import Text

PROMPT = b"  > "
RESET_SCREEN = "\033[2J\033[H"

CASES = (
    ("main", 80, 25, False, ["0"]),
    ("result", 80, 25, False, ["d", "4", "0", "6", "0", "0", "0"]),
    ("profile", 80, 25, False, ["n", "f", "带宽", "f", "入口 IP", "0"]),
    ("profiles", 80, 25, False, ["0"]),
    ("history", 112, 30, False, ["0"]),
    ("result", 46, 25, True, ["0"]),
    ("profile", 46, 25, True, ["f", "TUN", "0"]),
    ("environment", 80, 25, False, ["0"]),
    ("backup", 80, 25, False, ["0"]),
    ("delete", 80, 25, False, ["0"]),
    ("error", 80, 25, False, ["0"]),
    ("cancel", 80, 25, False, ["0"]),
)

PROTOTYPES = (
    ("main", 80, 25, False, []),
    ("result", 80, 25, False, []),
    ("profile", 80, 25, False, []),
    ("result", 46, 25, True, []),
    ("profile", 112, 30, False, []),
)


def capture(script, screen, width, height, plain, commands):
    environment = {**os.environ, "TERM": "xterm-256color", "PYTHONIOENCODING": "utf-8"}
    environment.pop("COLUMNS", None)
    environment.pop("LINES", None)
    if plain:
        environment["NO_COLOR"] = "1"
    else:
        environment.pop("NO_COLOR", None)
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", height, width, 0, 0))
    process = subprocess.Popen([sys.executable, str(script), screen], stdin=slave, stdout=slave,
                               stderr=slave, env=environment)
    os.close(slave)
    raw = bytearray()
    pending = b""
    commands = iter(commands)
    try:
        while True:
            if not select.select([master], [], [], 10)[0]:
                raise TimeoutError(f"Fixture is waiting for terminal input: {screen}")
            try:
                data = os.read(master, 8192)
            except OSError as exc:
                if exc.errno != errno.EIO:
                    raise
                break
            if not data:
                break
            raw.extend(data)
            pending += data
            while PROMPT in pending:
                _, pending = pending.split(PROMPT, 1)
                value = next(commands, None)
                if value is None:
                    raise RuntimeError(f"Unexpected prompt after exhausting script: {screen}")
                os.write(master, (value + "\n").encode("utf-8"))
    finally:
        os.close(master)
        if process.poll() is None:
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
    raw = raw.decode("utf-8").replace("\r", "")
    if process.returncode:
        raise RuntimeError(raw)
    colors = bool(re.search(r"\x1b\[[0-9;]*m", raw))
    if colors == plain:
        raise AssertionError(f"Unexpected color mode: {screen} at {width} wide")
    return [frame for frame in raw.split(RESET_SCREEN) if frame.strip()]


def html_fragment(screen, width, height, plain, frames):
    heading = f"{screen}，{width}×{height}，" + ("NO_COLOR" if plain else "ANSI 彩色")
    output = [f"<section><h2>{escape(heading)}</h2><div>"]
    for index, frame in enumerate(frames, 1):
        text = Text.from_ansi(frame)
        rendered_rows = len(text.plain.splitlines())
        if rendered_rows > height:
            raise AssertionError(f"{screen} frame {index} uses {rendered_rows}/{height} rows at width {width}")
        with open(os.devnull, "w") as sink:
            console = Console(record=True, file=sink, width=width)
            console.print(text, end="", soft_wrap=True)
        html = console.export_html(inline_styles=True, code_format="<pre>{code}</pre>")
        content = "\n".join(line.rstrip() for line in html.splitlines())
        output.append(f"<figure><figcaption>画面 {index}，{rendered_rows}/{height} 行</figcaption>{content}</figure>")
    return "".join([*output, "</div></section>"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--prototype", action="store_true")
    args = parser.parse_args()
    title = "NetLab CLI 原型记录" if args.prototype else "NetLab CLI 集成界面记录"
    script = Path(__file__).with_name("alpha1_cli_prototype.py" if args.prototype else "alpha1_cli_evidence.py")
    cases = PROTOTYPES if args.prototype else CASES
    fragments = []
    for screen, width, height, plain, commands in cases:
        frames = capture(script, screen, width, height, plain, commands)
        fragments.append(html_fragment(screen, width, height, plain, frames))
        print(f"{screen} {width}×{height}: {len(frames)} frames")
    args.output.write_text(f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><title>{title}</title>
<style>
body {{ margin: 26px; background: #171e27; color: #e0e9f2; font: 15px/1.5 sans-serif; }}
section div {{ display: flex; flex-wrap: wrap; align-items: flex-start; gap: 16px; }}
figure {{ margin: 0; max-width: 100%; }}
figcaption {{ margin-bottom: 5px; color: #b8cbdc; }}
pre {{ margin: 0; padding: 12px; border: 1px solid #586b7f; border-radius: 6px;
       background: #0d1219; font: 14px/1.4 "DejaVu Sans Mono", "Noto Sans Mono CJK SC", monospace;
       overflow-x: auto; color: #e0e9f2; }}
</style>
<h1>{title}</h1>
<p>Rich 输出采自 Linux 伪终端。所有档案和检测数据均为合成示例。</p>
<main>{''.join(fragments)}</main>
</html>
""", encoding="utf-8")


if __name__ == "__main__":
    main()
