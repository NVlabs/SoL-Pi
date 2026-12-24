#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""deckkit - native kit for Graphviz -> Quarto revealjs work (headed Chromium, offline).

  deckkit look  [--ws .] [-o sheet.png]          one sheet: every slide of outputs/*.html (revealjs) as Chromium
                                                 draws it + the Graphviz SVGs in outputs/, plus <= 10 fact lines
                                                 (graph sizes, labels outside their node, fonts, figures/captions,
                                                 cross-references, slide overflow, smallest graph label on a slide)
  deckkit slide N [--ws .] [--deck outputs/deck.html] [-o slide.png]
                                                 one slide at full size (1050x700), overflowing elements outlined
                                                 in red, and its measurements as text
  deckkit svg FILE.svg [--fonts] [-o pic.png]    node/edge/cluster table of a Graphviz SVG: label boxes vs node
                                                 shapes, font-family, and (--fonts) the platform fonts Chromium used;
                                                 -o also writes a picture of the SVG as Chromium draws it
  deckkit render FILE.dot [-o FILE.svg]          dot -Tsvg (same engine as your build) and the svg report

Image files are written where -o says (default: outputs/.deckkit/); open them with your image viewer/Read tool.
Everything runs the real engines (dot, quarto output, Chromium); nothing is estimated."""
import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import browse as B  # noqa: E402

SLIDE_W, SLIDE_H = 1050, 700

SVG_JS = r"""() => {
  const svg = document.documentElement; const vb = svg.viewBox && svg.viewBox.baseVal;
  const texts = [...document.querySelectorAll('text')];
  const shapeSel = 'polygon, ellipse, path, polyline';
  const groups = [...document.querySelectorAll('g.node, g.edge, g.cluster')].map(g => {
    const cls = g.getAttribute('class');
    const tt = g.querySelector('title'); const title = tt ? tt.textContent : '';
    const shapes = [...g.querySelectorAll(shapeSel)].map(s => {
      const b = s.getBBox(); const d = {kind: s.tagName, bbox: [b.x, b.y, b.width, b.height],
        stroke: s.getAttribute('stroke'), fill: s.getAttribute('fill'), sw: s.getAttribute('stroke-width')};
      if (s.tagName === 'polygon') d.points = s.getAttribute('points');
      if (s.tagName === 'ellipse') d.ell = [+s.getAttribute('cx'), +s.getAttribute('cy'), +s.getAttribute('rx'), +s.getAttribute('ry')];
      return d; });
    const tx = [...g.querySelectorAll('text')].map(t => { const b = t.getBBox();
      return {s: t.textContent, bbox: [b.x, b.y, b.width, b.height], base: +t.getAttribute('y'), family: t.getAttribute('font-family'),
              size: +t.getAttribute('font-size'), idx: texts.indexOf(t)}; });
    return {cls, title, shapes, texts: tx}; });
  return {vb: vb ? [vb.x, vb.y, vb.width, vb.height] : null, width: svg.getAttribute('width'),
          height: svg.getAttribute('height'), n_text: texts.length, groups}; }"""

SLIDE_JS = r"""(i) => {
  const s = Reveal.getSlides()[i]; const sc = Reveal.getScale();
  const box = document.querySelector('.reveal .slides').getBoundingClientRect();
  const vis = e => { const r = e.getBoundingClientRect(); const cs = getComputedStyle(e);
                     return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
  const els = [...s.querySelectorAll('*')].filter(vis);
  const over = [];
  for (const e of els) { const r = e.getBoundingClientRect();
    const o = Math.max(box.left - r.left, r.right - box.right, box.top - r.top, r.bottom - box.bottom);
    if (o > 1.5 && ![...e.children].some(c => vis(c) && (() => { const q = c.getBoundingClientRect();
        return Math.max(box.left - q.left, q.right - box.right, box.top - q.top, q.bottom - box.bottom) > 1.5; })()))
      over.push({tag: e.tagName.toLowerCase(), id: e.id || '', cls: (e.getAttribute('class') || '').slice(0, 40),
                 text: ((e.innerText || '') + ' ' + (e.getAttribute('src') || '')).trim().slice(0, 70),
                 over_px: +(o / sc).toFixed(1),
                 rect: [(r.left - box.left) / sc, (r.top - box.top) / sc, r.width / sc, r.height / sc].map(v => +v.toFixed(1))}); }
  const rel = r => [(r.left - box.left) / sc, (r.top - box.top) / sc, r.width / sc, r.height / sc].map(v => +v.toFixed(1));
  const imgs = [...s.querySelectorAll('img, object, embed')].filter(vis).map(im => ({
     tag: im.tagName.toLowerCase(), id: (im.closest('[id^="fig-"]') || im).id || '', src: im.getAttribute('src') || im.getAttribute('data-src') || im.getAttribute('data') || '',
     rect: rel(im.getBoundingClientRect()), nw: im.naturalWidth || 0, nh: im.naturalHeight || 0,
     ok: im.tagName !== 'IMG' || (im.complete && im.naturalWidth > 0)}));
  const figs = [...s.querySelectorAll('[id^="fig-"]')].map(f => {
     let cap = f.querySelector('figcaption, .caption');
     if (!cap) { let n = f.nextElementSibling; if (n && (n.matches('.caption, figcaption'))) cap = n; }
     const im = f.tagName === 'IMG' ? f : f.querySelector('img');
     return {id: f.id, caption: cap ? cap.innerText.replace(/\s+/g, ' ').trim() : null,
             src: im ? (im.getAttribute('src') || im.getAttribute('data-src') || '') : null}; });
  const xrefs = [...s.querySelectorAll('a.quarto-xref, a[href^="#/fig-"], a[href^="#fig-"]')].map(a => ({
     href: a.getAttribute('href'), text: a.innerText.replace(/\s+/g, ' ').trim(),
     item: (a.closest('li, p') || a).innerText.replace(/\s+/g, ' ').trim().slice(0, 300)}));
  const h = s.querySelector('h1, h2, h3');
  return {i, id: s.id || '', heading: h ? h.innerText.trim() : '', scale: sc,
          text: s.innerText.replace(/\s+/g, ' ').trim().slice(0, 1500),
          items: [...s.querySelectorAll('li')].map(li => ({text: li.innerText.replace(/\s+/g, ' ').trim().slice(0, 400),
                   refs: [...li.querySelectorAll('a')].map(a => ({href: a.getAttribute('href') || '',
                                                                 text: a.innerText.replace(/\s+/g, ' ').trim()}))})),
          overflow: over.slice(0, 12), n_overflow: over.length, imgs, figs, xrefs}; }"""


def svg_report(P, svg, fonts=False):
    """structured view of a Graphviz SVG as Chromium lays it out (user units = pt)."""
    P.goto(svg, wait_ms=150)
    r = P.pg.evaluate(SVG_JS)
    if fonts:
        pf = P.cdp_fonts("text")
        for g in r["groups"]:
            for t in g["texts"]:
                t["platform_fonts"] = [f.get("familyName") for f in pf[t["idx"]]] if t["idx"] < len(pf) else []
        r["platform_fonts_all"] = sorted({f.get("familyName") for x in pf for f in x if f.get("familyName")})
    r["file"] = str(svg)
    r["fit"] = label_fit(r)
    return r


def _pip(x, y, pts):
    inside, n = False, len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-12) + x1:
            inside = not inside
    return inside


def label_fit(rep, tol=0.75):
    """labels of nodes that are not fully inside their node shape: corners of each drawn text line tested against the
    polygon / ellipse (rounded boxes: the path bbox). Horizontal extent = the line's advance box as Chromium laid it
    out; vertical extent = the glyph body around the baseline (0.9 em above, 0.2 em below), not the font's full line
    box, whose extra leading is empty space."""
    bad = []
    for g in rep["groups"]:
        if g["cls"] != "node" or not g["shapes"]:
            continue
        sh = g["shapes"][0]
        for t in g["texts"]:
            x, y, w, h = t["bbox"]
            if t.get("base") and t.get("size"):
                y, h = t["base"] - 0.9 * t["size"], 1.1 * t["size"]
            if not t["s"].strip():
                continue
            cs = [(x + tol, y + tol), (x + w - tol, y + tol), (x + tol, y + h - tol), (x + w - tol, y + h - tol)]
            if sh["kind"] == "polygon" and sh.get("points"):
                pts = [tuple(map(float, p.split(","))) for p in sh["points"].split()]
                ok = all(_pip(cx, cy, pts) for cx, cy in cs)
            elif sh["kind"] == "ellipse" and sh.get("ell"):
                ex, ey, rx, ry = sh["ell"]
                ok = all(((cx - ex) / rx) ** 2 + ((cy - ey) / ry) ** 2 <= 1.0 for cx, cy in cs)
            else:
                bx, by, bw, bh = sh["bbox"]
                ok = all(bx <= cx <= bx + bw and by <= cy <= by + bh for cx, cy in cs)
            if not ok:
                bad.append({"node": g["title"], "text": t["s"][:60], "text_w": round(w, 1),
                            "shape_w": round(sh["bbox"][2], 1)})
    return bad


def graph_sets(rep):
    nodes = sorted(g["title"] for g in rep["groups"] if g["cls"] == "node")
    edges = []
    for g in rep["groups"]:
        if g["cls"] == "edge":
            t = g["title"].replace("&#45;", "-").replace("&gt;", ">")
            m = re.match(r"^(.*?)(->|--)(.*)$", t)
            if m:
                a, b = m.group(1), m.group(3)
                a, b = a.split(":")[0], b.split(":")[0]   # drop ports
                edges.append({"from": a, "to": b, "labels": [x["s"] for x in g["texts"]],
                              "stroke": next((s["stroke"] for s in g["shapes"] if s["kind"] == "path"), None),
                              "sw": next((s["sw"] for s in g["shapes"] if s["kind"] == "path"), None)})
    clusters = [{"title": g["title"], "label": " ".join(x["s"] for x in g["texts"]), "bbox": g["shapes"][0]["bbox"] if g["shapes"] else None}
                for g in rep["groups"] if g["cls"] == "cluster"]
    return nodes, edges, clusters


def svg_vb_width(svg):
    m = re.search(r'viewBox="([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)"', Path(svg).read_text(errors="replace")[:4000])
    return float(m.group(3)) if m else None


def deck_report(P, html, shots=None):
    """every slide of a revealjs deck at its native size (the viewport is the slide size): overflow, images,
    figures + captions, cross-reference links, items. shots: dir for one PNG per slide."""
    P.goto(html, wait_ms=0)
    P.pg.wait_for_function("window.Reveal && Reveal.isReady && Reveal.isReady()", timeout=30000)
    P.pg.evaluate("Reveal.configure({transition: 'none', backgroundTransition: 'none', controls: false, progress: false, slideNumber: false})")
    n = P.pg.evaluate("Reveal.getSlides().length")
    cfg = P.pg.evaluate("({w: Reveal.getConfig().width, h: Reveal.getConfig().height})")
    slides = []
    for i in range(n):
        P.pg.evaluate("(i) => { const s = Reveal.getSlides()[i]; const x = Reveal.getIndices(s); Reveal.slide(x.h, x.v); }", i)
        try:
            P.pg.wait_for_function("(i) => [...Reveal.getSlides()[i].querySelectorAll('img')].every(im => im.complete)", arg=i, timeout=8000)
        except Exception:  # noqa
            pass
        P.pg.wait_for_timeout(200)
        s = P.pg.evaluate(SLIDE_JS, i)
        if shots:
            Path(shots).mkdir(parents=True, exist_ok=True)
            s["png"] = str(Path(shots) / f"slide_{i + 1:02d}.png")
            P.pg.screenshot(path=s["png"])
        slides.append(s)
    n_math = P.pg.evaluate("document.querySelectorAll('.math, mjx-container, .MathJax, .MathJax_Display, .katex').length")
    rep = {"file": str(html), "n_slides": n, "config": cfg, "slides": slides, "blocked": list(P.blocked),
           "n_math": n_math,   # failed loads are already listed (blocked); console keeps script errors only
           "console_errors": [c for c in P.console if c.startswith(("error", "pageerror"))
                              and "Failed to load resource" not in c][:10]}
    rep["offline_blocked"], rep["ignored_probes"] = offline_blocked(rep)
    return rep


def offline_blocked(deck):
    """blocked requests that matter offline. revealjs' math plugin (added by Quarto by default) requests MathJax from
    a CDN at start-up even when the deck has no math; with no math on any slide that probe changes nothing a reader
    sees, so it is reported separately instead of as a broken asset."""
    real, probes = [], []
    for u in deck["blocked"]:
        if "mathjax" in u.lower() and not deck.get("n_math"):
            probes.append(u)
        else:
            real.append(u)
    return real, probes


def label_px(deck, html, svg_reps):
    """smallest graph label height on a slide, in slide px: font-size(user units) x rendered width / viewBox width."""
    out = {}
    base = Path(html).resolve().parent
    for s in deck["slides"]:
        for im in s["imgs"]:
            src = im["src"].split("?")[0]
            if not src.endswith(".svg"):
                continue
            p = (base / src).resolve()
            rep = svg_reps.get(str(p))
            vbw = rep["vb"][2] if rep and rep.get("vb") else svg_vb_width(p) if p.exists() else None
            if not rep or not vbw or im["rect"][2] <= 0:
                continue
            sizes = [t["size"] for g in rep["groups"] if g["cls"] == "node" for t in g["texts"] if t["size"]]
            if sizes:
                out[f"{im['id'] or src}@slide{s['i'] + 1}"] = round(min(sizes) * im["rect"][2] / vbw, 2)
    return out


def find(ws):
    o = Path(ws) / "outputs"
    svgs = sorted(p for p in o.glob("*.svg") if "graphviz" in p.read_text(errors="replace")[:600].lower())
    decks = sorted(p for p in o.glob("*.html") if "reveal" in p.read_text(errors="replace")[:20000].lower())
    return svgs, decks


def facts(ws, svg_reps, deck, lpx):
    F = []
    for p, r in list(svg_reps.items())[:3]:
        nodes, edges, cl = graph_sets(r)
        fonts = r.get("platform_fonts_all")
        F.append(f"{Path(p).name}: {len(nodes)} nodes, {len(edges)} edges, {len(cl)} clusters; labels outside their node: "
                 + (", ".join(f"{b['node']}({b['text_w']}>{b['shape_w']})" for b in r["fit"][:4]) or "none")
                 + (f"; Chromium fonts: {', '.join(fonts)}" if fonts else ""))
    if deck:
        F.append(f"{Path(deck['file']).name}: {deck['n_slides']} slides {deck['config']['w']}x{deck['config']['h']}: "
                 + " | ".join(f"{s['i'] + 1} {s['heading'][:28]}" for s in deck["slides"])[:300])
        figs = [f for s in deck["slides"] for f in s["figs"]]
        F.append("figures: " + ("; ".join(f"#{f['id']} {f['caption']!r}" for f in figs)[:400] if figs else "none"))
        xr = [x for s in deck["slides"] for x in s["xrefs"]]
        F.append("cross-refs: " + ("; ".join(f"{x['href']}->{x['text']!r}" for x in xr)[:300] if xr else "none"))
        ov = [(s["i"] + 1, o) for s in deck["slides"] for o in s["overflow"]]
        F.append("overflow: " + ("; ".join(f"slide {i} <{o['tag']}> '{o['text'][:30]}' by {o['over_px']}px" for i, o in ov[:4]) if ov else "none"))
        bad_img = [im["src"] for s in deck["slides"] for im in s["imgs"] if not im["ok"]]
        if bad_img:
            F.append(f"images not loaded: {bad_img[:4]}")
        if lpx:
            F.append("smallest graph label on a slide: " + ", ".join(f"{k} {v}px" for k, v in lpx.items())[:300])
        if deck["offline_blocked"] or deck["console_errors"]:
            F.append(f"offline: {len(deck['offline_blocked'])} blocked network requests {deck['offline_blocked'][:2]}; "
                     f"console errors: {deck['console_errors'][:2]}")
    o = Path(ws) / "outputs"
    ins = [p for p in (Path(ws) / "inputs").rglob("*") if p.is_file()]
    outs = [p for p in o.glob("*") if p.is_file() and p.suffix in (".svg", ".html")]
    if ins and outs:
        newest_in = max(p.stat().st_mtime for p in ins)
        stale = [p.name for p in outs if p.stat().st_mtime < newest_in]
        F.append("outputs newer than all inputs" if not stale else f"STALE (older than an input): {stale[:5]}")
    return F[:10]


def sheet(shots, svg_pngs, out, cols=3, tw=420):
    from PIL import Image, ImageDraw
    ims = [Image.open(p).convert("RGB") for p in shots] + [Image.open(p).convert("RGB") for p in svg_pngs]
    if not ims:
        im = Image.new("RGB", (600, 120), "white")
        ImageDraw.Draw(im).text((10, 50), "no outputs/*.html deck or Graphviz SVG yet", fill="black")
        im.save(out)
        return out
    th = int(tw * SLIDE_H / SLIDE_W)
    rows = (len(ims) + cols - 1) // cols
    W, H = cols * (tw + 8) + 8, rows * (th + 24) + 8
    S = Image.new("RGB", (W, H), (236, 236, 236))
    d = ImageDraw.Draw(S)
    for k, im in enumerate(ims):
        im.thumbnail((tw, th))
        x, y = 8 + (k % cols) * (tw + 8), 8 + (k // cols) * (th + 24)
        S.paste(im, (x, y + 16))
        name = Path((shots + svg_pngs)[k]).stem
        d.text((x, y + 2), name, fill=(0, 0, 0))
    S.save(out)
    return out


def svg_shot(P, svg, png):
    """picture of one SVG as Chromium draws it, scaled to fit the 1280x900 viewport. A full-page screenshot of a bare
    SVG document never completes in the headed Chromium (Page.screenshot timeout 30 s), so the SVG
    is shown through a small HTML page next to the PNG and only the viewport area of the image is captured."""
    png = Path(png)
    png.parent.mkdir(parents=True, exist_ok=True)
    view = png.with_suffix(".view.html")
    view.write_text('<!doctype html><html><body style="margin:8px;background:#fff">'
                    f'<img id="g" src="{Path(svg).resolve().as_uri()}" style="max-width:1264px;max-height:884px;'
                    'width:auto;height:auto;display:block"></body></html>', encoding="utf-8")
    P.goto(view, wait_ms=100)
    try:
        P.pg.wait_for_function("() => document.getElementById('g').complete", timeout=8000)
    except Exception:  # noqa
        pass
    r = P.pg.evaluate("() => { const b = document.getElementById('g').getBoundingClientRect(); "
                      "return [b.left, b.top, b.width, b.height]; }")
    w, h = max(1, min(r[2], 1280 - r[0])), max(1, min(r[3], 900 - r[1]))
    P.pg.screenshot(path=str(png), clip={"x": r[0], "y": r[1], "width": w, "height": h})
    view.unlink(missing_ok=True)
    return str(png)


def look(ws, png, view="all"):
    ws = Path(ws)
    work = ws / "outputs/.deckkit"
    work.mkdir(parents=True, exist_ok=True)
    svgs, decks = find(ws)
    with B.browser() as b:
        P = B.Page(b, viewport=(1280, 900))
        reps = {str(p.resolve()): svg_report(P, p, fonts=True) for p in svgs}
        svg_pngs = []
        if view in ("all", "graphs") or not decks:
            for p in svgs[:3]:
                svg_pngs.append(svg_shot(P, p, work / f"{p.stem}_svg.png"))
        P.close()
        deck, lpx, shots = None, {}, []
        if decks and view in ("all", "deck"):
            D = B.Page(b, viewport=(SLIDE_W, SLIDE_H))
            deck = deck_report(D, decks[0], shots=work / "slides")
            D.close()
            lpx = label_px(deck, decks[0], reps)
            shots = [s["png"] for s in deck["slides"]]
    sheet(shots, svg_pngs, png)
    return str(png), facts(ws, reps, deck, lpx)


def slide(ws, n, deck_path, png):
    ws = Path(ws)
    deck_path = Path(deck_path) if deck_path else (find(ws)[1] or [None])[0]
    if not deck_path or not Path(deck_path).exists():
        raise FileNotFoundError("no revealjs deck in outputs/")
    with B.browser() as b:
        D = B.Page(b, viewport=(SLIDE_W, SLIDE_H))
        rep = deck_report(D, deck_path)
        if not 1 <= n <= rep["n_slides"]:
            raise ValueError(f"slide {n} out of range 1..{rep['n_slides']}")
        D.pg.evaluate("(i) => { const s = Reveal.getSlides()[i]; const x = Reveal.getIndices(s); Reveal.slide(x.h, x.v); }", n - 1)
        D.pg.wait_for_timeout(250)
        s = rep["slides"][n - 1]
        D.pg.evaluate("""(o) => { const box = document.querySelector('.reveal .slides').getBoundingClientRect(); const sc = Reveal.getScale();
            for (const r of o) { const d = document.createElement('div'); d.style.cssText =
              `position:fixed;left:${box.left + r[0] * sc}px;top:${box.top + r[1] * sc}px;width:${r[2] * sc}px;height:${r[3] * sc}px;outline:3px solid red;z-index:99999;pointer-events:none`;
              document.body.appendChild(d); } }""", [o["rect"] for o in s["overflow"]])
        D.pg.screenshot(path=str(png))
        D.close()
    lines = [f"slide {n}/{rep['n_slides']} '{s['heading']}' ({SLIDE_W}x{SLIDE_H})",
             "overflow: " + ("; ".join(f"<{o['tag']}> '{o['text'][:40]}' by {o['over_px']}px at {o['rect']}" for o in s["overflow"]) or "none"),
             "images: " + ("; ".join(f"{im['src']} {im['rect'][2]:.0f}x{im['rect'][3]:.0f} loaded={im['ok']}" for im in s["imgs"]) or "none"),
             "figures: " + ("; ".join(f"#{f['id']} {f['caption']!r}" for f in s["figs"]) or "none"),
             "cross-refs: " + ("; ".join(f"{x['href']}->{x['text']!r}" for x in s["xrefs"]) or "none"),
             "text: " + s["text"][:600]]
    return str(png), lines


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("look"); a.add_argument("--ws", default="."); a.add_argument("-o"); a.add_argument("--view", default="all")  # noqa: E702
    a = sp.add_parser("slide"); a.add_argument("n", type=int); a.add_argument("--ws", default="."); a.add_argument("--deck"); a.add_argument("-o")  # noqa: E702,E501
    a = sp.add_parser("svg"); a.add_argument("file"); a.add_argument("--fonts", action="store_true"); a.add_argument("-o")  # noqa: E702,E501
    a = sp.add_parser("render"); a.add_argument("file"); a.add_argument("-o")  # noqa: E702
    a = ap.parse_args()
    t0 = time.time()
    if a.cmd == "look":
        o = Path(a.o or Path(a.ws) / "outputs/.deckkit/look.png")
        o.parent.mkdir(parents=True, exist_ok=True)
        png, F = look(a.ws, o, a.view)
        print(f"sheet: {png}")
        print("\n".join(F))
    elif a.cmd == "slide":
        o = Path(a.o or Path(a.ws) / f"outputs/.deckkit/slide_{a.n:02d}_full.png")
        o.parent.mkdir(parents=True, exist_ok=True)
        png, L = slide(a.ws, a.n, a.deck, o)
        print(f"image: {png}")
        print("\n".join(L))
    elif a.cmd == "svg":
        png, L = svg_table(a.file, a.fonts, a.o)
        print("\n".join(([f"image: {png}"] if png else []) + L))
    elif a.cmd == "render":
        f = Path(a.file)
        out = Path(a.o or f.with_suffix(".svg"))
        rc, msg = dot_render(f, out)
        print(f"dot rc={rc} {msg}")
        if rc:
            sys.exit(rc)
        print("\n".join(svg_table(out, True, None)[1]))
    print(f"({time.time() - t0:.1f}s)", file=sys.stderr)


def dot_render(dotfile, svg):
    q = subprocess.run(["dot", "-Tsvg", "-o", str(svg), str(dotfile)], capture_output=True, text=True)
    return q.returncode, q.stderr.strip()[:800]


def svg_table(f, fonts=False, png=None):
    """node/edge/cluster table of one Graphviz SVG as Chromium lays it out; png: also a picture of it."""
    f = Path(f)
    with B.browser() as b:
        P = B.Page(b, viewport=(1280, 900))
        r = svg_report(P, f, fonts=fonts)
        if png:
            svg_shot(P, f, png)
        P.close()
    nodes, edges, cl = graph_sets(r)
    L = [f"{f}: viewBox {r['vb']} ({r['width']} x {r['height']}); {len(nodes)} nodes, {len(edges)} edges, {len(cl)} clusters"]
    for g in r["groups"]:
        if g["cls"] == "node":
            sh = g["shapes"][0] if g["shapes"] else {}
            L.append(f"node {g['title']}: {sh.get('kind')} {[round(v, 1) for v in sh.get('bbox', [])]} "
                     + " / ".join(f"'{t['s']}' w={t['bbox'][2]:.1f} {t['family']} {t['size']}"
                                  + (f" fonts={t.get('platform_fonts')}" if 'platform_fonts' in t else "") for t in g["texts"]))
    for e in edges:
        L.append(f"edge {e['from']} -> {e['to']} labels={e['labels']} stroke={e['stroke']} width={e['sw']}")
    for c in cl:
        L.append(f"cluster {c['title']} '{c['label']}' bbox={[round(v, 1) for v in c['bbox'] or []]}")
    L.append("labels outside their node: " + (json.dumps(r["fit"], ensure_ascii=False) if r["fit"] else "none"))
    if r.get("platform_fonts_all"):
        L.append("Chromium platform fonts used: " + ", ".join(r["platform_fonts_all"]))
    return (str(png) if png else None), L


TEMPLATE = """#!/bin/bash
# starter build (written once by Studio chain_start; edit freely): every outputs/*.dot -> SVG with Graphviz dot,
# every outputs/*.qmd -> revealjs HTML with Quarto. Add your own generator step (inputs/ -> .dot/.qmd) first.
set -euo pipefail
cd "$(dirname "$0")/.."
for f in outputs/*.dot; do [ -e "$f" ] && dot -Tsvg -o "${f%.dot}.svg" "$f"; done
cd outputs
for q in *.qmd; do [ -e "$q" ] && quarto render "$q" --to revealjs; done
true
"""


if __name__ == "__main__":
    main()
