#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""plotkit - native kit for DuckDB -> Plotly offline dashboards (real DuckDB 2.0.1, Plotly 7.2 / plotly.js, Chromium).

  plotkit look [--ws .] [-o sheet.png] [--view all|charts|data]
                                   ONE sheet: every outputs/*.html dashboard as Chromium draws it (offline, network
                                   blocked), plus <= 10 fact lines: file size, plotly.js inline or not, external
                                   resources, every figure and trace as written into the HTML (type, mode, points,
                                   first/last x, sum of y, null y, connectgaps), axis titles, blocked requests/console
                                   errors, freshness against inputs/
  plotkit figure FILE.html [-o fig.json]
                                   the figure data exactly as embedded in the HTML (Plotly.newPlot arguments, typed
                                   arrays decoded): per trace name, x and y values (null = gap)
  plotkit sql "SELECT ..." [--ws .] [-o table.png] [--max-rows 40]
                                   run one DuckDB query from the workspace root (relative paths such as
                                   'inputs/x/*.csv' work) and show the result table as an image + text

Images are written where -o says (default outputs/.plotkit/); open them with your image viewer / Read tool.
Everything runs the real engines; nothing is estimated."""
import argparse
import base64
import contextlib
import json
import os
import re
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
FONTS = HERE.parent / "env/fonts"

NEWPLOT = re.compile(r"Plotly\.(?:newPlot|react)\(\s*")
EXT_REF = re.compile(r"""<(script|link|img|iframe)\b[^>]*?\b(src|href)\s*=\s*["']([^"']+)["']""", re.I)
CSS_IMPORT = re.compile(r"""@import\s+(?:url\()?["']?((?:https?:)?//[^"')\s]+)""", re.I)
PLOTLY_VER = re.compile(r"plotly\.js v(\d+\.\d+\.\d+)")


# ------------------------------------------------------------------------------------------------ figure data
def _decode(o):
    """Plotly.py writes numpy arrays as {"dtype": "f8", "bdata": base64[, "shape"]}; decode to lists (NaN -> None)."""
    if isinstance(o, dict):
        if "bdata" in o and "dtype" in o:
            import numpy as np
            a = np.frombuffer(base64.b64decode(o["bdata"]), dtype=np.dtype(o["dtype"]))
            if o.get("shape"):
                shp = [int(v) for v in str(o["shape"]).split(",")] if not isinstance(o["shape"], list) else o["shape"]
                a = a.reshape(shp)
            out = a.tolist()
            if a.dtype.kind == "f":
                out = _nan_none(out)
            return out
        return {k: _decode(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_decode(v) for v in o]
    return o


def _nan_none(v):
    if isinstance(v, list):
        return [_nan_none(x) for x in v]
    return None if isinstance(v, float) and v != v else v


def figures(html):
    """every Plotly.newPlot/react call in the HTML whose arguments are JSON literals:
    [{"div": id, "data": [trace...], "layout": {...}}]; calls that are not literal JSON are listed with "error"."""
    s = Path(html).read_text(encoding="utf-8", errors="replace")
    dec = json.JSONDecoder()
    out = []
    for m in NEWPLOT.finditer(s):
        i = m.end()
        try:
            div, i = dec.raw_decode(s, i)
            i = s.index(",", i) + 1
            while s[i].isspace():
                i += 1
            data, i = dec.raw_decode(s, i)
            layout = {}
            j = i
            while s[j].isspace():
                j += 1
            if s[j] == ",":
                j += 1
                while s[j].isspace():
                    j += 1
                if s[j] == "{":
                    layout, _ = dec.raw_decode(s, j)
            if not isinstance(div, str) or not isinstance(data, list):
                continue
            out.append({"div": div, "data": _decode(data), "layout": _decode(layout)})
        except (ValueError, IndexError):
            # not a literal-JSON call (e.g. inside the minified plotly.js library, or a call built from JS variables)
            continue
    return out


def offline_report(html):
    s = Path(html).read_text(encoding="utf-8", errors="replace")
    ext, local = [], []
    for tag, attr, url in EXT_REF.findall(s):
        u = url.strip()
        if u.startswith(("http:", "https:", "//")):
            ext.append(f"{tag} {u[:100]}")
        elif tag.lower() == "script" and not u.startswith("data:"):
            local.append(u[:100])
    ext += [f"@import {u[:100]}" for u in CSS_IMPORT.findall(s)]
    v = PLOTLY_VER.findall(s)
    return {"bytes": len(s.encode("utf-8", errors="replace")), "plotly_inline": bool(v), "plotly_version": v[0] if v else None,
            "external": sorted(set(ext)), "local_scripts": sorted(set(local))}


def axis_title(layout, ax):
    a = layout.get(ax) or {}
    t = a.get("title")
    if isinstance(t, dict):
        t = t.get("text")
    return t


def fig_title(layout):
    t = layout.get("title")
    return t.get("text") if isinstance(t, dict) else t


def _short(v):
    if v is None:
        return "null"
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)[:19]


def trace_line(t):
    x, y = t.get("x"), t.get("y")
    x = x if isinstance(x, list) else ([] if x is None else [x])
    y = y if isinstance(y, list) else ([] if y is None else [y])
    nulls = sum(1 for v in y if v is None)
    ys = [v for v in y if isinstance(v, (int, float))]
    mode = t.get("mode") or ""
    cg = t.get("connectgaps")
    return (f"trace {t.get('name')!r} {t.get('type', 'scatter')}{(' ' + mode) if mode else ''}: {len(y)} pts, "
            f"x {_short(x[0]) if x else '-'}..{_short(x[-1]) if x else '-'}, sum y {sum(ys):g}, null y {nulls}"
            + (f", connectgaps {cg}" if cg is not None else ""))


# ------------------------------------------------------------------------------------------------ rendering
def find(ws):
    return sorted(p for p in (Path(ws) / "outputs").glob("*.html") if p.is_file())


def browser_shots(htmls, work):
    """real plotly.js rendering in Chromium (offline: non-file requests aborted and recorded)."""
    import browse as B
    shots, notes = [], []
    with B.browser() as b:
        for h in htmls[:2]:
            P = B.Page(b, viewport=(1280, 760))
            P.goto(h, wait_ms=200)
            try:
                P.pg.wait_for_selector(".js-plotly-plot .main-svg", timeout=15000)
                n_plots = P.pg.evaluate("() => document.querySelectorAll('.js-plotly-plot').length")
            except Exception:  # noqa
                n_plots = 0
            P.pg.wait_for_timeout(300)
            q = Path(work) / f"{h.stem}_page.png"
            P.pg.screenshot(path=str(q), full_page=False)
            shots.append((h.name, q))
            notes.append({"file": h.name, "plots_drawn": n_plots, "blocked": list(P.blocked), "console": list(P.console)})
            P.close()
    return shots, notes


def replot(htmls, work):
    """fallback when Chromium cannot start: the embedded figure data drawn by matplotlib (NOT plotly.js)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    shots = []
    for h in htmls[:2]:
        figs = [f for f in figures(h) if "data" in f]
        n = max(1, len(figs))
        fig, axs = plt.subplots(n, 1, figsize=(12.8, 4.2 * n), squeeze=False)
        for k, f in enumerate(figs):
            ax = axs[k][0]
            for t in f["data"]:
                x, y = t.get("x") or list(range(len(t.get("y") or []))), t.get("y") or []
                y = [float("nan") if v is None else v for v in y]
                if t.get("type") == "bar":
                    ax.bar(range(len(y)), y, label=str(t.get("name")))
                else:
                    ax.plot(range(len(y)), y, marker="o", ms=2, label=str(t.get("name")))
            ax.set_title(f"{h.name}: re-plot of embedded figure data (matplotlib, not plotly.js)")
            ax.legend(fontsize=7)
        q = Path(work) / f"{h.stem}_replot.png"
        fig.savefig(q, dpi=80)
        plt.close(fig)
        shots.append((h.name + " (re-plot)", q))
    return shots


def sheet(shots, out, tw=1280):
    from PIL import Image, ImageDraw
    if not shots:
        im = Image.new("RGB", (640, 120), "white")
        ImageDraw.Draw(im).text((10, 50), "no outputs/*.html yet", fill="black")
        im.save(out)
        return out
    ims = []
    for name, p in shots:
        im = Image.open(p).convert("RGB")
        if im.width > tw:
            im = im.resize((tw, int(im.height * tw / im.width)))
        ims.append((name, im))
    W, H = tw + 16, sum(im.height + 22 for _, im in ims) + 8
    S = Image.new("RGB", (W, H), (236, 236, 236))
    d = ImageDraw.Draw(S)
    y = 8
    for name, im in ims:
        d.text((8, y + 2), name, fill=(0, 0, 0))
        S.paste(im, (8, y + 18))
        y += im.height + 22
    S.save(out)
    return out


def look(ws, png, view="all"):
    ws = Path(ws)
    work = ws / "outputs/.plotkit"
    work.mkdir(parents=True, exist_ok=True)
    htmls = find(ws)
    F = []
    for h in htmls[:2]:
        o = offline_report(h)
        F.append(f"{h.name}: {o['bytes'] / 1e6:.1f} MB; plotly.js " + (f"v{o['plotly_version']} inline" if o["plotly_inline"] else "NOT inline")
                 + (f"; external resources: {o['external'][:3]}" if o["external"] else "; no external resources")
                 + (f"; local scripts: {o['local_scripts'][:3]}" if o["local_scripts"] else ""))
        figs = figures(h)
        if not figs:
            F.append(f"{h.name}: no Plotly.newPlot call with literal JSON figure data found")
        for k, f in enumerate(figs[:2]):
            L = f["layout"]
            F.append(f"{h.name} figure {k + 1}: title {fig_title(L)!r}; x axis {axis_title(L, 'xaxis')!r}"
                     f" ({(L.get('xaxis') or {}).get('type', 'auto')}); y axis {axis_title(L, 'yaxis')!r}; {len(f['data'])} trace(s)")
            for t in f["data"][:5]:
                F.append("  " + trace_line(t))
    if not htmls:
        F.append("no outputs/*.html dashboard yet")
    shots, render = [], None
    if htmls and view in ("all", "charts"):
        try:
            shots, notes = browser_shots(htmls, work)
            bad = [f"{n['file']}: blocked {n['blocked'][:2]}" for n in notes if n["blocked"]] + \
                  [f"{n['file']}: {n['console'][:2]}" for n in notes if n["console"]]
            render = "render: Chromium/plotly.js offline; plots drawn " + ", ".join(f"{n['file']}={n['plots_drawn']}" for n in notes) + \
                     ("; " + "; ".join(bad) if bad else "; no blocked requests, no console errors")
        except Exception as e:  # noqa
            shots = replot(htmls, work)
            why = re.sub(r"\[pid=\d+\]", "", str(e))   # pids differ between calls; keep the reason comparable
            render = f"render: Chromium unavailable ({why[:120]}); sheet = matplotlib re-plot of the embedded figure data"
    if render:
        F.append(render)
    ins = [p for p in (ws / "inputs").rglob("*") if p.is_file()]
    if ins and htmls:
        newest = max(p.stat().st_mtime for p in ins)
        stale = [p.name for p in htmls if p.stat().st_mtime < newest]
        F.append(f"inputs: {len(ins)} files; " + ("outputs newer than all inputs" if not stale else f"STALE (older than an input): {stale[:3]}"))
    if len(F) > 10:   # keep the render/freshness lines, drop surplus trace lines
        F = F[:8] + F[-2:]
    sheet(shots, png)
    return str(png), F


# ------------------------------------------------------------------------------------------------ sql
@contextlib.contextmanager
def _cwd(p):
    old = os.getcwd()
    os.chdir(p)
    try:
        yield
    finally:
        os.chdir(old)


def sql(ws, query, png=None, max_rows=40):
    import duckdb
    with _cwd(ws):
        con = duckdb.connect()
        try:
            rel = con.sql(query)
            if rel is None:
                return None, ["statement executed (no result set)"]
            cols, types = rel.columns, [str(t) for t in rel.types]
            rows = rel.limit(max_rows + 1).fetchall()   # DuckDB 2.0 relations have no fetchmany()/fetchone()
        finally:
            con.close()
    more = len(rows) > max_rows
    rows = rows[:max_rows]
    cells = [[str(c) for c in cols]] + [["NULL" if v is None else str(v)[:40] for v in r] for r in rows]
    wid = [max(len(r[i]) for r in cells) for i in range(len(cols))]
    text = [" | ".join(c.ljust(w) for c, w in zip(r, wid)) for r in cells]
    text.insert(1, "-+-".join("-" * w for w in wid))
    lines = [f"columns: {', '.join(f'{c} {t}' for c, t in zip(cols, types))}",
             f"rows shown: {len(rows)}" + (" (more rows not shown)" if more else "")] + text[:8]
    if png:
        from PIL import Image, ImageDraw, ImageFont
        try:
            font = ImageFont.truetype(str(FONTS / "DejaVuSansMono.ttf"), 13)
        except OSError:   # the font folder is not part of the runtime bundle; same fallback as gamekit and scorekit
            font = ImageFont.load_default()
        W = 16 + 8 * max(len(t) for t in text)
        im = Image.new("RGB", (min(max(W, 300), 2400), 16 + 17 * len(text)), "white")
        d = ImageDraw.Draw(im)
        for k, t in enumerate(text):
            d.text((8, 8 + 17 * k), t, fill=(0, 0, 0), font=font)
        im.save(png)
    return png, lines


TEMPLATE = """#!/bin/bash
# starter build (written by Studio chain_start because none existed): run every outputs/*.py with the pack python
# (DuckDB + Plotly available) from the workspace root. Write your dashboard script there. Edit freely.
set -euo pipefail
cd "$(dirname "$0")/.."
for p in outputs/*.py; do
  [ -e "$p" ] || continue
  python3 "$p"
done
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("look"); a.add_argument("--ws", default="."); a.add_argument("-o"); a.add_argument("--view", default="all")  # noqa: E702
    a = sp.add_parser("figure"); a.add_argument("file"); a.add_argument("-o")  # noqa: E702
    a = sp.add_parser("sql"); a.add_argument("query"); a.add_argument("--ws", default="."); a.add_argument("-o"); a.add_argument("--max-rows", type=int, default=40)  # noqa: E702,E501
    a = ap.parse_args()
    t0 = time.time()
    if a.cmd == "look":
        o = Path(a.o or Path(a.ws) / "outputs/.plotkit/look.png")
        o.parent.mkdir(parents=True, exist_ok=True)
        png, F = look(a.ws, o, a.view)
        print(f"sheet: {png}")
        print("\n".join(F))
    elif a.cmd == "figure":
        figs = figures(a.file)
        js = json.dumps([{"div": f.get("div"),
                          "traces": [{k: t.get(k) for k in ("name", "type", "mode", "x", "y", "connectgaps")} for t in f.get("data", [])],
                          "title": fig_title(f.get("layout", {})), "xaxis_title": axis_title(f.get("layout", {}), "xaxis"),
                          "yaxis_title": axis_title(f.get("layout", {}), "yaxis")} for f in figs], ensure_ascii=False)
        if a.o:
            Path(a.o).write_text(js)
            print(f"written {a.o}")
        else:
            print(js)
    elif a.cmd == "sql":
        o = Path(a.o or Path(a.ws) / "outputs/.plotkit/sql.png")
        o.parent.mkdir(parents=True, exist_ok=True)
        png, L = sql(a.ws, a.query, o, a.max_rows)
        if png:
            print(f"image: {png}")
        print("\n".join(L))
    print(f"({time.time() - t0:.1f}s)", file=sys.stderr)


if __name__ == "__main__":
    main()
