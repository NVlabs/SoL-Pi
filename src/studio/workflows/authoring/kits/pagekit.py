#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""pagekit - native kit for Inkscape SVG -> Typst PDF work (real Inkscape 1.2.2, Typst 0.15.1, PDFium/pdfplumber).

  pagekit look [--ws .] [-o sheet.png]           one sheet of up to 12 PDF pages and SVGs (use --view all:2 for more)
                                                 (rendered by Inkscape), plus <= 10 fact lines (pages/size, fonts and
                                                 whether embedded, raster images, vector figure regions and the fonts of
                                                 the text inside them, text outside the page or overlapping, header/
                                                 footer text per page, freshness)
  pagekit page N [--pdf outputs/X.pdf] [-o page.png]
                                                 one PDF page at 2x: figure regions outlined in blue, text overlapping
                                                 other text or leaving the page outlined in red; its measurements as text
                                                 (lines with font, size and position)
  pagekit svg FILE.svg [-o pic.png]              Inkscape document report: page size/viewBox, layers (label, id,
                                                 visible), objects extending beyond the page, every font-family used and
                                                 how Typst and Inkscape resolve it; -o renders it with Inkscape
  pagekit fonts                                  the font families Typst can use in this environment

Images are written where -o says (default outputs/.pagekit/); open them with your image viewer / Read tool.
Everything runs the real engines; nothing is estimated."""
import argparse
import functools
import re
import shutil
import tempfile
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

sys.dont_write_bytecode = True

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pdfkit  # noqa: E402

INK = "{http://www.inkscape.org/namespaces/inkscape}"
SVGNS = "{http://www.w3.org/2000/svg}"
MM = 96 / 25.4


# ------------------------------------------------------------------------------------------------ PDF
def pdf_report(pdf):
    """pages -> spans (text, font, size, bbox, colour), drawings (fill/stroke colour, rect), raster images, fonts."""
    return pdfkit.report(pdf)


def raster(pdf, page, zoom=2.0):
    """RGB pixels of one page (PDFium) as a PIL image."""
    return pdfkit.raster(pdf, page, zoom)


def _inter(a, b):
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def regions(page, gap=6.0, min_items=4):
    """vector figure regions: clusters of drawings (paths) whose boxes lie within `gap` pt of each other."""
    rs = [d["rect"][:] for d in page["drawings"] if (d["rect"][2] - d["rect"][0]) * (d["rect"][3] - d["rect"][1]) > 0.5
          or d["stroke"]]
    cl = []
    for r in rs:
        r = [r[0] - gap, r[1] - gap, r[2] + gap, r[3] + gap]
        merged = [c for c in cl if _inter(c["box"], r) > 0]
        box, n = r, 1
        for c in merged:
            box = [min(box[0], c["box"][0]), min(box[1], c["box"][1]), max(box[2], c["box"][2]), max(box[3], c["box"][3])]
            n += c["n"]
            cl.remove(c)
        cl.append({"box": box, "n": n})
    changed = True
    while changed:
        changed = False
        for a in cl:
            for b in cl:
                if a is not b and _inter(a["box"], b["box"]) > 0:
                    a["box"] = [min(a["box"][0], b["box"][0]), min(a["box"][1], b["box"][1]),
                                max(a["box"][2], b["box"][2]), max(a["box"][3], b["box"][3])]
                    a["n"] += b["n"]
                    cl.remove(b)
                    changed = True
                    break
            if changed:
                break
    out = [{"box": [round(c["box"][0] + gap, 1), round(c["box"][1] + gap, 1), round(c["box"][2] - gap, 1),
                    round(c["box"][3] - gap, 1)], "n": c["n"]} for c in cl if c["n"] >= min_items]
    for c in out:
        c["fonts"] = sorted({s["font"] for s in page["spans"] if _inside(s["bbox"], c["box"])})
    return sorted(out, key=lambda c: (c["box"][1], c["box"][0]))


def _inside(b, box, tol=0.5):
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return box[0] - tol <= cx <= box[2] + tol and box[1] - tol <= cy <= box[3] + tol


def text_problems(page):
    """text spans leaving the page and pairs of text spans that overlap each other (> 20% of the smaller)."""
    W, H = page["w"], page["h"]
    off = [s for s in page["spans"] if s["bbox"][0] < -0.5 or s["bbox"][1] < -0.5 or s["bbox"][2] > W + 0.5 or s["bbox"][3] > H + 0.5]
    ov = []
    sp = page["spans"]
    for i in range(len(sp)):
        a = sp[i]["bbox"]
        for j in range(i + 1, len(sp)):
            b = sp[j]["bbox"]
            x = _inter(a, b)
            if x > 0:
                m = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
                if m > 0 and x > 0.2 * m:
                    ov.append((sp[i], sp[j]))
    return off, ov


def lines(page):
    """text lines: spans sharing a baseline and horizontally adjacent (gap < 1.5 x size) -> [{t, bbox, fonts, size}]"""
    sp = sorted(page["spans"], key=lambda s: (round(s["origin"][1]), s["bbox"][0]))
    out = []
    for s in sp:
        last = out[-1] if out else None
        if last and abs(last["y"] - s["origin"][1]) < 1.5 and 0 <= s["bbox"][0] - last["bbox"][2] < 1.5 * s["size"]:
            gap = s["bbox"][0] - last["bbox"][2]
            last["t"] += (" " if gap > 0.2 * s["size"] and not last["t"].endswith(" ") else "") + s["t"]
            last["bbox"] = [last["bbox"][0], min(last["bbox"][1], s["bbox"][1]), s["bbox"][2], max(last["bbox"][3], s["bbox"][3])]
            last["fonts"].add(s["font"])
        else:
            out.append({"t": s["t"], "bbox": s["bbox"][:], "fonts": {s["font"]}, "size": s["size"], "y": s["origin"][1]})
    for ln in out:
        ln["fonts"] = sorted(ln["fonts"])
    return out


def pdf_facts(rep, name):
    F = []
    P = rep["pages"]
    sizes = sorted({(p["w"], p["h"]) for p in P})
    a4 = all(abs(w - 595.28) < 1.5 and abs(h - 841.89) < 1.5 for w, h in sizes)
    F.append(f"{name}: {len(P)} page(s) {'A4' if a4 else ''} {', '.join(f'{w:.0f}x{h:.0f}pt' for w, h in sizes)}; "
             f"producer {rep['producer'] or '?'}")
    fonts = {}
    for p in P:
        for f in p["fonts"]:
            fonts.setdefault(f["name"], f["embedded"])
    chars = {}
    for p in P:
        for s in p["spans"]:
            chars[s["font"]] = chars.get(s["font"], 0) + len(s["t"])
    F.append("fonts: " + "; ".join(f"{k} ({'embedded' if v else 'NOT embedded'}, {chars.get(k, 0)} chars)" for k, v in fonts.items())[:400])
    ims = [(p["i"] + 1, im) for p in P for im in p["images"]]
    F.append("raster images: " + ("; ".join(f"p{i} {im['px'][0]}x{im['px'][1]}px at {im['rect']}" for i, im in ims[:4]) if ims else "none"))
    figs = [(p["i"] + 1, r) for p in P for r in regions(p)]
    F.append("vector figure regions: " + ("; ".join(f"p{i} [{r['box'][0]:.0f},{r['box'][1]:.0f},{r['box'][2]:.0f},{r['box'][3]:.0f}] "
                                                   f"{r['box'][2] - r['box'][0]:.0f}x{r['box'][3] - r['box'][1]:.0f}pt, "
                                                   f"{r['n']} paths, text fonts inside: {r['fonts'] or 'none (outlines or no text)'}"
                                                   for i, r in figs[:4]) if figs else "none"))
    probs = []
    for p in P:
        off, ov = text_problems(p)
        probs += [f"p{p['i'] + 1} off-page '{s['t'][:20]}'" for s in off[:2]]
        probs += [f"p{p['i'] + 1} overlap '{a['t'][:16]}' / '{b['t'][:16]}'" for a, b in ov[:2]]
    F.append("text off the page / overlapping: " + ("; ".join(probs[:5]) if probs else "none"))
    hf = []
    for p in P:
        L = lines(p)
        top = [ln["t"] for ln in L if ln["bbox"][3] < 0.08 * p["h"]]
        bot = [ln["t"] for ln in L if ln["bbox"][1] > 0.92 * p["h"]]
        hf.append(f"p{p['i'] + 1} top {' | '.join(top)[:60]!r} bottom {' | '.join(bot)[:40]!r}")
    F.append("header/footer: " + "; ".join(hf)[:400])
    return F


def page_view(pdf, n, png):
    rep = pdf_report(pdf)
    if not 1 <= n <= len(rep["pages"]):
        raise ValueError(f"page {n} out of range 1..{len(rep['pages'])}")
    p = rep["pages"][n - 1]
    z = 2.0
    im = raster(pdf, n - 1, z)
    from PIL import ImageDraw
    d = ImageDraw.Draw(im)
    for r in regions(p):
        d.rectangle([v * z for v in r["box"]], outline=(0, 90, 255), width=3)
    off, ov = text_problems(p)
    for s in off + [x for pr in ov for x in pr]:
        d.rectangle([v * z for v in s["bbox"]], outline=(230, 0, 0), width=3)
    im.save(png)
    L = lines(p)
    out = [f"page {n}/{len(rep['pages'])} {p['w']:.0f}x{p['h']:.0f}pt; raster images {len(p['images'])}; "
           f"figure regions {[r['box'] for r in regions(p)]}"]
    out += [f"[{ln['bbox'][0]:.0f},{ln['bbox'][1]:.0f},{ln['bbox'][2]:.0f},{ln['bbox'][3]:.0f}] {'/'.join(ln['fonts'])} "
            f"{ln['size']:.1f}pt: {ln['t'][:90]}" for ln in L[:70]]
    if off or ov:
        out.append(f"problems: {len(off)} spans off the page, {len(ov)} overlapping span pairs")
    return str(png), out


# ------------------------------------------------------------------------------------------------ SVG / Inkscape
@functools.lru_cache(None)
def typst_families():
    q = subprocess.run(["typst", "fonts"], capture_output=True, text=True)
    return frozenset(x.strip() for x in q.stdout.splitlines() if x.strip())


def fc_match(fam):
    if not shutil.which("fc-match"):
        return "unavailable (fc-match not installed)"
    q = subprocess.run(["fc-match", "-f", "%{family[0]}", fam], capture_output=True, text=True)
    return q.stdout.strip()


def _style(el):
    st = {}
    for kv in (el.get("style") or "").split(";"):
        if ":" in kv:
            k, v = kv.split(":", 1)
            st[k.strip()] = v.strip()
    for k in ("font-family", "font-weight", "font-size", "display", "visibility"):
        if el.get(k) and k not in st:
            st[k] = el.get(k)
    return st


def svg_doc(svg):
    """page, layers, texts (with the inherited font-family) of an SVG file (Inkscape or plain)."""
    root = ET.parse(svg).getroot()
    vb = [float(v) for v in re.split(r"[ ,]+", root.get("viewBox", "0 0 0 0").strip())]
    rep = {"width": root.get("width"), "height": root.get("height"), "viewBox": vb, "layers": [], "texts": [],
           "inkscape_doc": root.get(INK + "version") is not None}

    def walk(el, fam, hidden, lay):
        st = _style(el)
        fam = st.get("font-family", fam)
        hidden = hidden or st.get("display") == "none" or st.get("visibility") == "hidden"
        if el.get(INK + "groupmode") == "layer":
            lay = el.get(INK + "label") or el.get("id")
            rep["layers"].append({"label": lay, "id": el.get("id"), "visible": not hidden})
        if el.tag == SVGNS + "text" or (el.tag == SVGNS + "g" and el.get("aria-label") is not None):
            txt = "".join(el.itertext()).strip() if el.tag == SVGNS + "text" else el.get("aria-label")
            rep["texts"].append({"id": el.get("id"), "text": txt, "family": (fam or "").strip("'\""), "layer": lay,
                                 "hidden": hidden, "outlined": el.tag != SVGNS + "text"})
            return
        for c in el:
            walk(c, fam, hidden, lay)
    walk(root, None, False, None)
    return rep


def ink_query(svg):
    q = subprocess.run(["inkscape", "--query-all", str(svg)], capture_output=True, text=True)
    out = {}
    for ln in q.stdout.splitlines():
        p = ln.split(",")
        if len(p) == 5:
            try:
                out[p[0]] = [float(v) for v in p[1:]]
            except ValueError:
                pass
    return out


def _len_px(v):
    m = re.match(r"^\s*([\d.]+)\s*(mm|px|pt|in|cm)?\s*$", v or "")
    if not m:
        return None
    k = {"mm": MM, "px": 1, None: 1, "pt": 96 / 72, "in": 96, "cm": 10 * MM}[m.group(2)]
    return float(m.group(1)) * k


def svg_table(svg, png=None):
    svg = Path(svg)
    d = svg_doc(svg)
    vb = d["viewBox"]
    wpx = _len_px(d["width"]) or vb[2]
    upx = vb[2] / wpx if wpx else 1  # user units per px
    L = [f"{svg.name}: page {d['width']} x {d['height']}, viewBox {' '.join(f'{v:g}' for v in vb)}"
         + (" (Inkscape document)" if d["inkscape_doc"] else " (plain SVG)")]
    if d["layers"]:
        L.append("layers: " + "; ".join(f"{x['label']!r} id={x['id']} {'visible' if x['visible'] else 'hidden'}" for x in d["layers"]))
    q = ink_query(svg)
    root_id = next(iter(q), None)
    beyond = []
    root = ET.parse(svg).getroot()
    for el in root.iter():
        if el.get(INK + "groupmode") == "layer" or el is root:
            continue
        i = el.get("id")
        if i in q and el.tag != SVGNS + "tspan":
            x, y, w, h = [v * upx for v in q[i]]
            x, y = x + vb[0], y + vb[1]
            if x < vb[0] - 0.01 or y < vb[1] - 0.01 or x + w > vb[0] + vb[2] + 0.01 or y + h > vb[1] + vb[3] + 0.01:
                beyond.append(f"{i} [{x:.1f},{y:.1f} {w:.1f}x{h:.1f}]")
    L.append(f"objects extending beyond the page ({len(beyond)}): " + ("; ".join(beyond[:8]) if beyond else "none"))
    if root_id:
        x, y, w, h = [v * upx for v in q[root_id]]
        L.append(f"drawing bounding box (all visible objects, user units): x {x + vb[0]:.1f}..{x + vb[0] + w:.1f}, y {y + vb[1]:.1f}..{y + vb[1] + h:.1f}")
    fams = {}
    for t in d["texts"]:
        fams.setdefault((t["family"], t["outlined"]), []).append(t)
    tf = typst_families()
    for (fam, outl), ts in fams.items():
        if outl:
            L.append(f"{len(ts)} text object(s) converted to outlines (aria-label kept): {[t['text'] for t in ts][:8]}")
            continue
        first = fam.split(",")[0].strip().strip("'\"")
        ty = first if first in tf else "NOT available to Typst: Typst substitutes the surrounding document's text font"
        L.append(f"font-family {fam!r}: {len(ts)} text(s) e.g. {[t['text'] for t in ts][:5]}; Inkscape/fontconfig -> "
                 f"{fc_match(first)!r}; Typst -> {ty}")
    if png:
        q = subprocess.run(["inkscape", str(svg), "--export-type=png", f"--export-filename={png}", "--export-background=white",
                            "--export-background-opacity=1", "--export-dpi=150"], capture_output=True, text=True)
        if q.returncode or not Path(png).is_file():
            raise RuntimeError(f"Inkscape render failed: {q.stderr[-400:]}")
        L.append(f"picture: {png}")
    return L


# ------------------------------------------------------------------------------------------------ look
def find(ws):
    o = Path(ws) / "outputs"
    return sorted(o.glob("*.pdf")), sorted(p for p in o.glob("*.svg"))


def sheet(pngs, out, cols=3, tw=380, th=540):
    from PIL import Image, ImageDraw
    if not pngs:
        im = Image.new("RGB", (600, 120), "white")
        ImageDraw.Draw(im).text((10, 50), "no outputs/*.pdf or *.svg yet", fill="black")
        im.save(out)
        return
    cols = min(len(pngs), 4 if len(pngs) > 9 else cols)
    rows = (len(pngs) + cols - 1) // cols
    th = min(th, (1600 - 8) // rows - 24)
    S = Image.new("RGB", (cols * (tw + 8) + 8, rows * (th + 24) + 8), (236, 236, 236))
    d = ImageDraw.Draw(S)
    for k, (name, p) in enumerate(pngs):
        im = Image.open(p).convert("RGB")
        im.thumbnail((tw, th))
        x, y = 8 + (k % cols) * (tw + 8), 8 + (k // cols) * (th + 24)
        S.paste(im, (x, y + 16))
        d.text((x, y + 2), name, fill=(0, 0, 0))
    S.save(out)


SHEET_SIZE = 12


def look(ws, png, view="all"):
    """Page the flattened list of PDF pages and SVGs without silently truncating it."""
    ws = Path(ws)
    match = re.fullmatch(r"(all|pdf|svg)(?::([1-9][0-9]*))?", view)
    if not match:
        raise ValueError("view must be all, pdf or svg, optionally followed by :N (e.g. pdf:2)")
    kind, number = match.groups()
    number = int(number or 1)
    pdfs, svgs = find(ws)
    items = []
    if kind != "svg":
        for pdf in pdfs:
            items.extend((pdf, i) for i in range(pdfkit.page_count(pdf)))
    if kind != "pdf":
        items.extend((svg, None) for svg in svgs)

    start = (number - 1) * SHEET_SIZE
    total = (len(items) + SHEET_SIZE - 1) // SHEET_SIZE
    if not items:
        raise FileNotFoundError(f"no outputs for view {kind}: expected PDF or SVG in outputs/")
    if number > total:
        raise ValueError(f"sheet {number} out of range 1..{total}")
    selected = items[start:start + SHEET_SIZE]
    summary = f"sheet {number}/{total}, {kind} items {start + 1}-{start + len(selected)} of {len(items)}"
    if number < total:
        summary += f' (next: look(view="{kind}:{number + 1}"))'
    facts = [summary]
    ins = [p for p in (ws / "inputs").rglob("*") if p.is_file()]
    if ins:
        newest = max(p.stat().st_mtime for p in ins)
        stale = [p.name for p in pdfs + svgs if p.stat().st_mtime < newest]
        facts.append("outputs newer than all inputs" if not stale else f"STALE (older than an input): {stale[:5]}")

    # Only render the requested sheet. A failed export must never reuse a PNG
    # from an earlier invocation, including two calls in the same millisecond.
    shots, reports = [], {}
    with tempfile.TemporaryDirectory(prefix="pagekit_") as work:
        for k, (source, index) in enumerate(selected):
            q = Path(work) / f"{k}.png"
            if index is not None:
                if source not in reports:
                    reports[source] = pdf_report(source)
                    facts.extend(pdf_facts(reports[source], source.name))
                page = reports[source]["pages"][index]
                zoom = min(1.0, 760 / page["w"], 1080 / page["h"])
                raster(source, index, zoom).save(q)
                shots.append((f"{source.name} p{index + 1}", q))
            else:
                d = svg_doc(source)
                tf = typst_families()
                miss = sorted({t["family"] for t in d["texts"] if not t["outlined"] and
                               t["family"].split(",")[0].strip("'\" ") not in tf})
                facts.append(f"{source.name}: viewBox {' '.join(f'{v:g}' for v in d['viewBox'])}; "
                             f"layers {[x['label'] for x in d['layers']] or 'none'}; {len(d['texts'])} text(s)"
                             + (f"; font-family not available to Typst: {miss}" if miss else ""))
                proc = subprocess.run(["inkscape", str(source), "--export-type=png", f"--export-filename={q}",
                                       "--export-background=white", "--export-background-opacity=1", "--export-dpi=60"],
                                      capture_output=True, text=True)
                if proc.returncode or not q.is_file():
                    raise RuntimeError(f"Inkscape render failed for {source.name}: {proc.stderr[-400:]}")
                shots.append((source.name, q))
        sheet(shots, png)
    return str(png), facts[:10]


TEMPLATE = """#!/bin/bash
# starter build (written by Studio chain_start because none existed): export every Inkscape SVG in inputs/ as a
# plain SVG into outputs/, then compile every outputs/*.typ to PDF. Edit freely.
set -euo pipefail
cd "$(dirname "$0")/.."
for s in inputs/*.svg; do
  [ -e "$s" ] || continue
  inkscape "$s" --export-plain-svg --export-filename="outputs/$(basename "$s")"
done
for t in outputs/*.typ; do
  [ -e "$t" ] || continue
  typst compile --root . "$t" "${t%.typ}.pdf"
done
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("look"); a.add_argument("--ws", default="."); a.add_argument("-o"); a.add_argument("--view", default="all")  # noqa: E702
    a = sp.add_parser("page"); a.add_argument("n", type=int); a.add_argument("--ws", default="."); a.add_argument("--pdf"); a.add_argument("-o")  # noqa: E702,E501
    a = sp.add_parser("svg"); a.add_argument("file"); a.add_argument("-o")  # noqa: E702
    sp.add_parser("fonts")
    a = ap.parse_args()
    t0 = time.time()
    if a.cmd == "look":
        o = Path(a.o or Path(a.ws) / "outputs/.pagekit/look.png")
        o.parent.mkdir(parents=True, exist_ok=True)
        png, F = look(a.ws, o, a.view)
        print(f"sheet: {png}")
        print("\n".join(F))
    elif a.cmd == "page":
        pdf = Path(a.pdf) if a.pdf else (find(a.ws)[0] or [None])[0]
        if not pdf:
            sys.exit("no PDF in outputs/")
        o = Path(a.o or Path(a.ws) / f"outputs/.pagekit/page_{a.n:02d}.png")
        o.parent.mkdir(parents=True, exist_ok=True)
        png, L = page_view(pdf, a.n, o)
        print(f"image: {png}")
        print("\n".join(L))
    elif a.cmd == "svg":
        if a.o:
            Path(a.o).parent.mkdir(parents=True, exist_ok=True)
        print("\n".join(svg_table(a.file, a.o)))
    elif a.cmd == "fonts":
        print("\n".join(sorted(typst_families())))
    print(f"({time.time() - t0:.1f}s)", file=sys.stderr)


if __name__ == "__main__":
    main()
