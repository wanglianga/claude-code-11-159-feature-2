"""纯标准库 PNG 生成器：为演示数据生成可在浏览器直接预览的校样 PNG。

不依赖 Pillow；绘制纯色/条纹/棋盘底图与 5x7 点阵文字，
足以表达“这是某订单某版本的校样”。
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

# 5x7 点阵字体（每行 5 个像素，1 = 前景）
FONT: dict[str, list[str]] = {
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "B": ["11110", "10001", "10001", "11110", "10001", "10001", "11110"],
    "C": ["01111", "10000", "10000", "10000", "10000", "10000", "01111"],
    "D": ["11110", "10001", "10001", "10001", "10001", "10001", "11110"],
    "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
    "F": ["11111", "10000", "10000", "11110", "10000", "10000", "10000"],
    "G": ["01111", "10000", "10000", "10111", "10001", "10001", "01111"],
    "H": ["10001", "10001", "10001", "11111", "10001", "10001", "10001"],
    "I": ["11111", "00100", "00100", "00100", "00100", "00100", "11111"],
    "J": ["00111", "00010", "00010", "00010", "10010", "10010", "01100"],
    "K": ["10001", "10010", "10100", "11000", "10100", "10010", "10001"],
    "L": ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    "M": ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    "N": ["10001", "11001", "10101", "10011", "10001", "10001", "10001"],
    "O": ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
    "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    "Q": ["01110", "10001", "10001", "10001", "10101", "10010", "01101"],
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "S": ["01111", "10000", "10000", "01110", "00001", "00001", "11110"],
    "T": ["11111", "00100", "00100", "00100", "00100", "00100", "00100"],
    "U": ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    "V": ["10001", "10001", "10001", "10001", "10001", "01010", "00100"],
    "W": ["10001", "10001", "10001", "10101", "10101", "11011", "10001"],
    "X": ["10001", "10001", "01010", "00100", "01010", "10001", "10001"],
    "Y": ["10001", "10001", "01010", "00100", "00100", "00100", "00100"],
    "Z": ["11111", "00001", "00010", "00100", "01000", "10000", "11111"],
    "0": ["01110", "10001", "10011", "10101", "11001", "10001", "01110"],
    "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00001", "00010", "00100", "01000", "11111"],
    "3": ["11110", "00001", "00001", "01110", "00001", "00001", "11110"],
    "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    "5": ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
    "6": ["01110", "10000", "10000", "11110", "10001", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
    "9": ["01110", "10001", "10001", "01111", "00001", "00001", "01110"],
    "-": ["00000", "00000", "00000", "11111", "00000", "00000", "00000"],
    ".": ["00000", "00000", "00000", "00000", "00000", "00110", "00110"],
    "/": ["00001", "00010", "00010", "00100", "01000", "01000", "10000"],
    " ": ["00000", "00000", "00000", "00000", "00000", "00000", "00000"],
}

RGB = tuple[int, int, int]


class Canvas:
    def __init__(self, width: int, height: int, bg: RGB = (248, 247, 244)):
        self.w = width
        self.h = height
        self.px = bytearray(b"".join(bytes(bg) * width for _ in range(height)))

    def set_px(self, x: int, y: int, color: RGB) -> None:
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.px[i:i + 3] = bytes(color)

    def rect(self, x: int, y: int, w: int, h: int, color: RGB) -> None:
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(self.w, x + w), min(self.h, y + h)
        row = bytes(color) * (x1 - x0)
        for yy in range(y0, y1):
            i = (yy * self.w + x0) * 3
            self.px[i:i + len(row)] = row

    def border(self, x: int, y: int, w: int, h: int, thickness: int, color: RGB) -> None:
        self.rect(x, y, w, thickness, color)
        self.rect(x, y + h - thickness, w, thickness, color)
        self.rect(x, y, thickness, h, color)
        self.rect(x + w - thickness, y, thickness, h, color)

    def checker(self, x: int, y: int, w: int, h: int, cell: int, c1: RGB, c2: RGB) -> None:
        for yy in range(y, y + h, cell):
            for xx in range(x, x + w, cell):
                odd = ((xx - x) // cell + (yy - y) // cell) % 2
                self.rect(xx, yy, min(cell, x + w - xx), min(cell, y + h - yy), c1 if odd else c2)

    def text(self, x: int, y: int, text: str, scale: int, color: RGB) -> int:
        """绘制点阵文字，返回结束后的 x。"""
        cx = x
        for ch in text.upper():
            glyph = FONT.get(ch, FONT[" "])
            for row, bits in enumerate(glyph):
                for col, bit in enumerate(bits):
                    if bit == "1":
                        self.rect(cx + col * scale, y + row * scale, scale, scale, color)
            cx += 6 * scale
        return cx

    def text_width(self, text: str, scale: int) -> int:
        return len(text) * 6 * scale - scale

    def save_png(self, path: str | Path) -> bytes:
        raw = bytearray()
        stride = self.w * 3
        for y in range(self.h):
            raw.append(0)  # filter type 0
            raw.extend(self.px[y * stride:(y + 1) * stride])
        data = zlib.compress(bytes(raw), 9)

        def chunk(tag: bytes, payload: bytes) -> bytes:
            return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

        png = b"\x89PNG\r\n\x1a\n"
        png += chunk(b"IHDR", struct.pack(">IIBBBBB", self.w, self.h, 8, 2, 0, 0, 0))
        png += chunk(b"IDAT", data)
        png += chunk(b"IEND", b"")
        Path(path).write_bytes(png)
        return png


def make_proof_png(
    path: str | Path,
    *,
    order_no: str,
    title: str,
    spec_lines: list[str],
    version_label: str,
    accent: RGB = (37, 99, 235),
    revision_note: str = "",
) -> bytes:
    """生成一张 A4 比例（800x1131）的校样预览图。"""
    w, h = 800, 1131
    c = Canvas(w, h, bg=(250, 249, 246))
    ink: RGB = (31, 41, 55)
    muted: RGB = (107, 114, 128)
    light: RGB = (229, 231, 235)

    # 外框与顶部色带
    c.border(24, 24, w - 48, h - 48, 6, ink)
    c.rect(24, 24, w - 48, 150, accent)
    c.text(56, 62, "PRINT PROOF", 5, (255, 255, 255))
    c.text(56, 120, version_label, 3, (239, 246, 255))
    c.text(560, 70, order_no, 3, (255, 255, 255))

    # 标题
    c.text(56, 210, title[:28].upper(), 4, ink)
    c.rect(56, 262, c.text_width(title[:28].upper(), 4), 6, accent)

    # 规格信息块
    y = 310
    c.rect(56, y, w - 112, 250, (255, 255, 255))
    c.border(56, y, w - 112, 250, 2, light)
    c.text(84, y + 28, "SPECIFICATION", 3, accent)
    yy = y + 84
    for line in spec_lines:
        c.text(84, yy, line[:46].upper(), 3, ink)
        yy += 44

    #  artwork 占位区：棋盘 + 色块
    art_y = 600
    c.rect(56, art_y, w - 112, 380, (255, 255, 255))
    c.border(56, art_y, w - 112, 380, 2, light)
    c.checker(84, art_y + 28, 300, 324, 24, (243, 244, 246), (255, 255, 255))
    c.rect(420, art_y + 28, 296, 150, accent)
    c.text(452, art_y + 78, "ARTWORK", 4, (255, 255, 255))
    c.rect(420, art_y + 202, 296, 150, (245, 158, 11))
    c.text(452, art_y + 252, "CMYK", 4, (255, 255, 255))
    c.text(452, art_y + 312, "100%", 3, ink)

    # 修订说明 / 底部
    foot_y = 1010
    if revision_note:
        c.rect(56, foot_y - 40, w - 112, 64, (254, 242, 242))
        c.border(56, foot_y - 40, w - 112, 64, 2, (248, 113, 113))
        c.text(80, foot_y - 20, revision_note[:48].upper(), 3, (185, 28, 28))
    c.text(56, h - 70, "FOR INTERNAL + CUSTOMER APPROVAL", 2, muted)
    c.text(470, h - 70, "NOT A PRODUCTION FILE", 2, muted)
    return c.save_png(path)
