# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""PDF reading for the authoring kits, page pixels, fonts, images and vector paths from PDFium
(pypdfium2), text spans from pdfplumber.

Coordinates are points from the top-left corner of the page. PDFium is not thread-safe, so every entry point holds LOCK."""
import ctypes
import math
import re
import threading
from contextlib import contextmanager

import pdfplumber
import pypdfium2 as pdfium
import pypdfium2.raw as C

LOCK = threading.RLock()
VERSION = f"PDFium {pdfium.PDFIUM_INFO.build}"
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


@contextmanager
def opened(pdf):
    with LOCK:
        doc = pdfium.PdfDocument(str(pdf))
        try:
            yield doc
        finally:
            doc.close()


def page_count(pdf):
    with opened(pdf) as doc:
        return len(doc)


def render(page, scale, gray=False):
    """One page of an open document as a PIL image (RGB, or L with gray) on white."""
    bitmap = page.render(scale=scale, grayscale=gray)
    try:
        return bitmap.to_pil().convert("L" if gray else "RGB")
    finally:
        bitmap.close()


def raster(pdf, index, scale=2.0):
    with opened(pdf) as doc:
        return render(doc[index], scale)


def base_font(name):
    """Font name without the subset prefix and the encoding suffix of composite fonts."""
    return re.sub(r"^[A-Z]{6}\+|-Identity-[HV]$", "", name or "")


def _hex(call, *args):
    rgba = [ctypes.c_uint() for _ in range(4)]
    return "#%02x%02x%02x" % tuple(v.value for v in rgba[:3]) if call(*args, *rgba) else None


def _mul(m, n):
    """Apply m, then n."""
    return (m[0] * n[0] + m[1] * n[2], m[0] * n[1] + m[1] * n[3], m[2] * n[0] + m[3] * n[2], m[2] * n[1] + m[3] * n[3],
            m[4] * n[0] + m[5] * n[2] + n[4], m[4] * n[1] + m[5] * n[3] + n[5])


def _objects(count, get, m=IDENTITY, depth=0):
    """(object, matrix of its container) for every page object, form XObjects opened."""
    for i in range(count):
        o = get(i)
        if C.FPDFPageObj_GetType(o) == C.FPDF_PAGEOBJ_FORM and depth < 15:
            f = C.FS_MATRIX()
            C.FPDFPageObj_GetMatrix(o, f)
            yield from _objects(C.FPDFFormObj_CountObjects(o), lambda k, o=o: C.FPDFFormObj_GetObject(o, k),
                                _mul((f.a, f.b, f.c, f.d, f.e, f.f), m), depth + 1)
        else:
            yield o, m


def _string(call, handle):
    n = call(handle, None, 0)
    if not n:
        return ""
    buf = ctypes.create_string_buffer(n)
    call(handle, buf, n)
    return buf.value.decode("utf-8", "replace")


def _path_box(o):
    """Box of a path's points in its own container; PDFium's bounds add the stroke and its mitred corners."""
    m, x, y, xs, ys = C.FS_MATRIX(), ctypes.c_float(), ctypes.c_float(), [], []
    C.FPDFPageObj_GetMatrix(o, m)
    for k in range(C.FPDFPath_CountSegments(o)):
        if C.FPDFPathSegment_GetPoint(C.FPDFPath_GetPathSegment(o, k), x, y):
            xs.append(x.value * m.a + y.value * m.c + m.e)
            ys.append(x.value * m.b + y.value * m.d + m.f)
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


class _Frame:
    """PDF user space -> points from the top-left corner of the displayed page (crop box and rotation applied)."""

    def __init__(self, page):
        self.page, (self.w, self.h) = page, page.get_size()
        self.k = 1000   # device units per point: FPDF_PageToDevice returns integers
        self.o, self.x, self.y = (self._device(*p) for p in ((0, 0), (1000, 0), (0, 1000)))

    def _device(self, x, y):
        a, b = ctypes.c_int(), ctypes.c_int()
        C.FPDF_PageToDevice(self.page, 0, 0, round(self.w * self.k), round(self.h * self.k), 0, x, y, a, b)
        return a.value / self.k, b.value / self.k

    def point(self, x, y):
        return tuple(self.o[i] + (self.x[i] - self.o[i]) * x / 1000 + (self.y[i] - self.o[i]) * y / 1000 for i in (0, 1))

    def rect(self, l, b, r, t, m=IDENTITY):
        ps = [self.point(x * m[0] + y * m[2] + m[4], x * m[1] + y * m[3] + m[5]) for x, y in ((l, b), (r, b), (l, t), (r, t))]
        xs, ys = [p[0] for p in ps], [p[1] for p in ps]
        return [min(xs), min(ys), max(xs), max(ys)]


def _colour(c):
    """pdfplumber colour (gray, RGB or CMYK components) -> #rrggbb; patterns and other spaces -> None."""
    c = c if isinstance(c, (tuple, list)) else (c,)
    if not all(isinstance(v, (int, float)) for v in c) or len(c) not in (1, 3, 4):
        return None
    if len(c) == 4:
        c = [(1 - v) * (1 - c[3]) for v in c[:3]]
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(v * 255))) for v in (c if len(c) == 3 else c * 3))


