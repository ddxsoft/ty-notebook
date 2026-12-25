"""Generate crisp Taiyi Notebook geometric emblem icons (PNG + multi-size ICO) using Python stdlib only."""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

ASSETS_DIR = Path(__file__).resolve().parents[1] / "assets"


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _encode_rgba_png(width: int, height: int, pixels: bytearray) -> bytes:
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)  # filter type 0 (None)
        raw.extend(pixels[y * stride : (y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=9)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def _render_icon(size: int) -> bytes:
    """Render a warm ink/paper Taiyi Notebook geometric emblem at `size x size`."""
    pixels = bytearray(size * size * 4)
    cx = (size - 1) / 2.0
    cy = (size - 1) / 2.0
    radius = size * 0.45
    corner = size * 0.22
    half = size * 0.46

    for y in range(size):
        for x in range(size):
            dx = abs(x - cx)
            dy = abs(y - cy)
            # Rounded square SDF
            qx = max(dx - (half - corner), 0.0)
            qy = max(dy - (half - corner), 0.0)
            dist = math.hypot(qx, qy) - corner
            if dist > 0.75:
                continue

            alpha = 255 if dist < -0.75 else int(max(0.0, min(1.0, (0.75 - dist) / 1.5)) * 255)
            # Deep ink-indigo gradient background (#1E293B -> #0F172A)
            t = y / max(1, size - 1)
            r = int(30 * (1 - t) + 15 * t)
            g = int(41 * (1 - t) + 23 * t)
            b = int(59 * (1 - t) + 42 * t)

            # Warm gold Taiyi ring + vertical bookmark bar (#F59E0B / #FDE68A)
            ring_d = abs(math.hypot(x - cx, y - cy) - radius * 0.56)
            bar_w = size * 0.065
            in_top_bar = abs(y - (cy - radius * 0.36)) <= bar_w * 0.65 and abs(x - cx) <= radius * 0.48
            in_stem = abs(x - cx) <= bar_w * 0.65 and (cy - radius * 0.36) <= y <= (cy + radius * 0.48)
            in_dot = math.hypot(x - cx, y - (cy + radius * 0.14)) <= size * 0.095

            if ring_d <= size * 0.045:
                r, g, b = 245, 180, 65
            if in_top_bar or in_stem:
                r, g, b = 250, 245, 232
            if in_dot:
                r, g, b = 245, 158, 11

            idx = (y * size + x) * 4
            pixels[idx] = r
            pixels[idx + 1] = g
            pixels[idx + 2] = b
            pixels[idx + 3] = alpha

    return _encode_rgba_png(size, size, pixels)


def _encode_ico(frames: list[tuple[int, bytes]]) -> bytes:
    header = struct.pack("<HHH", 0, 1, len(frames))
    entries = bytearray()
    offset = 6 + 16 * len(frames)
    body = bytearray()
    for size, png_bytes in frames:
        dim = 0 if size >= 256 else size
        entries.extend(
            struct.pack(
                "<BBBBHHII",
                dim,
                dim,
                0,
                0,
                1,
                32,
                len(png_bytes),
                offset,
            )
        )
        body.extend(png_bytes)
        offset += len(png_bytes)
    return header + bytes(entries) + bytes(body)


def main() -> None:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    png_256 = _render_icon(256)
    (ASSETS_DIR / "icon.png").write_bytes(png_256)

    ico_frames = [(sz, _render_icon(sz)) for sz in (16, 32, 48, 256)]
    (ASSETS_DIR / "icon.ico").write_bytes(_encode_ico(ico_frames))
    print(f"Generated {ASSETS_DIR / 'icon.png'} and {ASSETS_DIR / 'icon.ico'}")


if __name__ == "__main__":
    main()
