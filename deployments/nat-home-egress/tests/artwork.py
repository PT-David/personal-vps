"""Draw the toolbar glyph atlas. Developer-only, requires pycairo."""

from math import pi
from pathlib import Path
import cairo

# Coordinates in each 16 pixel tile. Rectangles and circles use explicit primitives.
GLYPHS = {
    "add": [(8, 2, 8, 14), (2, 8, 14, 8)],
    "edit": [(3, 10, 11, 2, 14, 5, 6, 13, 2, 14, 3, 10), (9, 4, 12, 7)],
    "copy": [(6, 6, 14, 14, "box"), (3, 10, 2, 10, 2, 2, 10, 2, 10, 3)],
    "trash": [(2, 4, 14, 4), (6, 2, 10, 2), (4, 5, 5, 14, 11, 14, 12, 5), (8, 7, 8, 11)],
    "list": [(2, 3, 3, 3), (6, 3, 14, 3), (2, 8, 3, 8), (6, 8, 14, 8), (2, 13, 3, 13), (6, 13, 14, 13)],
    "save": [
        (2, 2, 11, 2, 14, 5, 14, 14, 2, 14, 2, 2),
        (5, 2, 5, 6, 10, 6, 10, 2),
        (5, 14, 5, 10, 11, 10, 11, 14),
    ],
    "check": [(6.7, 6.7, 5.4, "o"), (11, 11, 15, 15), (4, 7, 6, 9, 9, 5)],
    "more": [(2, 8, 1, "o"), (8, 8, 1, "o"), (14, 8, 1, "o")],
    "file": [(3, 2, 9, 2, 13, 6, 13, 14, 3, 14, 3, 2), (9, 3, 9, 6, 12, 6), (6, 10, 10, 10)],
    "info": [(8, 8, 6.25, "o"), (8, 8, 8, 11), (8, 5, 8, 5.3)],
    "import": [(8, 2, 8, 10), (5, 7, 8, 10, 11, 7), (2, 10, 2, 14, 14, 14, 14, 10)],
    "export": [(8, 2, 8, 10), (5, 5, 8, 2, 11, 5), (2, 10, 2, 14, 14, 14, 14, 10)],
    "layers": [(1, 5, 8, 1.7, 15, 5, 8, 8.3, 1, 5), (1, 8, 8, 11.3, 15, 8), (1, 11, 8, 14.3, 15, 11)],
    "compare": [(2, 5, 14, 5, 11, 2), (14, 11, 2, 11, 5, 14)],
    "undo": [(5, 2, 2, 5, 5, 8), (2, 5, 10, 5, 13, 7, 13, 11, 11, 13, 7, 13)],
    "help": [(8, 8, 6.4, "o"), (6, 6, 7, 4.8, 9, 4.8, 10, 6, 8, 8, 8, 9), (8, 11.4, 8, 11.5)],
    "links": [(3.2, 8, 2, "o"), (11, 5, 2, "o"), (11, 12, 2, "o"), (3, 8, 9, 5), (3, 8, 9, 12)],
    "folder": [(1.5, 3, 6, 3, 8, 5, 14.5, 5, 14.5, 13, 1.5, 13, 1.5, 3)],
    "pulse": [(1, 9, 4, 9, 7, 2, 10, 14, 12, 8, 15, 8)],
    "route": [
        (1.8, 5, 6, 5, 10, 11, 14, 11),
        (1.8, 11, 6, 11, 10, 5, 14, 5),
        (12, 3, 14, 5, 12, 7),
        (12, 9, 14, 11, 12, 13),
    ],
    "home": [(1.5, 7, 8, 1.8, 14.5, 7), (3, 7, 3, 14, 6.5, 14, 6.5, 10, 9.5, 10, 9.5, 14, 13, 14, 13, 7)],
    "sliders": [
        (2, 4, 5, 4),
        (9, 4, 14, 4),
        (2, 12, 8, 12),
        (12, 12, 14, 12),
        (7, 4, 2, "o"),
        (10, 12, 2, "o"),
    ],
    "search": [(7, 7, 5.2, "o"), (11, 11, 14, 14)],
    "up": [(3, 10, 8, 5, 13, 10)],
    "down": [(3, 6, 8, 11, 13, 6)],
}


def draw():
    colors = ["#35546c", "#006b60", "#ffffff", "#a12e28", "#8997a4"]
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 20 * len(GLYPHS), 20 * len(colors))
    ctx = cairo.Context(surface)
    ctx.set_line_width(1.5)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    for y, color in enumerate(colors):
        ctx.set_source_rgb(*(b / 255 for b in bytes.fromhex(color[1:])))
        for x, paths in enumerate(GLYPHS.values()):
            ctx.save()
            ctx.translate(20 * x, 20 * y + 2)
            for shape in paths:
                if shape[-1] == "box":
                    a, b, c, d, _ = shape
                    ctx.rectangle(a, b, c - a, d - b)
                elif shape[-1] == "o":
                    ctx.new_sub_path()
                    ctx.arc(*shape[:-1], 0, 2 * pi)
                else:
                    ctx.move_to(*shape[:2])
                    for pos in range(2, len(shape), 2):
                        ctx.line_to(*shape[pos : pos + 2])
                ctx.stroke()
            ctx.restore()
    surface.write_to_png(str(Path(__file__).resolve().parents[1] / "client/images/tools.png"))


if __name__ == "__main__":
    draw()