def _spans(page):
    """Runs of characters with one font, size, colour and baseline. PDFium's text page drops characters drawn over
    each other and splits ligatures, which hides or fakes overlaps, so the characters come from pdfplumber."""
    out, cur = [], None
    left, up = page.cropbox[0], page.cropbox[1]
    for c in page.chars:
        a, b, _, _, e, f = c["matrix"]
        scale = math.hypot(a, b) or 1.0
        dx, dy = a / scale, -b / scale
        width = c["adv"] * scale
        box = [c["x0"] - left, c["top"] - up, c["x1"] - left, c["bottom"] - up]
        # height across the baseline: the box of rotated text also contains its width
        size = (box[3] - box[1] - abs(width * dy)) / abs(dx) if abs(dx) >= abs(dy) else (box[2] - box[0] - abs(width * dx)) / abs(dy)
        origin = (e - left, box[3] - (f - c["y0"]))
        t = "\ufffd" if c["text"].startswith("(cid:") else c["text"]
        key = (base_font(c["fontname"]), round(size, 1), _colour(c["non_stroking_color"]), round(dx, 2), round(dy, 2))
        if cur and cur["key"] == key:
            vx, vy = origin[0] - cur["end"][0], origin[1] - cur["end"][1]
            gap = vx * dx + vy * dy
            if abs(vx * dy - vy * dx) < 0.1 * size + 0.01 and -0.5 * size < gap < 0.8 * size:
                cur["t"] += (" " if gap > 0.2 * size and not cur["t"].endswith(" ") and t != " " else "") + t
                p = cur["bbox"]
                cur["bbox"] = [min(p[0], box[0]), min(p[1], box[1]), max(p[2], box[2]), max(p[3], box[3])]
                cur["end"] = (origin[0] + dx * width, origin[1] + dy * width)
                continue
        cur = {"key": key, "t": t, "size": size, "bbox": box, "origin": origin,
               "end": (origin[0] + dx * width, origin[1] + dy * width)}
        out.append(cur)
    return [{"t": s["t"], "font": s["key"][0], "size": round(s["size"], 2), "bbox": [round(v, 2) for v in s["bbox"]],
             "origin": [round(v, 2) for v in s["origin"]], "color": s["key"][2]} for s in out if s["t"].strip()]


def report(pdf):
    """pages -> spans (text, font, size, bbox, colour), drawings (fill/stroke colour, rect), raster images, fonts."""
    with opened(pdf) as doc, pdfplumber.open(str(pdf)) as text:
        meta = doc.get_metadata_dict()
        rep = {"file": str(pdf), "producer": meta.get("Producer", ""), "creator": meta.get("Creator", ""), "pages": []}
        l, b, r, t, width = (ctypes.c_float() for _ in range(5))
        fill, stroke, px, py = ctypes.c_int(), ctypes.c_int(), ctypes.c_uint(), ctypes.c_uint()
        for i in range(len(doc)):
            page = doc[i]
            frame, draws, imgs, fonts = _Frame(page), [], [], {}
            for o, m in _objects(C.FPDFPage_CountObjects(page), lambda k: C.FPDFPage_GetObject(page, k)):
                kind = C.FPDFPageObj_GetType(o)
                if kind == C.FPDF_PAGEOBJ_TEXT:
                    f = C.FPDFTextObj_GetFont(o)
                    if f:
                        name = base_font(_string(C.FPDFFont_GetBaseFontName, f))
                        fonts.setdefault(name, {"name": name, "embedded": C.FPDFFont_GetIsEmbedded(f) == 1})
                    continue
                if kind == C.FPDF_PAGEOBJ_IMAGE:
                    if C.FPDFPageObj_GetBounds(o, l, b, r, t):
                        C.FPDFImageObj_GetImagePixelSize(o, px, py)
                        rect = frame.rect(l.value, b.value, r.value, t.value, m)
                        imgs.append({"px": [px.value, py.value], "rect": [round(v, 1) for v in rect]})
                elif kind == C.FPDF_PAGEOBJ_PATH and C.FPDFPath_GetDrawMode(o, fill, stroke) and (fill.value or stroke.value):
                    box = _path_box(o)
                    if box:
                        C.FPDFPageObj_GetStrokeWidth(o, width)
                        draws.append({"fill": _hex(C.FPDFPageObj_GetFillColor, o) if fill.value else None,
                                      "stroke": _hex(C.FPDFPageObj_GetStrokeColor, o) if stroke.value else None,
                                      "w": width.value if stroke.value else None,
                                      "rect": [round(v, 2) for v in frame.rect(*box, m)]})
            rep["pages"].append({"i": i, "w": round(frame.w, 2), "h": round(frame.h, 2), "spans": _spans(text.pages[i]),
                                 "drawings": draws, "images": imgs, "fonts": list(fonts.values())})
        return rep
