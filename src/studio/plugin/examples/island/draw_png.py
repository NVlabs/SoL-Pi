# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Tiny RGB canvas: coordinates start at the top left; colours are (r, g, b)."""
import math
import struct
import zlib
from pathlib import Path


class Canvas:
    def __init__(self, width, height, color):
        self.width, self.height = width, height
        self.pixels = bytearray(bytes(color) * (width * height))

    def rect(self, x, y, width, height, color):
        left, right = max(0, x), min(self.width, x + width)
        if left >= right:
            return
        row = bytes(color) * (right - left)
        for y_row in range(max(0, y), min(self.height, y + height)):
            offset = (self.width * y_row + left) * 3
            self.pixels[offset:offset + len(row)] = row

    def circle(self, x, y, radius, color):
        for offset in range(-radius, radius + 1):
            span = math.isqrt(radius * radius - offset * offset)
            self.rect(x - span, y + offset, 2 * span + 1, 1, color)

    def line(self, start, end, width, color):
        dx, dy = end[0] - start[0], end[1] - start[1]
        steps = max(abs(dx), abs(dy), 1)
        for step in range(steps + 1):
            self.circle(start[0] + dx * step // steps, start[1] + dy * step // steps, width // 2, color)

    def save(self, path):
        def chunk(kind, data):
            return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))

        stride = self.width * 3
        rows = b''.join(b'\0' + self.pixels[start:start + stride]
                        for start in range(0, len(self.pixels), stride))
        header = struct.pack('>IIBBBBB', self.width, self.height, 8, 2, 0, 0, 0)
        Path(path).write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) +
                               chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))
