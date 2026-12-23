#!/usr/bin/env python3
"""生成 agyctl 走势图专用极小 TrueType 字体 assets/agyctl-bars.ttf。

字形共 16 个：
  - glyph 0：.notdef 占位
  - glyph 1（U+F5000）：零值暗线（高 70）
  - glyph 2..15（U+F5001..U+F500E）：14 档高度柱子（宽 500 / advance 600，右侧留缝）

固定时间戳 3880763690（Mac epoch），保证每次生成与 assets/agyctl-bars.ttf 一字节不差。
"""
import os
import struct
import sys

DEFAULT_BASE = 0xF5000
LEVELS = 14
FIXED_TIMESTAMP = 3880763690
Y_BOTTOM = -100
TOTAL_HEIGHT = 924
BAR_WIDTH = 500
BASELINE_HEIGHT = 70
ADVANCE_WIDTH = 600
DEFAULT_OUT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "assets",
    "agyctl-bars.ttf",
)


def _encode_rect_glyph(rect):
    if not rect:
        return b""
    x0, y0, x1, y1 = rect
    points = [(x0, y0), (x0, y1), (x1, y1), (x1, y0)]
    data = struct.pack(">hhhhh", 1, x0, y0, x1, y1)
    data += struct.pack(">HH", 3, 0)
    data += bytes([1] * 4)
    for axis in (0, 1):
        prev = 0
        for pt in points:
            data += struct.pack(">h", pt[axis] - prev)
            prev = pt[axis]
    return data + b"\x00" * (-len(data) % 4)


def _checksum(buf):
    padded = buf + b"\x00" * (-len(buf) % 4)
    return sum(struct.unpack(f">{len(padded) // 4}I", padded)) & 0xFFFFFFFF


def _build_name_table():
    entries = {
        1: "agyctl bars",
        2: "Regular",
        3: "agyctl bars 1",
        4: "agyctl bars",
        5: "Version 1.0",
        6: "agyctl-bars",
    }
    records = bytearray()
    strings = bytearray()
    for name_id, text in entries.items():
        encoded = text.encode("utf-16-be")
        records += struct.pack(">HHHHHH", 3, 1, 0x409, name_id, len(encoded), len(strings))
        strings += encoded
    return struct.pack(">HHH", 0, len(entries), 6 + len(records)) + bytes(records) + bytes(strings)


def build_bars_ttf(base=DEFAULT_BASE, levels=LEVELS, timestamp=FIXED_TIMESTAMP):
    """生成走势图 TTF 二进制字节串。"""
    rects = [None, (0, Y_BOTTOM, BAR_WIDTH, Y_BOTTOM + BASELINE_HEIGHT)]
    for k in range(1, levels + 1):
        rects.append((0, Y_BOTTOM, BAR_WIDTH, Y_BOTTOM + round(TOTAL_HEIGHT * k / levels)))

    glyphs = [_encode_rect_glyph(r) for r in rects]
    num_glyphs = len(glyphs)
    offsets = [0]
    for g in glyphs:
        offsets.append(offsets[-1] + len(g))

    # 空的 BMP cmap 表（format 4）兼容旧解析器；format 12 映射私用区 U+F5000..U+F500E
    cmap_fmt4 = struct.pack(">HHHHHHH", 4, 24, 0, 2, 2, 0, 0) + struct.pack(">HHHHH", 0xFFFF, 0, 0xFFFF, 1, 0)
    cmap_fmt12 = struct.pack(">HHIII", 12, 0, 28, 0, 1) + struct.pack(">III", base, base + num_glyphs - 2, 1)

    panose = bytes([2, 0, 5, 9, 0, 0, 0, 0, 0, 0])
    tables = {
        b"OS/2": struct.pack(
            ">HhHHHhhhhhhhhhhh10sIIII4sHHHhhhHHIIhhHHH",
            4, ADVANCE_WIDTH, 400, 5, 0,
            650, ADVANCE_WIDTH, 0, 75,
            650, ADVANCE_WIDTH, 0, 350,
            50, 250, 0, panose,
            0, 0, 1 << 26, 0, b"AGY ",
            0x40, 0xFFFF, 0xFFFF,
            1020, -300, 0, 1020, 300,
            1, 0, 550, 730, 0, 32, 1,
        ),
        b"cmap": struct.pack(">HHHHIHHI", 0, 2, 3, 1, 20, 3, 10, 44) + cmap_fmt4 + cmap_fmt12,
        b"glyf": b"".join(glyphs),
        b"head": struct.pack(
            ">IIIIHHQQhhhhHHhhh",
            0x10000, 0x10000, 0, 0x5F0F3CF5, 3, 1000,
            timestamp, timestamp,
            0, Y_BOTTOM, BAR_WIDTH, Y_BOTTOM + TOTAL_HEIGHT,
            0, 8, 2, 1, 0,
        ),
        b"hhea": struct.pack(
            ">IhhhHhhhhhhhhhhhH",
            0x10000, 1020, -300, 0, ADVANCE_WIDTH, 0, 100, BAR_WIDTH,
            1, 0, 0, 0, 0, 0, 0, 0, num_glyphs,
        ),
        b"hmtx": struct.pack(">Hh", ADVANCE_WIDTH, 0) * num_glyphs,
        b"loca": b"".join(struct.pack(">I", off) for off in offsets),
        b"maxp": struct.pack(">IHHHHHHHHHHHHHH", 0x10000, num_glyphs, 4, 1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0),
        b"name": _build_name_table(),
        b"post": struct.pack(">IIhhIIIII", 0x30000, 0, -100, 50, 1, 0, 0, 0, 0),
    }

    dir_size = 12 + 16 * len(tables)
    directory = bytearray()
    body = bytearray()
    for tag in sorted(tables):
        raw = tables[tag]
        directory += tag + struct.pack(">III", _checksum(raw), dir_size + len(body), len(raw))
        body += raw + b"\x00" * (-len(raw) % 4)

    font = bytearray(
        struct.pack(">IHHHH", 0x10000, len(tables), 128, 3, 16 * len(tables) - 128)
        + bytes(directory)
        + bytes(body)
    )
    chk_pos = font.index(b"\x5F\x0F\x3C\xF5") - 4
    adj = (0xB1B0AFBA - _checksum(bytes(font))) & 0xFFFFFFFF
    font[chk_pos : chk_pos + 4] = struct.pack(">I", adj)
    return bytes(font)


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    out_path = args[0] if len(args) >= 1 else DEFAULT_OUT
    base = int(args[1], 16) if len(args) >= 2 else DEFAULT_BASE
    data = build_bars_ttf(base=base, levels=LEVELS, timestamp=FIXED_TIMESTAMP)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(data)
    print(f"wrote {out_path} ({len(data)} bytes, U+{base:X}-U+{base + LEVELS:X})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
