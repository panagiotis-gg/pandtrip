"""Draw the app icons with the standard library alone: a white map pin on a blue background."""

import math
import struct
import zlib
from pathlib import Path

OUTPUT = Path(__file__).resolve().parent.parent / "static" / "icons"
BLUE = (29, 78, 216)
WHITE = (255, 255, 255)
SAMPLES = 3

HEAD_Y = -0.3
HEAD_RADIUS = 0.58
HOLE_RADIUS = 0.24
TIP_Y = 0.95


def is_pin(x, y):
    """Whether a point in a -1 to 1 square falls on the pin: a ring on top of a point."""
    from_head = math.hypot(x, y - HEAD_Y)
    if from_head <= HOLE_RADIUS:
        return False
    if from_head <= HEAD_RADIUS:
        return True
    # The point narrows in a straight line from the head's full width down to the tip.
    if HEAD_Y <= y <= TIP_Y:
        half_width = HEAD_RADIUS * (TIP_Y - y) / (TIP_Y - HEAD_Y)
        return abs(x) <= half_width
    return False


def draw(size, glyph_scale):
    rows = bytearray()
    for row in range(size):
        rows.append(0)
        for column in range(size):
            hits = 0
            for sub_y in range(SAMPLES):
                for sub_x in range(SAMPLES):
                    x = (column + (sub_x + 0.5) / SAMPLES) / size * 2 - 1
                    y = (row + (sub_y + 0.5) / SAMPLES) / size * 2 - 1
                    hits += is_pin(x / glyph_scale, y / glyph_scale)
            mix = hits / SAMPLES**2
            rows.extend(round(b + (w - b) * mix) for b, w in zip(BLUE, WHITE, strict=True))
    return bytes(rows)


def chunk(kind, data):
    body = kind + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))


def write_png(name, size, glyph_scale):
    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(draw(size, glyph_scale), 9))
        + chunk(b"IEND", b"")
    )
    (OUTPUT / name).write_bytes(png)


if __name__ == "__main__":
    OUTPUT.mkdir(exist_ok=True)
    write_png("icon-192.png", 192, 0.66)
    write_png("icon-512.png", 512, 0.66)
    # Maskable icons get cropped to a shape, so the glyph must stay inside the central safe zone.
    write_png("icon-maskable-512.png", 512, 0.5)
    write_png("apple-touch-icon.png", 180, 0.66)
