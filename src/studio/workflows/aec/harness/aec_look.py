# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""AEC look: ONE sheet + <= 10 fact lines for the chain inputs/building.json -> (agent's make.sh) -> outputs/site/model.ifc
-> outputs/site/index.html. Used by the studio (resident browser) and cold (`look_cold`: a fresh browser);
same files -> same sheet and facts.
Sheet: 2 rows x 2 tiles. Left = the SOURCE look: model.ifc tessellated by ifcopenshell and drawn flat with view.json's
camera / palette / hidden classes (an independent software rasteriser, no browser). Right = the TARGET look: the page
screenshot from the same camera. Row 1 = whole model, row 2 = one storey (`?storey=NAME`; the IFC side draws only the
elements contained in that storey).
usage (cold): python3 harness/aec_look.py WS OUT.png [--storey NAME]   -> prints the fact lines"""
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

import numpy as np
from PIL import Image, ImageDraw

A = Path(__file__).resolve().parents[1]
import aec_metrics as aeccheck

COUNT_CLASSES = aeccheck.COUNT_CLASSES
TILE = (480, 320)
LABEL_H = 18


# ------------------------------------------------------------------------------------------------ IFC side
def ifc_model(path):
    """-> dict: per element (class, storey name, world triangles in metres) + model facts. Raises on unreadable IFC."""
    import ifcopenshell
    import ifcopenshell.geom
    import ifcopenshell.util.element as UE
    import ifcopenshell.util.unit as UU
    f = ifcopenshell.open(str(path))
    st = ifcopenshell.geom.settings()
    st.set("use-world-coords", True)
    els = []
    it = ifcopenshell.geom.iterator(st, f, 1)
    if it.initialize():
        while True:
            sh = it.get()
            e = f.by_id(sh.id)
            v = np.array(sh.geometry.verts, dtype=float).reshape(-1, 3)
            t = np.array(sh.geometry.faces, dtype=int).reshape(-1, 3)
            c = UE.get_container(e)
            els.append({"cls": e.is_a(), "storey": c.Name if c is not None and c.is_a("IfcBuildingStorey") else None,
                        "tris": v[t] if len(t) else np.zeros((0, 3, 3))})
            if not it.next():
                break
    counts = {k: len(f.by_type(k)) for k in COUNT_CLASSES}
    mc = f.by_type("IfcMapConversion")
    mp = None
    if mc:
        m = mc[0]
        mp = {"eastings": m.Eastings, "northings": m.Northings, "orthogonal_height": m.OrthogonalHeight,
              "x_axis_abscissa": m.XAxisAbscissa, "x_axis_ordinate": m.XAxisOrdinate, "scale": m.Scale}
    storeys = [s.Name for s in sorted(f.by_type("IfcBuildingStorey"), key=lambda s: s.Elevation or 0)]
    wins = f.by_type("IfcWindow")
    sp = f.by_type("IfcSpace")
    return {"els": els, "counts": counts, "map": mp, "storeys": storeys, "unit_scale": UU.calculate_unit_scale(f),
            "schema": f.schema, "windows_filling": sum(bool(w.FillsVoids) for w in wins), "windows": len(wins),
            "openings_voiding": sum(bool(o.VoidsElements) for o in f.by_type("IfcOpeningElement")),
            "spaces_aggregated": sum(any(r.RelatingObject.is_a("IfcBuildingStorey") for r in s.Decomposes) for s in sp),
            "spaces": len(sp)}


def look_at(cam, w, h):
    p, t, u = (np.array(cam[k], dtype=float) for k in ("position", "target", "up"))
    fwd = t - p
    fwd /= np.linalg.norm(fwd)
    right = np.cross(fwd, u)
    right /= np.linalg.norm(right)
    up = np.cross(right, fwd)
    fy = 1.0 / np.tan(np.radians(cam["fov_deg"]) / 2)
    return p, np.stack([right, up, fwd]), fy * h / 2, cam.get("near", 0.1)


def raster(model, view, storey=None):
    """Flat z-buffered render of the drawable elements (every element when storey is None) -> RGB uint8 HxWx3."""
    w, h = view["image"]
    bg = np.array(aeccheck.hex_rgb(view["background"]), dtype=np.uint8)
    img = np.empty((h, w, 3), np.uint8)
    img[:] = bg
    zb = np.full((h, w), np.inf)
    p, R, f, near = look_at(view["camera"], w, h)
    hidden = set(view.get("hidden_classes") or [])
    for e in model["els"]:
        if e["cls"] in hidden or (storey is not None and e["storey"] != storey) or not len(e["tris"]):
            continue
        col = np.array(aeccheck.hex_rgb((view.get("palette") or {}).get(e["cls"], "#888888")), dtype=np.uint8)
        c = (e["tris"] - p) @ R.T                     # camera frame: x right, y up, z forward
        for tri in c:
            if (tri[:, 2] <= near).any():
                continue
            sx = w / 2 + f * tri[:, 0] / tri[:, 2]
            sy = h / 2 - f * tri[:, 1] / tri[:, 2]
            x0, x1 = max(int(np.floor(sx.min())), 0), min(int(np.ceil(sx.max())), w - 1)
            y0, y1 = max(int(np.floor(sy.min())), 0), min(int(np.ceil(sy.max())), h - 1)
            if x0 > x1 or y0 > y1:
                continue
            den = (sy[1] - sy[2]) * (sx[0] - sx[2]) + (sx[2] - sx[1]) * (sy[0] - sy[2])
            if abs(den) < 1e-12:
                continue
            gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
            a = ((sy[1] - sy[2]) * (gx - sx[2]) + (sx[2] - sx[1]) * (gy - sy[2])) / den
            b = ((sy[2] - sy[0]) * (gx - sx[2]) + (sx[0] - sx[2]) * (gy - sy[2])) / den
            g = 1 - a - b
            ins = (a >= 0) & (b >= 0) & (g >= 0)
            if not ins.any():
                continue
            z = 1.0 / (a / tri[0, 2] + b / tri[1, 2] + g / tri[2, 2])
            sub = zb[y0:y1 + 1, x0:x1 + 1]
            m = ins & (z < sub)
            sub[m] = z[m]
            img[y0:y1 + 1, x0:x1 + 1][m] = col
    return img


def storey_bboxes(model, view):
    hidden = set(view.get("hidden_classes") or [])
    out = {}
    for e in model["els"]:
        if e["cls"] in hidden or e["storey"] is None or not len(e["tris"]):
            continue
        v = e["tris"].reshape(-1, 3)
        lo, hi = v.min(0), v.max(0)
        if e["storey"] in out:
            o = out[e["storey"]]
            lo, hi = np.minimum(lo, o[:3]), np.maximum(hi, o[3:])
        out[e["storey"]] = np.concatenate([lo, hi])
    return {k: [round(float(x), 4) for x in v] for k, v in out.items()}


# ------------------------------------------------------------------------------------------------ sheet + facts
def _tile(img, label):
    im = Image.fromarray(img).resize(TILE, Image.BILINEAR) if img is not None else Image.new("RGB", TILE, (90, 90, 90))
    t = Image.new("RGB", (TILE[0], TILE[1] + LABEL_H), (30, 30, 30))
    t.paste(im, (0, LABEL_H))
    ImageDraw.Draw(t).text((4, 3), label, fill=(240, 240, 240))
    return t


def sheet(rows):
    """rows = [(ifc_img, page_img, caption)] -> one PIL image (IFC tile left, page tile right)."""
    W, H = TILE[0] * 2 + 4, (TILE[1] + LABEL_H) * len(rows) + 2 * (len(rows) - 1)
    s = Image.new("RGB", (W, H), (0, 0, 0))
    for i, (a, b, cap) in enumerate(rows):
        y = i * (TILE[1] + LABEL_H + 2)
        s.paste(_tile(a, f"IFC (ifcopenshell) {cap}"), (0, y))
        s.paste(_tile(b, f"page (index.html) {cap}"), (TILE[0] + 4, y))
    return s


def fg(img, bg):
    return np.abs(img.astype(int) - np.array(aeccheck.hex_rgb(bg))).sum(-1) > 12


def iou(a, b):
    u = (a | b).sum()
    return float((a & b).sum() / u) if u else 1.0


def on_palette(page, view):
    """share of drawn page pixels within dE 3 of a palette colour, and the palette colours not found at all."""
    m = fg(page, view["background"])
    if not m.any():
        return 0.0, []
    px = page[m].reshape(-1, 3)[:: max(1, int(m.sum() // 20000))].astype(float)
    near_any = np.zeros(len(px), bool)
    missing = []
    for cls, h in (view.get("palette") or {}).items():
        if cls in (view.get("hidden_classes") or []):
            continue
        hit = aeccheck.delta_e(px, aeccheck.hex_rgb(h)[None]) < 3
        near_any |= hit
        if hit.mean() < 0.002:
            missing.append(cls)
    return float(near_any.mean()), missing


def _fmt_counts(c):
    return " ".join(f"{k[3:]} {v}" for k, v in c.items() if v)


def facts(build, model, model_err, page, page_st, view, inp, storey, ious, pal):
    fl = []
    if build is not None:
        fl.append(f"build: sh outputs/make.sh {'ok' if build['ok'] else 'FAILED rc ' + str(build['rc'])} in {build['secs']} s"
                  + ("" if build["ok"] else " | " + build["tail"]))
    if model is None:
        fl.append(f"IFC: cannot read outputs/site/model.ifc: {model_err}")
    else:
        us = model["unit_scale"]
        fl.append(f"IFC: {model['schema']}, length unit {'millimetre' if abs(us - 0.001) < 1e-9 else 'metre' if us == 1 else us} | "
                  + _fmt_counts(model["counts"]))
        nb = {"IfcBuildingStorey": len(inp.get("storeys", [])), "IfcWall": len(inp.get("walls", [])),
              "IfcSlab": len(inp.get("slabs", [])), "IfcWindow": len(inp.get("windows", [])), "IfcSpace": len(inp.get("spaces", []))}
        diff = [f"{k[3:]} IFC {model['counts'][k]} vs JSON {v}" for k, v in nb.items() if model["counts"].get(k) != v]
        fl.append("IFC vs building.json counts: " + ("match" if not diff else "MISMATCH " + "; ".join(diff)))
        fl.append(f"IFC relations: windows filling an opening {model['windows_filling']}/{model['windows']}, openings voiding a "
                  f"wall {model['openings_voiding']}/{model['counts']['IfcOpeningElement']}, spaces aggregated into a storey "
                  f"{model['spaces_aggregated']}/{model['spaces']}")
    if not page or page.get("error") or not page.get("report"):
        fl.append("page: NOT READY " + str((page or {}).get("error") or "no report")[:300])
    else:
        r = page["report"]
        cons = [c for c in page.get("console", []) if c.startswith(("error", "pageerror"))]
        fl.append("page: ready" + (f", {len(cons)} console errors: {cons[0][:160]}" if cons else ", no console errors")
                  + (f", blocked {page['blocked'][:2]}" if page.get("blocked") else ""))
        if model is not None:
            pc = r.get("counts") or {}
            bad = [f"{k[3:]} page {pc.get(k)} vs IFC {v}" for k, v in model["counts"].items() if pc.get(k) != v]
            fl.append("page AEC_VIEW.counts vs IFC: " + ("match" if not bad else "MISMATCH " + "; ".join(bad)))
            pm, im = r.get("map") or {}, model["map"] or {}
            bad = [f"{k} page {pm.get(k)} vs IFC {v}" for k, v in im.items()
                   if not isinstance(pm.get(k), (int, float)) or abs(pm[k] - (v or 0)) > 1e-6 * max(1, abs(v or 0))]
            fl.append("page AEC_VIEW.map vs IFC MapConversion: " + ("no IfcMapConversion in IFC" if not im else
                                                                    "match" if not bad else "MISMATCH " + "; ".join(bad)))
            sb, ib = r.get("storey_bboxes") or {}, storey_bboxes(model, view)
            dev = {k: (max(abs(a - b) for a, b in zip(sb[k], v)) if isinstance(sb.get(k), list) and len(sb[k]) == 6 else None)
                   for k, v in ib.items()}
            fl.append("page storey_bboxes vs IFC geometry (max deviation, m): "
                      + ", ".join(f"{k} {'MISSING' if d is None else round(d, 3)}" for k, d in dev.items())
                      + ("" if set(sb) <= set(ib) else f"; extra on page {sorted(set(sb) - set(ib))}"))
        if page_st is not None:
            rs = page_st.get("report") or {}
            fl.append(f"?storey={storey}: page storey_filter {rs.get('storey_filter')!r}"
                      + ("" if not page_st.get("error") else " ERROR " + str(page_st["error"])[:200]))
    if ious:
        fl.append("drawn-pixel overlap IFC vs page (IoU): " + ", ".join(f"{k} {v:.3f}" for k, v in ious.items())
                  + (f" | page pixels on palette colours {pal[0]:.0%}" + (f", palette classes not on screen {pal[1]}" if pal[1] else "")
                     if pal else ""))
    return fl[:10]


def compose(ws, page_shot, build=None, storey=None):
    """page_shot(query, out_png) -> capture dict (resident or cold browser). -> (sheet PIL, facts, rec)."""
    ws = Path(ws)
    site = ws / "outputs/site"
    view = json.loads((ws / "inputs/view.json").read_text())
    inp = json.loads((ws / "inputs/building.json").read_text())
    rec = {}
    t = time.time()
    try:
        model, model_err = ifc_model(site / "model.ifc"), None
    except Exception as e:  # noqa: BLE001
        model, model_err = None, f"{type(e).__name__}: {str(e)[:200]}"
    rec["ifc_secs"] = round(time.time() - t, 2)
    names = (model or {}).get("storeys") or [s["name"] for s in inp.get("storeys", [])]
    if storey is None and names:
        storey = names[-1]
    td = Path(tempfile.mkdtemp(prefix="look_", dir=None))
    t = time.time()
    if (site / "index.html").is_file():
        page = page_shot("", td / "page.png")
    else:   # no page to open: do not wait out the ready timeout
        page = {"error": "no outputs/site/index.html"}
    if not storey:
        page_st = None
    elif page.get("error"):   # the whole-model shot failed: the storey shot would fail (and wait) the same way
        page_st = {"error": "not taken (whole-model page shot failed)"}
    else:
        page_st = page_shot("storey=" + quote(storey), td / "page_st.png")
    rec["page_secs"] = round(time.time() - t, 2)

    def img(p, cap):
        return np.array(Image.open(p).convert("RGB")) if cap and not cap.get("error") and p.exists() else None
    pi, ps = img(td / "page.png", page), img(td / "page_st.png", page_st)
    t = time.time()
    ii = raster(model, view) if model else None
    iis = raster(model, view, storey) if model and storey else None
    rec["raster_secs"] = round(time.time() - t, 2)
    ious = {}
    for k, a, b in (("model", ii, pi), (f"storey {storey}", iis, ps)):
        if a is not None and b is not None and a.shape == b.shape:
            ious[k] = iou(fg(a, view["background"]), fg(b, view["background"]))
    pal = on_palette(pi, view) if pi is not None else None
    rows = [(ii, pi, "whole model")] + ([(iis, ps, f"?storey={storey}")] if storey else [])
    fl = facts(build, model, model_err, page, page_st, view, inp, storey, ious, pal)
    for p in td.iterdir():
        p.unlink()
    td.rmdir()
    rec.update(storey=storey, iou=ious)
    return sheet(rows), fl, rec


def cold_shot(site, view):
    def shot(query, out):
        return aeccheck.capture(site, out, view, query)
    return shot


def look_cold(ws, storey=None):
    ws = Path(ws)
    view = json.loads((ws / "inputs/view.json").read_text())
    return compose(ws, cold_shot(ws / "outputs/site", view), None, storey)


if __name__ == "__main__":
    a = sys.argv[1:]
    st = a[a.index("--storey") + 1] if "--storey" in a else None
    s, fl, _ = look_cold(a[0], st)
    s.save(a[1])
    print("\n".join(fl))
