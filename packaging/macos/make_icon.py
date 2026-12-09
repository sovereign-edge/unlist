"""Draw the app icon (an atomic starburst with a redaction bar struck across it) as a 1024px PNG.

Pure standard library, so the build needs no image package: shapes are signed-distance
rounded rectangles and round-ended lines, anti-aliased by coverage, written as a PNG by
hand. build.sh turns the PNG into an .icns with sips and iconutil.

    python make_icon.py out.png
"""

from __future__ import annotations

import struct
import sys
import zlib

SIZE = 1024
BODY = (100.0, 100.0, 924.0, 924.0)  # Apple's icon grid: an 824px tile on a 1024 canvas
RADIUS = 185.0
UNIT = (BODY[2] - BODY[0]) / 32.0  # the mark is drawn on a 32-unit grid

TILE = (0x2F, 0xB3, 0xA8)  # turquoise enamel, flat
CREAM = (0xFD, 0xF6, 0xE3)
MUSTARD = (0xF2, 0xC1, 0x4E)
INK = (0x16, 0x20, 0x22)


def u(v: float) -> float:
    return BODY[0] + v * UNIT


def coverage(px: float, py: float, box: tuple[float, float, float, float], r: float) -> float:
    """How much of the pixel centred at (px, py) lies inside the rounded rectangle."""
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    qx = abs(px - cx) - ((x1 - x0) / 2 - r)
    qy = abs(py - cy) - ((y1 - y0) / 2 - r)
    outside = (max(qx, 0.0) ** 2 + max(qy, 0.0) ** 2) ** 0.5
    d = outside + min(max(qx, qy), 0.0) - r
    return min(1.0, max(0.0, 0.5 - d))


def stroke(px: float, py: float, a: tuple[float, float], b: tuple[float, float], r: float) -> float:
    """Coverage of a line from a to b with round ends, r thick either side. A dot when a == b."""
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0.0 else min(1.0, max(0.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    d = ((px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2) ** 0.5 - r
    return min(1.0, max(0.0, 0.5 - d))


def pt(x: float, y: float) -> tuple[float, float]:
    return (u(x), u(y))


# The mark on its 32-unit grid: three rays through the centre, a dot on each tip, and the
# redaction bar struck across the middle. Back to front.
RAYS = [(pt(16, 5), pt(16, 27)), (pt(6.5, 9.5), pt(25.5, 22.5)), (pt(25.5, 9.5), pt(6.5, 22.5))]
DOTS = [end for ray in RAYS for end in ray]
BAR = ((u(5.5), u(13.0), u(26.5), u(19.0)), 1.6 * UNIT)
MARK = (u(4.0), u(3.0), u(28.0), u(29.0))  # nothing but the tile is drawn outside this


def render() -> bytes:
    rows = bytearray()
    for y in range(SIZE):
        rows.append(0)  # PNG filter type: none
        py = y + 0.5
        for x in range(SIZE):
            px = x + 0.5
            alpha = coverage(px, py, BODY, RADIUS)
            if alpha <= 0.0:
                rows += b"\x00\x00\x00\x00"
                continue
            r, g, b = TILE
            if MARK[0] <= px <= MARK[2] and MARK[1] <= py <= MARK[3]:
                layers = [(max(stroke(px, py, p, q, 0.9 * UNIT) for p, q in RAYS), CREAM)]
                layers.append((max(stroke(px, py, p, p, 1.7 * UNIT) for p in DOTS), MUSTARD))
                layers.append((coverage(px, py, *BAR), INK))
                for a, colour in layers:
                    if a > 0.0:
                        r = r + (colour[0] - r) * a
                        g = g + (colour[1] - g) * a
                        b = b + (colour[2] - b) * a
            rows += bytes((round(r), round(g), round(b), round(alpha * 255)))
    return bytes(rows)


def chunk(kind: bytes, data: bytes) -> bytes:
    body = kind + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))


def png(pixels: bytes) -> bytes:
    header = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 6, 0, 0, 0)  # 8-bit RGBA
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(pixels, 9))
        + chunk(b"IEND", b"")
    )


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "icon-1024.png"
    with open(out, "wb") as fh:
        fh.write(png(render()))
    print(out)
