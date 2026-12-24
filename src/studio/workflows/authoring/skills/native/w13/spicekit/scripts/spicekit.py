#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""spicekit — KiCad schematic -> SPICE netlist -> ngspice -> plots, with one-image inspection sheets.

Commands (run from the workspace root; every command is a thin, blocking wrapper around the real engines):
  spicekit.py export  SCH [-o outputs/netlist.cir]   kicad-cli sch export netlist --format spice; lists the elements
  spicekit.py render  SCH [-o sch.png]               kicad-cli sch export pdf -> PNG (cropped) to look at the drawing
  spicekit.py sim     DECK.cir                       ngspice -b DECK (cwd = deck folder); prints rc, errors, print/meas
                                                     lines and the data files the run wrote
  spicekit.py plot    CSV [-o png] [--logx] [--logy] plot column 1 against the other numeric columns
  spicekit.py look    [-o look.png] [--view all|schematic|curves]
                                                     ONE sheet: schematic drawing + every outputs/*.csv curve, plus
                                                     <= 10 fact lines (netlist, report.json, curves, freshness)
  spicekit.py init    [--build outputs/make.sh]     write a starter build script if none exists (never overwrites)
The Studio MCP (if your session has one) calls these same functions; outputs are identical."""
import argparse
import csv
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

TEMPLATE = """#!/usr/bin/env bash
# rebuild everything from inputs/: schematic -> netlist -> ngspice -> report (edit freely)
set -euo pipefail
cd "$(dirname "$0")/.."
SCH=$(ls inputs/*.kicad_sch | head -1)
kicad-cli sch export netlist --format spice -o outputs/netlist.cir "$SCH"
if [ -f outputs/testbench.cir ]; then (cd outputs && ngspice -b testbench.cir); fi
"""


def font(size=13):
    for f in ("DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            pass
    return ImageFont.load_default()


def run(cmd, cwd=None, timeout=None):
    t0 = time.time()
    q = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=timeout)
    return q.returncode, (q.stdout or "") + (q.stderr or ""), time.time() - t0


# ---------------------------------------------------------------- netlist
def canon(tok):
    t = tok.lstrip("/")
    return "0" if t.upper() in ("0", "GND") else t


def elements(text):
    out = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s[0] in "*.+":
            continue
        tok = s.split()
        if len(tok) >= 3 and tok[0][0].upper() in "RCLVIEFGHDQMX":
            out.append((tok[0], [canon(t) for t in tok[1:3]], " ".join(tok[3:])))
    return out


def export(sch, out):
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    rc, log, secs = run(["kicad-cli", "sch", "export", "netlist", "--format", "spice", "-o", str(out), str(sch)])
    els = elements(Path(out).read_text()) if rc == 0 and Path(out).exists() else []
    return rc, log, els


def netlist_line(els, limit=420):
    s = "; ".join(f"{n} {a}-{b} {v}" for n, (a, b), v in els)
    return s if len(s) <= limit else s[: limit - 3] + "..."


# ---------------------------------------------------------------- schematic drawing
def render(sch, png, width=1300):
    import pypdfium2 as pdfium
    with tempfile.TemporaryDirectory() as td:
        pdf = Path(td) / "s.pdf"
        rc, log, _ = run(["kicad-cli", "sch", "export", "pdf", "-o", str(pdf), str(sch)])
        if rc != 0 or not pdf.exists():
            raise RuntimeError(f"kicad-cli sch export pdf failed rc={rc}: {log[-300:]}")
        doc = pdfium.PdfDocument(str(pdf))
        im = doc[0].render(scale=150 / 72).to_pil().convert("RGB")
        doc.close()
    gray = im.convert("L").point(lambda v: 255 if v > 245 else 0)
    inv = Image.eval(gray, lambda v: 255 - v)
    box = inv.getbbox()
    if box:
        # drop the title-block frame: crop to the drawing area that has ink, padded
        im = im.crop((max(box[0] - 20, 0), max(box[1] - 20, 0), min(box[2] + 20, im.width), min(box[3] + 20, im.height)))
    if im.width > width:
        im = im.resize((width, int(im.height * width / im.width)), Image.LANCZOS)
    im.save(png)
    return png


# ---------------------------------------------------------------- curves
def read_csv(path):
    """CSV with a header row, or ngspice wrdata text (whitespace columns, header with `set wr_vecnames`)."""
    lines = Path(path).read_text(errors="replace").splitlines()
    if lines and "," not in lines[0]:
        rows = [l.split() for l in lines if l.strip()]
        if rows and not re.match(r"^[-+0-9.]", rows[0][0]):
            pass
        else:
            rows.insert(0, ["x"] + [f"y{i}" for i in range(1, len(rows[0]) if rows else 1)])
    else:
        rows = list(csv.reader(lines))
    if not rows:
        return [], []
    head = [h.strip() for h in rows[0]]
    data = []
    for r in rows[1:]:
        try:
            data.append([float(x) for x in r[: len(head)]])
        except ValueError:
            continue
    return head, data


def _ticks(lo, hi, log):
    if log:
        return [10.0 ** k for k in range(math.floor(math.log10(lo)), math.ceil(math.log10(hi)) + 1)]
    span = (hi - lo) or 1.0
    step = 10 ** math.floor(math.log10(span / 5))
    for m in (1, 2, 5, 10):
        if span / (step * m) <= 8:
            step *= m
            break
    k, out = math.ceil(lo / step), []
    while k * step <= hi + 1e-12 * abs(hi or 1):
        out.append(k * step)
        k += 1
    return out


COLORS = [(31, 119, 180), (214, 39, 40), (44, 160, 44), (148, 103, 189), (255, 127, 14)]


def plot_panel(im, box, head, data, logx=None, logy=False, title=""):
    d = ImageDraw.Draw(im)
    f = font(12)
    x0, y0, x1, y1 = box
    xs = [r[0] for r in data]
    if logx is None:
        logx = bool(xs) and min(xs) > 0 and max(xs) / min(xs) > 300 and "freq" in head[0].lower()
    ys = [v for r in data for v in r[1:]]
    if logy:
        ys = [v for v in ys if v > 0]
    if not xs or not ys:
        d.text((x0, y0), f"{title}: no numeric data", fill=(200, 0, 0), font=f)
        return
    if logx:
        xs_ok = [x for x in xs if x > 0]
        xlo, xhi = min(xs_ok), max(xs_ok)
    else:
        xlo, xhi = min(xs), max(xs)
    ylo, yhi = min(ys), max(ys)
    if not logy:
        pad = 0.05 * ((yhi - ylo) or abs(yhi) or 1)
        ylo, yhi = ylo - pad, yhi + pad
    fx = (lambda v: math.log10(v)) if logx else (lambda v: v)
    fy = (lambda v: math.log10(v)) if logy else (lambda v: v)
    X = lambda v: x0 + (fx(v) - fx(xlo)) / ((fx(xhi) - fx(xlo)) or 1) * (x1 - x0)  # noqa: E731
    Y = lambda v: y1 - (fy(v) - fy(ylo)) / ((fy(yhi) - fy(ylo)) or 1) * (y1 - y0)  # noqa: E731
    d.rectangle(box, outline=(0, 0, 0))
    for t in _ticks(xlo, xhi, logx):
        if xlo <= t <= xhi:
            d.line([(X(t), y0), (X(t), y1)], fill=(228, 228, 228))
            d.text((X(t) - 14, y1 + 4), f"{t:g}", fill=(0, 0, 0), font=f)
    for t in _ticks(ylo, yhi, logy):
        if ylo <= t <= yhi:
            d.line([(x0, Y(t)), (x1, Y(t))], fill=(228, 228, 228))
            d.text((x0 - 62, Y(t) - 7), f"{t:.4g}", fill=(0, 0, 0), font=f)
    for j in range(1, len(head)):
        pts = [(X(r[0]), Y(r[j])) for r in data if len(r) > j and (r[0] > 0 or not logx) and (r[j] > 0 or not logy)]
        if len(pts) > 1:
            d.line(pts, fill=COLORS[(j - 1) % len(COLORS)], width=2)
        d.text((x1 - 260, y0 + 6 + 16 * (j - 1)), head[j], fill=COLORS[(j - 1) % len(COLORS)], font=f)
    d.text(((x0 + x1) / 2 - 40, y1 + 20), head[0], fill=(0, 0, 0), font=f)
    d.text((x0, y0 - 18), title, fill=(0, 0, 0), font=f)


def plot(csv_path, png, logx=None, logy=False, size=(1300, 430)):
    head, data = read_csv(csv_path)
    im = Image.new("RGB", size, "white")
    plot_panel(im, (90, 30, size[0] - 30, size[1] - 50), head, data, logx, logy, Path(csv_path).name)
    im.save(png)
    return png


def csv_fact(path):
    head, data = read_csv(path)
    if not data:
        return f"{path.name}: no numeric rows"
    parts = []
    for j, h in enumerate(head[:4]):
        col = [r[j] for r in data if len(r) > j]
        parts.append(f"{h} {min(col):.4g}..{max(col):.4g}")
    return f"{path.name}: {len(data)} rows; " + ", ".join(parts)


# ---------------------------------------------------------------- sheet
def flat(d, pre=""):
    out = []
    for k, v in d.items():
        if isinstance(v, dict):
            out += flat(v, f"{pre}{k}.")
        else:
            out.append(f"{pre}{k}={v:.6g}" if isinstance(v, float) else f"{pre}{k}={v}")
    return out


def freshness(ws):
    ins = [p for p in (ws / "inputs").rglob("*") if p.is_file()] if (ws / "inputs").exists() else []
    outs = [p for p in (ws / "outputs").glob("*") if p.is_file() and p.suffix in (".cir", ".csv", ".json", ".png", ".md")]
    if not outs:
        return "outputs/: no results yet"
    newest_in = max(ins, key=lambda p: p.stat().st_mtime) if ins else None
    oldest_out = min(outs, key=lambda p: p.stat().st_mtime)
    if newest_in and newest_in.stat().st_mtime > oldest_out.stat().st_mtime:
        return f"STALE: {newest_in.relative_to(ws)} is newer than {oldest_out.relative_to(ws)} (rebuild)"
    return f"outputs newer than all inputs ({len(outs)} result files)"


def look(ws, png, view="all", max_w=1300):
    ws = Path(ws).resolve()
    facts, tiles = [], []
    schs = sorted((ws / "inputs").glob("*.kicad_sch")) if (ws / "inputs").exists() else []
    tmp = Path(tempfile.mkdtemp(prefix="spicekit_"))
    for sch in schs[:1]:
        if view in ("all", "schematic"):
            try:
                tiles.append(("schematic " + sch.name, Image.open(render(sch, tmp / "sch.png"))))
            except Exception as e:  # noqa
                facts.append(f"schematic render failed: {e}"[:200])
        rc, log, els = export(sch, tmp / "net.cir")
        facts.append(f"kicad-cli netlist of {sch.name}: " + (netlist_line(els) if rc == 0 else f"export failed rc={rc}"))
    nl = ws / "outputs/netlist.cir"
    if nl.exists() and schs:
        same = sorted(elements(nl.read_text())) == sorted(elements((tmp / "net.cir").read_text())) if (tmp / "net.cir").exists() else None
        facts.append("outputs/netlist.cir " + ("matches the current schematic" if same else "DIFFERS from the current schematic export"))
    rep = ws / "outputs/report.json"
    if rep.exists():
        try:
            facts.append("report.json: " + ", ".join(flat(json.loads(rep.read_text())))[:420])
        except Exception as e:  # noqa
            facts.append(f"report.json unreadable: {e}"[:200])
    csvs = sorted((ws / "outputs").glob("*.csv")) if (ws / "outputs").exists() else []
    for c in csvs[:3]:
        facts.append(csv_fact(c))
        if view in ("all", "curves"):
            tiles.append((c.name, Image.open(plot(c, tmp / f"{c.stem}.png", size=(max_w, 400)))))
    facts.append(freshness(ws))
    if not tiles:
        tiles.append(("(nothing to draw yet)", Image.new("RGB", (max_w, 120), "white")))
    W = max_w
    H = sum(int(t.height * min(1.0, W / t.width)) + 24 for _, t in tiles)
    sheet = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(sheet)
    y = 0
    for name, t in tiles:
        if t.width > W:
            t = t.resize((W, int(t.height * W / t.width)), Image.LANCZOS)
        d.rectangle((0, y, W, y + 22), fill=(235, 240, 248))
        d.text((8, y + 4), name, fill=(0, 0, 0), font=font(13))
        sheet.paste(t, (0, y + 24))
        y += t.height + 24
    sheet.save(png)
    return png, facts[:10]


def sim(deck):
    deck = Path(deck).resolve()
    before = {p: p.stat().st_mtime for p in deck.parent.iterdir() if p.is_file()}
    t0 = time.time()
    rc, log, secs = run(["ngspice", "-b", deck.name], cwd=deck.parent)
    wrote = sorted(p.name for p in deck.parent.iterdir() if p.is_file() and p != deck and p.stat().st_mtime >= t0 - 1
                   and (p not in before or before[p] < p.stat().st_mtime))
    keep = [l for l in log.splitlines() if re.search(r"error|warning|=|cannot|unknown|fatal", l, re.I)
            and not l.startswith("Note:")]
    return rc, keep[-40:], wrote, secs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("export"); a.add_argument("sch"); a.add_argument("-o", default="outputs/netlist.cir")  # noqa: E702
    a = sp.add_parser("render"); a.add_argument("sch"); a.add_argument("-o", default="schematic.png")  # noqa: E702
    a = sp.add_parser("sim"); a.add_argument("deck")  # noqa: E702
    a = sp.add_parser("plot"); a.add_argument("csv"); a.add_argument("-o"); a.add_argument("--logx", action="store_true"); a.add_argument("--logy", action="store_true")  # noqa: E702,E501
    a = sp.add_parser("look"); a.add_argument("-o", default="look.png"); a.add_argument("--ws", default="."); a.add_argument("--view", default="all", choices=["all", "schematic", "curves"])  # noqa: E702,E501
    a = sp.add_parser("init"); a.add_argument("--build", default="outputs/make.sh")  # noqa: E702
    a = ap.parse_args(argv)
    if a.cmd == "export":
        rc, log, els = export(a.sch, a.o)
        print(f"rc={rc} -> {a.o}" + ("" if rc == 0 else "\n" + log[-800:]))
        for n, (x, y), v in els:
            print(f"  {n:8s} {x:>12s} {y:>12s}  {v}")
        return rc
    if a.cmd == "render":
        print(render(a.sch, a.o))
        return 0
    if a.cmd == "sim":
        rc, keep, wrote, secs = sim(a.deck)
        print(f"ngspice rc={rc} {secs:.2f}s wrote={wrote}")
        print("\n".join(keep))
        return 0 if wrote or rc == 0 else 1
    if a.cmd == "plot":
        out = a.o or str(Path(a.csv).with_suffix(".png"))
        print(plot(a.csv, out, True if a.logx else None, a.logy))
        return 0
    if a.cmd == "look":
        png, facts = look(a.ws, a.o, a.view)
        print(png)
        print("\n".join(facts))
        return 0
    if a.cmd == "init":
        b = Path(a.build)
        if b.exists():
            print(f"{b} exists (not overwritten)")
        else:
            b.parent.mkdir(parents=True, exist_ok=True)
            b.write_text(TEMPLATE)
            os.chmod(b, 0o755)
            print(f"wrote {b}")
        return 0


if __name__ == "__main__":
    sys.exit(main())
