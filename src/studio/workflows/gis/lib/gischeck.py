# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Measurements of a GIS web page against its inputs, used by gissheet.py."""
import json, math, os, shutil, subprocess, sys, time
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gischk as K  # noqa: E402

THR = {"overlap": 0.90, "road_hit": 0.85, "height_tol": 0.1, "base_tol": 0.1, "elev_tol": 1.0, "elev_frac": 0.9,
       "center_m": 5.0, "zoom": 0.02, "angle": 0.2, "min_extrusions": 5}
W = H = 1024


def run_checks(ws, inputs_dir, task, prefix="", shots=None, br=None, expected=None):
    """br: a resident K.Browser (the studio); expected: {building id: height} (default: the task's height rule)."""
    inp = K.Inputs(inputs_dir, task)
    web = ws / "outputs/web"
    fmt, sem, meas = [], [], {}

    def add(lst, cid, ok, **kw):
        lst.append({"id": prefix + cid, "required": True, "pass": bool(ok), **kw})

    add(fmt, "file:index_html", (web / "index.html").is_file())
    add(fmt, "file:make_sh", (ws / "outputs/make.sh").is_file())
    if not (web / "index.html").is_file():
        return fmt, sem, meas
    # ---- tiles (offline decode)
    arch = K.pmtiles_ids(web)
    found = set().union(*[s for a in arch.values() for s in a["layers"].values()]) if arch else set()
    cnt = {}
    for k in ("fill", "line", "building"):
        src = {str(a["id"]) for a, _ in inp.layers[k]}
        cnt[k] = {"source": len(src), "missing": len(src - found)}
    allsrc = {str(a["id"]) for k in ("fill", "line", "building") for a, _ in inp.layers[k]}
    cnt["extra_ids"] = len(found - allsrc - {"None"})
    meas["tiles"] = {n: {"type": a["type"], "max_zoom": a.get("max_zoom"), "layers": {l: len(s) for l, s in a["layers"].items()}} for n, a in arch.items()}
    add(sem, "tiles:pmtiles_vector", any("MVT" in a["type"].upper() for a in arch.values()), archives=list(arch))
    add(sem, "tiles:feature_ids", all(cnt[k]["missing"] == 0 for k in ("fill", "line", "building")) and cnt["extra_ids"] == 0, counts=cnt)
    # ---- browser
    own = br is None
    srv = K.Server(web); br = br or K.Browser()
    try:
        try:
            pg = br.open(srv.url + "index.html", 1280, 800)
        except Exception as e:  # noqa
            add(fmt, "page:loads", False, error=repr(e)[:400])
            return fmt, sem, meas
        add(fmt, "page:loads", True, load_s=round(pg.load_s, 1))
        add(fmt, "page:offline", not pg.external, external=pg.external[:5])
        si = K.style_info(pg); meas["page_errors"] = pg.errors[:5]
        # camera as delivered
        lon, lat = inp.view_lonlat(); c = si["center"]
        dm = math.hypot((c[0] - lon) * 111320 * math.cos(math.radians(lat)), (c[1] - lat) * 110540)
        db = (si["bearing"] - inp.view["bearing"] + 180) % 360 - 180
        add(sem, "camera:initial_view", dm <= THR["center_m"] and abs(si["zoom"] - inp.view["zoom"]) <= THR["zoom"] and
            abs(si["pitch"] - inp.view["pitch"]) <= THR["angle"] and abs(db) <= THR["angle"],
            center_err_m=round(dm, 2), zoom=si["zoom"], pitch=si["pitch"], bearing=si["bearing"], want=inp.view)
        # 3D acceptance view: the view.json camera (so a wrong initial camera is judged once, above)
        K.set_view(pg, {"center": [lon, lat], "zoom": inp.view["zoom"], "pitch": inp.view["pitch"], "bearing": inp.view["bearing"]}, None, True)
        img3 = K.canvas(pg, shots and shots / f"{prefix.strip(':') or 'static'}_view3d.png")
        v3 = {"terrain": si["terrain"], "img_std": round(float(img3.std()), 1)}
        if task["hillshade"]:
            add(sem, "style:hillshade", any(l["type"] == "hillshade" and l["visibility"] != "none" for l in si["layers"]))
        pg.close()
        # top-down acceptance box (heights, terrain, colours, roads)
        pg = br.open(srv.url + "index.html", W, H)
        box, res = inp.box(W, H); cam = inp.box_camera(W, H)
        K.set_view(pg, cam, None, True)
        feats = pg.evaluate(K.EXTRUSIONS_JS)
        add(sem, "view3d:terrain_and_extrusions", v3["terrain"] is not None and v3["img_std"] > 8 and len(feats) >= THR["min_extrusions"],
            extrusions_in_box=len(feats), **v3)   # 3D page as delivered (terrain, not blank) + extrusions in the acceptance box
        exp = expected if expected is not None else {str(a["id"]): inp.expected_height(a) for a, _ in inp.layers["building"]}
        seen, bad_h, bad_b, hows = {}, [], [], set()
        for f in feats:
            i = str(f["props"].get("id")); hows.add(f["how"])
            if i not in exp or exp[i] is None or i in seen:
                continue
            seen[i] = 1
            h, b = f["h"], f["b"] or 0
            if not isinstance(h, (int, float)) or abs((h - b) - exp[i]) > THR["height_tol"]:
                bad_h.append([i, h, b, exp[i]])
            if not isinstance(b, (int, float)) or abs(b) > THR["base_tol"]:
                bad_b.append([i, b])
        n = len(seen)
        add(sem, "buildings:heights", n >= 50 and len(bad_h) <= 0.01 * n, matched=n, bad=len(bad_h), examples=bad_h[:4], how=sorted(hows))
        add(sem, "buildings:on_terrain", n >= 50 and len(bad_b) <= 0.01 * n, matched=n, bad=len(bad_b), examples=bad_b[:4])
        pts = K.dem_points(inp)
        tq = K.terrain_query(pg, [[p[0], p[1]] for p in pts])
        ex = (tq["terrain"] or {}).get("exaggeration", 1) if tq["terrain"] else None
        errs = [abs(e - p[2]) if isinstance(e, (int, float)) else 1e9 for e, p in zip(tq["el"], pts)]
        ok_frac = sum(e <= max(THR["elev_tol"], p[3]) for e, p in zip(errs, pts)) / max(1, len(errs))   # p[3]: DEM cell relief
        add(sem, "terrain:elevation", tq["terrain"] is not None and ex == 1 and len(pts) >= 10 and ok_frac >= THR["elev_frac"],
            exaggeration=ex, n=len(pts), ok_frac=round(ok_frac, 2), median_err_m=round(float(np.median(errs)), 2) if errs else None,
            examples=[[round(p[2], 1), e] for p, e in list(zip(pts, tq["el"]))[:4]])
        # colours: fill layers only, terrain off, vs the QGIS render of the fill layer
        pal = inp.palette()
        K.set_view(pg, cam, ["background", "fill"], False)
        mimg = K.canvas(pg, shots and shots / f"{prefix.strip(':') or 'static'}_fills_maplibre.png")
        Wc, Hc = mimg.shape[1], mimg.shape[0]
        box, res = inp.box(Wc, Hc)
        qimg = K.qgis_render(inp.qgz, box, Wc, Hc, only=[task["names"]["fill"]], out=shots and shots / f"{prefix.strip(':') or 'static'}_fills_qgis.png")
        names = list(pal["fill"]); P = [pal["fill"][k] for k in names] + [(255, 255, 255)]
        qi, qd = K.classify(qimg, P); mi, md = K.classify(mimg, P)
        excl = K.raster_mask([g for _, g in inp.layers["building"]], box, res, Wc, Hc, grow=2)
        ious = {}
        for ci, cn in enumerate(names):
            q = (qi == ci) & (qd < 25) & ~excl; m = (mi == ci) & (md < 25) & ~excl
            if q.sum() >= 400:
                inter = float((q & m).sum())   # overlap = min(recall, precision) of the class mask
                ious[cn] = round(min(inter / max(1, q.sum()), inter / max(1, m.sum())), 3)
        add(sem, "colours:fill_classes", bool(ious) and min(ious.values()) >= THR["overlap"], overlap=ious)
        # roads: fills + lines, sampled along the source centrelines
        K.set_view(pg, cam, ["background", "fill", "line"], False)
        rimg = K.canvas(pg, shots and shots / f"{prefix.strip(':') or 'static'}_roads_maplibre.png")
        LP = [pal["line"][k][0] for k in pal["line"]] + P
        ri, rd = K.classify(rimg, LP)
        lnames = list(pal["line"]); hits = {k: [0, 0] for k in lnames}
        import shapely
        from shapely.strtree import STRtree
        geoms = [g for _, g in inp.layers["line"]]; tree = STRtree(geoms)
        for a, g in inp.layers["line"]:
            k = str(a["class"])
            if k not in hits:
                continue
            L = g.length; step = 10 * res
            for t in np.arange(step / 2, L, step):
                p = g.interpolate(t); px, py = K.to_px(box, res, p.x, p.y)
                if not (3 <= px < Wc - 3 and 3 <= py < Hc - 3):
                    continue
                near = tree.query(p.buffer(8 * res))
                if any(str(inp.layers["line"][j][0]["class"]) != k for j in near):
                    continue
                y, x = int(py), int(px); win_i = ri[y - 1:y + 2, x - 1:x + 2]; win_d = rd[y - 1:y + 2, x - 1:x + 2]
                hits[k][1] += 1
                hits[k][0] += bool(((win_i == lnames.index(k)) & (win_d < 40)).any())
        rates = {k: round(h / n_, 3) for k, (h, n_) in hits.items() if n_ >= 30}
        add(sem, "colours:road_classes", bool(rates) and min(rates.values()) >= THR["road_hit"], hit_rate=rates)
        pg.close()
    finally:
        if own:
            br.close()
        srv.close()
    return fmt, sem, meas
