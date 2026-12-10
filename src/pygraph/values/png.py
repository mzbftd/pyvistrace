"""Minimal PNG encoder (stdlib only) and colormaps for array rendering."""

from __future__ import annotations

import struct
import zlib


def encode_png(width: int, height: int, rows: bytes, channels: int) -> bytes:
    """Encode 8-bit pixel rows (no filter bytes yet) to PNG.

    ``channels`` is 1 (gray), 3 (RGB) or 4 (RGBA).
    """
    color_type = {1: 0, 3: 2, 4: 6}[channels]
    stride = width * channels
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw += rows[y * stride:(y + 1) * stride]

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b""))


# Control points (position, r, g, b); interpolated to 256 entries.
_CMAPS = {
    "viridis": [
        (0.0, 68, 1, 84), (0.13, 71, 44, 122), (0.25, 59, 81, 139), (0.38, 44, 113, 142),
        (0.5, 33, 144, 141), (0.63, 39, 173, 129), (0.75, 92, 200, 99), (0.88, 170, 220, 50),
        (1.0, 253, 231, 37),
    ],
    "gray": [(0.0, 0, 0, 0), (1.0, 255, 255, 255)],
    # blue - white - red, for signed data centred on zero
    "diverging": [
        (0.0, 33, 102, 172), (0.25, 103, 169, 207), (0.5, 247, 247, 247),
        (0.75, 239, 138, 98), (1.0, 178, 24, 43),
    ],
    "magma": [
        (0.0, 0, 0, 4), (0.25, 81, 18, 124), (0.5, 183, 55, 121), (0.75, 252, 137, 97),
        (1.0, 252, 253, 191),
    ],
}

_LUT_CACHE: dict[str, bytes] = {}


def colormap_lut(name: str) -> bytes:
    """256*3 bytes RGB lookup table."""
    if name in _LUT_CACHE:
        return _LUT_CACHE[name]
    pts = _CMAPS.get(name) or _CMAPS["viridis"]
    lut = bytearray()
    for i in range(256):
        t = i / 255
        for j in range(len(pts) - 1):
            p0, p1 = pts[j], pts[j + 1]
            if t <= p1[0] or j == len(pts) - 2:
                span = (p1[0] - p0[0]) or 1
                f = min(max((t - p0[0]) / span, 0.0), 1.0)
                lut += bytes(round(p0[k] + (p1[k] - p0[k]) * f) for k in (1, 2, 3))
                break
    _LUT_CACHE[name] = bytes(lut)
    return _LUT_CACHE[name]


COLORMAPS = tuple(_CMAPS)
