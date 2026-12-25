#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""layqc.py - read-back QC of a photonics layout (GDS/OASIS) with the KLayout Python module 0.30.14.
usage: layqc LAYOUT.gds [--top CELL] [--rdb REPORT.lyrdb] [--grid 0.001] [--gap-probe 0.3] [--png OUT.png] [--json]
Facts (all lengths in um, angles in degrees, layer map = SiEPIC EBeam):
  dbu, grid      database unit and the number of vertices / instance offsets that are not on --grid
  hierarchy      every cell under the top cell: shapes per layer, child instances (array instances counted per
                 element) and where the top cell places them (x, y, rotation, mirror)
  layers         shape count and bounding box per layer; flags layers outside the EBeam map
  si             merged Si (1/0) polygons: vertices, area, bbox
  pins           SiEPIC pins: PinRec (1/10) paths (centre, outward direction = first->last point, width, length)
                 and the PinRec text label next to each
  bends          curved runs of the merged Si boundary fitted with circles; inner and outer runs with a common
                 centre form a bend: centreline radius (mean of the two), width (difference), turned angle, rms of
                 the fit and the smallest LOCAL centreline radius (circumradius over +-window along the inner edge)
  gaps           the narrowest Si-Si spaces below --gap-probe (KLayout space check, angle limit 80 as in the deck),
                 clustered: minimum gap, location, bbox
  drc            (--rdb) report description, top cell, categories, item count per category and each item's
                 category, cell and location (bbox centre / bbox in um)
--png: overview + zoom (first DRC marker, else the narrowest gap, else the first bend) side by side, EBeam-like
colours, DRC markers in red. Also importable: the measurements can be reused by other checks."""
import argparse
import json
import math
import os
import sys
import tempfile
from pathlib import Path

import klayout.db as kdb
import numpy as np

EBEAM = {"Si": (1, 0), "SiN": (4, 0), "PinRec": (1, 10), "DevRec": (68, 0), "FloorPlan": (99, 0), "M1": (11, 0),
         "M2": (12, 0), "MLOpen": (13, 0), "DeepTrench": (201, 0), "Waveguide": (1, 99), "Text": (10, 0)}
NAME = {v: k for k, v in EBEAM.items()}
MARK = (999, 0)


def r6(x):
    return round(float(x), 6)


def lname(ln, dt):
    return NAME.get((ln, dt), f"{ln}/{dt}")


# ------------------------------------------------------------------------------------------------ loading
def load(path, top=None):
    ly = kdb.Layout()
    ly.read(str(path))
    tops = [c.name for c in ly.top_cells()]
    if top:
        cell = ly.cell(top)
        if cell is None:
            raise SystemExit(f"layqc: no cell {top!r} in {path} (top cells {tops})")
    else:
        cands = list(ly.top_cells())
        if not cands:
            raise SystemExit(f"layqc: {path} has no cells")
        cell = max(cands, key=lambda c: (c.name == Path(path).stem, c.dbbox().area()))
    return ly, cell, tops


def find(ly, ld):
    li = ly.find_layer(ld[0], ld[1])
    return li


def region(ly, cell, ld, merged=True):
    li = find(ly, ld)
    if li is None:
        return kdb.Region()
    r = kdb.Region(cell.begin_shapes_rec(li))
    if merged:
        r.merge()
    return r


def poly_points(p, dbu):
    """hull points of a kdb.Polygon in um, as an (n, 2) array"""
    return np.array([[q.x * dbu, q.y * dbu] for q in p.each_point_hull()], float)


# ------------------------------------------------------------------------------------------------ facts
def hierarchy(ly, top, max_place=200):
    dbu = ly.dbu
    cells = {}
    for ci in [top.cell_index()] + sorted(top.called_cells()):
        c = ly.cell(ci)
        shapes = {}
        for li in ly.layer_indexes():
            n = c.shapes(li).size()
            if n:
                info = ly.get_info(li)
                shapes[f"{info.layer}/{info.datatype}"] = n
        inst = {}
        for i in c.each_inst():
            inst[i.cell.name] = inst.get(i.cell.name, 0) + i.size()
        cells[c.name] = {"shapes": shapes, "instances": inst}
    place = []
    for i in top.each_inst():
        t0 = i.dcplx_trans
        reps = [t0]
        if i.is_regular_array():
            a, b = i.da, i.db
            reps = [kdb.DCplxTrans(kdb.DVector(a.x * ia + b.x * ib, a.y * ia + b.y * ib)) * t0
                    for ia in range(i.na) for ib in range(i.nb)]
        for t in reps:
            if len(place) < max_place:
                place.append({"cell": i.cell.name, "x": r6(t.disp.x), "y": r6(t.disp.y), "rot": r6(t.angle),
                              "mirror": bool(t.is_mirror()), "mag": r6(t.mag)})
    return {"top": top.name, "n_cells": len(cells), "cells": cells, "top_placements": place, "dbu": dbu}


def grid_check(ly, top, grid):
    dbu = ly.dbu
    g = grid / dbu
    out = {"grid": grid, "dbu": dbu, "grid_multiple_of_dbu": abs(g - round(g)) < 1e-6}
    g = max(1, int(round(g)))
    off = n = 0
    first = []
    for li in ly.layer_indexes():
        it = top.begin_shapes_rec(li)
        while not it.at_end():
            sh, t = it.shape(), it.trans()
            if sh.is_text():
                tx = sh.text.transformed(t)
                pts = [kdb.Point(tx.x, tx.y)]
            elif sh.is_polygon() or sh.is_box() or sh.is_path() or sh.is_simple_polygon():
                if sh.is_path():
                    pp = sh.path.transformed(t)
                    pts = list(pp.each_point())
                else:
                    pts = list(sh.polygon.transformed(t).each_point_hull())
            else:
                pts = []
            for p in pts:
                n += 1
                if p.x % g or p.y % g:
                    off += 1
                    if len(first) < 5:
                        first.append([r6(p.x * dbu), r6(p.y * dbu)])
            it.next()
    out.update({"n_points": n, "off_grid": off, "off_grid_first": first})
    return out


def layer_facts(ly, top):
    out = {}
    for li in ly.layer_indexes():
        info = ly.get_info(li)
        r = kdb.Region(top.begin_shapes_rec(li))
        n_txt = 0
        it = top.begin_shapes_rec(li)
        while not it.at_end():
            n_txt += it.shape().is_text()
            it.next()
        if r.is_empty() and not n_txt:
            continue
        b = r.bbox()
        key = f"{info.layer}/{info.datatype}"
        out[key] = {"name": lname(info.layer, info.datatype), "shapes": r.count(), "texts": n_txt,
                    "ebeam": (info.layer, info.datatype) in NAME or info.layer == 99,
                    "bbox": [r6(b.left * ly.dbu), r6(b.bottom * ly.dbu), r6(b.right * ly.dbu), r6(b.top * ly.dbu)]
                    if not r.is_empty() else None}
    return out


def si_facts(ly, top, ld=EBEAM["Si"]):
    r = region(ly, top, ld)
    dbu = ly.dbu
    polys = []
    for p in r.each():
        b = p.bbox()
        polys.append({"vertices": p.num_points_hull(), "holes": p.holes(), "area": r6(p.area() * dbu * dbu),
                      "bbox": [r6(b.left * dbu), r6(b.bottom * dbu), r6(b.right * dbu), r6(b.top * dbu)]})
    return {"n_polygons": len(polys), "area": r6(r.area() * dbu * dbu), "polygons": polys[:50]}


def pins(ly, top, ld=EBEAM["PinRec"]):
    li = find(ly, ld)
    paths, boxes, labels = [], [], []
    if li is not None:
        it = top.begin_shapes_rec(li)
        while not it.at_end():
            sh, t = it.shape(), it.dtrans()
            if sh.is_path():
                p = sh.dpath.transformed(t)
                pts = list(p.each_point())
                if len(pts) >= 2:
                    a, b = pts[0], pts[-1]
                    paths.append({"centre": [r6((a.x + b.x) / 2), r6((a.y + b.y) / 2)],
                                  "direction": r6(math.degrees(math.atan2(b.y - a.y, b.x - a.x)) % 360),
                                  "width": r6(p.width), "length": r6(math.hypot(b.x - a.x, b.y - a.y)),
                                  "points": len(pts), "cell": it.cell().name})
            elif sh.is_text():
                tx = sh.dtext.transformed(t)
                labels.append({"text": tx.string, "x": r6(tx.x), "y": r6(tx.y), "cell": it.cell().name})
            elif sh.is_box() or sh.is_polygon():
                bb = sh.dpolygon.transformed(t).bbox()
                boxes.append({"centre": [r6(bb.center().x), r6(bb.center().y)], "w": r6(bb.width()),
                              "h": r6(bb.height())})
            it.next()
    for p in paths:
        best = None
        for lb in labels:
            d = math.hypot(lb["x"] - p["centre"][0], lb["y"] - p["centre"][1])
            if d < 0.5 and (best is None or d < best[0]):
                best = (d, lb)
        p["label"] = best[1]["text"] if best else None
        p["label_dist"] = r6(best[0]) if best else None
    return {"paths": paths, "boxes": boxes, "labels": labels}


# ------------------------------------------------------------------------------------------------ bends
def fit_circle(P):
    x, y = P[:, 0], P[:, 1]
    A = np.c_[2 * x, 2 * y, np.ones(len(x))]
    sol, *_ = np.linalg.lstsq(A, x * x + y * y, rcond=None)
    cx, cy = sol[0], sol[1]
    r = math.sqrt(max(sol[2] + cx * cx + cy * cy, 0.0))
    for _ in range(20):  # Gauss-Newton on the geometric distance
        d = np.hypot(x - cx, y - cy)
        d[d == 0] = 1e-12
        J = np.c_[-(x - cx) / d, -(y - cy) / d, -np.ones(len(x))]
        res = d - r
        step, *_ = np.linalg.lstsq(J, -res, rcond=None)
        cx, cy, r = cx + step[0], cy + step[1], r + step[2]
        if np.abs(step).max() < 1e-10:
            break
    res = np.hypot(x - cx, y - cy) - r
    return cx, cy, abs(r), float(np.sqrt(np.mean(res * res))), float(np.abs(res).max())


def circumradius(a, b, c):
    ab, bc, ca = np.linalg.norm(b - a), np.linalg.norm(c - b), np.linalg.norm(a - c)
    cr = abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
    return math.inf if cr < 1e-15 else ab * bc * ca / (2 * cr)


def curved_runs(P, max_edge=2.0, max_turn=0.35, min_pts=4):
    """runs of consecutive boundary vertices whose two edges are short and turn the same way"""
    n = len(P)
    if n < 5:
        return []
    ein = P - np.roll(P, 1, axis=0)
    eout = np.roll(P, -1, axis=0) - P
    lin, lout = np.hypot(ein[:, 0], ein[:, 1]), np.hypot(eout[:, 0], eout[:, 1])
    th = np.arctan2(ein[:, 0] * eout[:, 1] - ein[:, 1] * eout[:, 0], (ein * eout).sum(1))
    cur = (np.abs(th) > 1e-7) & (np.abs(th) < max_turn) & (lin < max_edge) & (lout < max_edge)
    sgn = np.sign(th)
    if cur.all():
        start = 0
    else:
        start = int(np.argmin(cur))  # begin scanning at a non-curved vertex so runs do not wrap
    runs, cur_run = [], []
    for k in range(n):
        i = (start + k) % n
        if cur[i] and (not cur_run or sgn[i] == sgn[cur_run[-1]]):
            cur_run.append(i)
        else:
            if len(cur_run) >= min_pts:
                runs.append(cur_run)
            cur_run = [i] if cur[i] else []
    if len(cur_run) >= min_pts:
        runs.append(cur_run)
    out = []
    for run in runs:
        idx = [(run[0] - 1) % n] + run + [(run[-1] + 1) % n]   # the two tangent points lie on the arc too
        Q = P[idx]
        cx, cy, r, rms, mx = fit_circle(Q)
        a0 = math.atan2(Q[0, 1] - cy, Q[0, 0] - cx)
        a1 = math.atan2(Q[-1, 1] - cy, Q[-1, 0] - cx)
        out.append({"pts": Q, "cx": cx, "cy": cy, "r": r, "rms": rms, "max_res": mx,
                    "a0": a0, "a1": a1, "sign": int(sgn[run[0]])})
    return out


def local_radii(Q, win):
    s = np.r_[0, np.cumsum(np.hypot(*np.diff(Q, axis=0).T))]
    out = []
    j = 0
    for k in range(len(Q)):
        if s[k] < win or s[-1] - s[k] < win:
            continue
        while s[j + 1] <= s[k] - win:
            j += 1
        lft = j
        rgt = int(np.searchsorted(s, s[k] + win))
        rgt = min(rgt, len(Q) - 1)
        out.append(circumradius(Q[lft], Q[k], Q[rgt]))
    return out


def bends(ly, top, ld=EBEAM["Si"], win=1.0):
    dbu = ly.dbu
    runs = []
    for p in region(ly, top, ld).each():
        P = poly_points(p, dbu)
        runs += curved_runs(P)
    used, out = set(), []
    order = sorted(range(len(runs)), key=lambda i: runs[i]["r"])
    for i in order:
        if i in used:
            continue
        a = runs[i]
        best = None
        for j in order:
            if j == i or j in used:
                continue
            b = runs[j]
            dc = math.hypot(a["cx"] - b["cx"], a["cy"] - b["cy"])
            if b["r"] > a["r"] and dc < 0.02 * b["r"] + 0.02 and (best is None or dc < best[0]):
                best = (dc, j)
        if best is None:
            continue
        b = runs[best[1]]
        used |= {i, best[1]}
        w = b["r"] - a["r"]
        loc = local_radii(a["pts"], win)
        span = abs(math.degrees(math.atan2(math.sin(a["a1"] - a["a0"]), math.cos(a["a1"] - a["a0"]))))
        out.append({"centre": [r6(a["cx"]), r6(a["cy"])], "radius": r6((a["r"] + b["r"]) / 2), "width": r6(w),
                    "r_inner": r6(a["r"]), "r_outer": r6(b["r"]), "turn_deg": r6(span),
                    "fit_rms": r6(max(a["rms"], b["rms"])), "fit_max_res": r6(max(a["max_res"], b["max_res"])),
                    "local_min_radius": r6(min(loc) + w / 2) if loc else None,
                    "local_max_radius": r6(max(loc) + w / 2) if loc else None,
                    "n_vertices": [len(a["pts"]), len(b["pts"])]})
    single = [{"centre": [r6(runs[i]["cx"]), r6(runs[i]["cy"])], "r_fit": r6(runs[i]["r"]),
               "fit_rms": r6(runs[i]["rms"]), "n_vertices": len(runs[i]["pts"])}
              for i in range(len(runs)) if i not in used]
    out.sort(key=lambda d: (d["centre"][0], d["centre"][1]))
    return {"bends": out, "unpaired_curved_edges": single[:20],
            "min_radius": min((b["radius"] for b in out), default=None),
            "min_local_radius": min((b["local_min_radius"] for b in out if b["local_min_radius"]), default=None)}


# ------------------------------------------------------------------------------------------------ gaps
def seg_dist(e, f):
    def pd(p, a, b):
        ax, ay, bx, by = a.x, a.y, b.x, b.y
        dx, dy = bx - ax, by - ay
        L = dx * dx + dy * dy
        t = 0 if L == 0 else max(0.0, min(1.0, ((p.x - ax) * dx + (p.y - ay) * dy) / L))
        return math.hypot(p.x - ax - t * dx, p.y - ay - t * dy)
    return min(pd(e.p1, f.p1, f.p2), pd(e.p2, f.p1, f.p2), pd(f.p1, e.p1, e.p2), pd(f.p2, e.p1, e.p2))


def gaps(ly, top, probe=0.3, ld=EBEAM["Si"], join=0.5):
    dbu = ly.dbu
    r = region(ly, top, ld)
    eps = r.space_check(int(round(probe / dbu)), False, kdb.Metrics.Euclidian, 80)
    items = []
    for ep in eps.each():
        b = ep.bbox()
        items.append([b.left * dbu, b.bottom * dbu, b.right * dbu, b.top * dbu, seg_dist(ep.first, ep.second) * dbu])
    # cluster boxes that are within `join` of each other
    n = len(items)
    parent = list(range(n))

    def fnd(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(n):
        for j in range(i + 1, n):
            a, b = items[i], items[j]
            if a[0] - join <= b[2] and b[0] - join <= a[2] and a[1] - join <= b[3] and b[1] - join <= a[3]:
                parent[fnd(i)] = fnd(j)
    cl = {}
    for i in range(n):
        cl.setdefault(fnd(i), []).append(items[i])
    out = []
    for lst in cl.values():
        A = np.array(lst)
        bb = [A[:, 0].min(), A[:, 1].min(), A[:, 2].max(), A[:, 3].max()]
        k = int(np.argmin(A[:, 4]))
        out.append({"min_gap": r6(A[k, 4]), "at": [r6((A[k, 0] + A[k, 2]) / 2), r6((A[k, 1] + A[k, 3]) / 2)],
                    "bbox": [r6(v) for v in bb], "n_edge_pairs": len(lst)})
    out.sort(key=lambda d: d["min_gap"])
    return {"probe": probe, "clusters": out}


# ------------------------------------------------------------------------------------------------ DRC report
def rdb_items(path):
    import klayout.rdb as rdb
    db = rdb.ReportDatabase("")
    db.load(str(path))
    cats = []

    def walk(c):
        cats.append(c.path())
        for s in c.each_sub_category():
            walk(s)
    for c in db.each_category():
        walk(c)
    items, counts = [], {}
    for it in db.each_item():
        cat = db.category_by_id(it.category_id()).path()
        cell = db.cell_by_id(it.cell_id())
        bb = kdb.DBox()
        kinds = []
        for v in it.each_value():
            if v.is_polygon():
                bb += v.polygon().bbox()
                kinds.append("polygon")
            elif v.is_edge_pair():
                bb += v.edge_pair().bbox()
                kinds.append("edge_pair")
            elif v.is_box():
                bb += v.box()
                kinds.append("box")
            elif v.is_edge():
                bb += v.edge().bbox()
                kinds.append("edge")
            elif v.is_path():
                bb += v.path().bbox()
                kinds.append("path")
            else:
                kinds.append("other")
        counts[cat] = counts.get(cat, 0) + 1
        items.append({"category": cat, "cell": cell.name() if cell else None, "kinds": sorted(set(kinds)),
                      "at": [r6(bb.center().x), r6(bb.center().y)] if not bb.empty() else None,
                      "bbox": [r6(bb.left), r6(bb.bottom), r6(bb.right), r6(bb.top)] if not bb.empty() else None})
    return {"description": db.description, "top_cell": db.top_cell_name, "generator": db.generator,
            "original_file": db.original_file, "categories": cats, "n_items": len(items), "counts": counts,
            "items": items}


# ------------------------------------------------------------------------------------------------ picture
COLOURS = {(1, 0): (0x2a5bd7, 0x1d3f99, 2), (4, 0): (0x9b59b6, 0x6c3483, 2), (1, 10): (0x00c000, 0x008000, 0),
           (68, 0): (0x00b0b0, 0x00b0b0, 1), (99, 0): (0x909090, 0x606060, 1), (11, 0): (0xd4a017, 0x9a7200, 2),
           (12, 0): (0xe67e22, 0xa04000, 2), MARK: (0xff0000, 0xff0000, 0)}


def render(path, top_name, png, markers, zoom=None, size=900):
    import klayout.lay as lay
    from PIL import Image
    ly = kdb.Layout()
    ly.read(str(path))
    top = ly.cell(top_name)
    mli = ly.layer(MARK[0], MARK[1])
    for b in markers:
        bx = kdb.DBox(b[0], b[1], b[2], b[3]).enlarged(0.03, 0.03)
        top.shapes(mli).insert(kdb.Box.from_dbox(bx.transformed(kdb.DCplxTrans(1 / ly.dbu))))
    tmp = Path(tempfile.mkdtemp(prefix="layqc_", dir=os.environ.get("TMPDIR")))
    g = tmp / "view.gds"
    ly.write(str(g))
    v = lay.LayoutView()
    cv = v.load_layout(str(g), True)
    v.cellview(cv).cell_name = top_name
    v.clear_layers()
    for li in ly.layer_indexes():
        info = ly.get_info(li)
        key = (info.layer, info.datatype)
        fill, frame, style = COLOURS.get(key, (0x808080, 0x404040, 1))
        lp = lay.LayerPropertiesNode()
        lp.source = f"{info.layer}/{info.datatype}@1"
        lp.name = lname(*key)
        lp.fill_color, lp.frame_color = fill, frame
        lp.dither_pattern = {0: 0, 1: 1, 2: 5}[style]
        lp.width = 2 if key == MARK else 1
        v.insert_layer(v.end_layers(), lp)
    v.max_hier()
    v.set_config("background-color", "#ffffff")
    v.set_config("text-visible", "true")
    v.set_config("grid-visible", "false")
    full = top.dbbox().enlarged(1.0, 1.0)
    a = tmp / "a.png"
    v.save_image_with_options(str(a), size, size, 0, 0, 0, full, False)
    ims = [Image.open(a).convert("RGB")]
    if zoom is not None:
        bz = tmp / "b.png"
        v.save_image_with_options(str(bz), size, size, 0, 0, 0, zoom, False)
        ims.append(Image.open(bz).convert("RGB"))
    W = sum(i.width for i in ims) + 10 * (len(ims) - 1)
    out = Image.new("RGB", (W, max(i.height for i in ims)), (255, 255, 255))
    x = 0
    for im in ims:
        out.paste(im, (x, 0))
        x += im.width + 10
    out.save(png)
    return str(png)


# ------------------------------------------------------------------------------------------------ main
def qc(path, top=None, rdb=None, grid=0.001, gap_probe=0.3, png=None):
    ly, cell, tops = load(path, top)
    res = {"file": str(path), "top_cells": tops, "top": cell.name, "dbu": ly.dbu,
           "grid": grid_check(ly, cell, grid), "hierarchy": hierarchy(ly, cell), "layers": layer_facts(ly, cell),
           "si": si_facts(ly, cell), "pins": pins(ly, cell), "bends": bends(ly, cell),
           "gaps": gaps(ly, cell, gap_probe)}
    if rdb:
        res["drc"] = rdb_items(rdb) if Path(rdb).is_file() else {"error": f"{rdb} not found"}
    if png:
        marks = [it["bbox"] for it in res.get("drc", {}).get("items", []) if it.get("bbox")]
        zoom = None
        if marks:
            b = marks[0]
            zoom = kdb.DBox(b[0], b[1], b[2], b[3]).enlarged(1.5, 1.5)
        elif res["gaps"]["clusters"]:
            b = res["gaps"]["clusters"][0]["bbox"]
            zoom = kdb.DBox(b[0], b[1], b[2], b[3]).enlarged(1.0, 1.0)
        elif res["bends"]["bends"]:
            bd = res["bends"]["bends"][0]
            c, rr = bd["centre"], bd["r_outer"] + 1.0
            zoom = kdb.DBox(c[0] - rr, c[1] - rr, c[0] + rr, c[1] + rr)
        try:
            res["png"] = render(path, cell.name, png, marks, zoom)
        except Exception as e:  # noqa: BLE001
            res["png_error"] = f"{type(e).__name__}: {e}"[:300]
    return res


def text_lines(res):
    L = [f"layout {res['file']}: top cell {res['top']} (top cells {res['top_cells']}), dbu {res['dbu']} um"]
    g = res["grid"]
    L.append(f"grid {g['grid']} um: {g['off_grid']} of {g['n_points']} vertices off grid"
             + ("" if g["grid_multiple_of_dbu"] else " (grid is not a multiple of the dbu)")
             + (f", first {g['off_grid_first']}" if g["off_grid"] else ""))
    h = res["hierarchy"]
    L.append(f"hierarchy: {h['n_cells']} cell(s)")
    for name, c in h["cells"].items():
        L.append(f"  cell {name}: shapes {c['shapes']} instances {c['instances']}")
    if h["top_placements"]:
        L.append("  placements in the top cell: " + "; ".join(
            f"{p['cell']}@({p['x']},{p['y']}) r{p['rot']}{' M' if p['mirror'] else ''}" for p in h["top_placements"][:40]))
    for k, v in res["layers"].items():
        L.append(f"layer {k} {v['name']}: {v['shapes']} shapes, {v['texts']} texts, bbox {v['bbox']}"
                 + ("" if v["ebeam"] else "  (not in the EBeam layer map)"))
    s = res["si"]
    L.append(f"Si merged: {s['n_polygons']} polygon(s), area {s['area']} um2 "
             + "; ".join(f"[{p['vertices']} vertices, bbox {p['bbox']}]" for p in s["polygons"][:6]))
    for p in res["pins"]["paths"]:
        L.append(f"pin {p['label']}: centre {p['centre']} dir {p['direction']} width {p['width']} length {p['length']}"
                 f" (cell {p['cell']})")
    if res["pins"]["boxes"]:
        L.append(f"PinRec boxes: {res['pins']['boxes'][:6]}")
    b = res["bends"]
    for x in b["bends"]:
        L.append(f"bend at {x['centre']}: radius {x['radius']} width {x['width']} turn {x['turn_deg']} deg, fit rms "
                 f"{x['fit_rms']} max {x['fit_max_res']}, local radius {x['local_min_radius']}..{x['local_max_radius']}")
    if b["unpaired_curved_edges"]:
        L.append(f"unpaired curved edges: {b['unpaired_curved_edges'][:6]}")
    for c in res["gaps"]["clusters"][:12]:
        L.append(f"Si gap {c['min_gap']} um at {c['at']} (region {c['bbox']}, {c['n_edge_pairs']} edge pairs)")
    if not res["gaps"]["clusters"]:
        L.append(f"no Si-Si gap below {res['gaps']['probe']} um")
    d = res.get("drc")
    if d:
        if "error" in d:
            L.append(f"DRC report: {d['error']}")
        else:
            L.append(f"DRC report '{d['description']}' top cell {d['top_cell']}: {d['n_items']} item(s) {d['counts']}"
                     f" ({len(d['categories'])} categories)")
            for it in d["items"][:30]:
                L.append(f"  {it['category']} in {it['cell']} at {it['at']} bbox {it['bbox']}")
    if res.get("png"):
        L.append(f"picture {res['png']} (left: whole top cell; right: zoom on the first DRC marker / narrowest gap / "
                 "first bend; DRC markers red)")
    if res.get("png_error"):
        L.append(f"picture failed: {res['png_error']}")
    return L


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("layout")
    ap.add_argument("--top")
    ap.add_argument("--rdb")
    ap.add_argument("--grid", type=float, default=0.001)
    ap.add_argument("--gap-probe", type=float, default=0.3)
    ap.add_argument("--png")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    res = qc(a.layout, a.top, a.rdb, a.grid, a.gap_probe, a.png)
    if a.json:
        print(json.dumps(res, default=str))
    else:
        print("\n".join(text_lines(res)))


if __name__ == "__main__":
    sys.exit(main())
