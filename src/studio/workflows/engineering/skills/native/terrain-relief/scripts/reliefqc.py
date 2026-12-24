#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Terrain relief QC kit (GDAL python: osgeo, numpy, scipy, Pillow).

  python3 reliefqc.py tiles INPUTS_DIR
      every tile in INPUTS_DIR/tiles.json: size, bounds, pixel size, nodata, height range, declared vertical datum,
      and the height step across every shared tile edge, raw and after applying the datum notes (a correct datum
      treatment leaves ~0 m steps between neighbouring tiles cut from one surface)
  python3 reliefqc.py qc --outputs OUT_DIR --inputs INPUTS_DIR [--sheet sheet.png] [--json]
      dem_mosaic.tif: CRS, pixel size, origin alignment, size, valid fraction, height range
      relief.tif: type/bands, same grid as the mosaic?, DN histogram, zero outside the data?
      shading vs a Lambert model computed from YOUR mosaic (Horn gradients, spec sun/exaggeration, no shadows) on
      sun-lit pixels: correlation, gain; and the same against controls (sun from the opposite side, image flipped
      north/south, x slopes scaled by cos(latitude), exaggeration 1.0) -> which model the render matches
      cast shadows: pixels the ray-marched DEM says are in a cast shadow although they face the sun; how dark they are
      contact sheet: relief | Lambert model | ray-marched shadow mask, with north arrow and seam lines
      PERSPECTIVE VIEW tasks (INPUTS_DIR/view.json present) instead report:
      dem_before.tif / dem_after.tif: CRS, grid, valid fraction, height range, what changed between them
      camera from view.json on YOUR dem_before grid: map position, ground height, meridian convergence (grid azimuth of
      true north), heading in grid terms, focal length in pixels from the horizontal field of view
      view_before.png / view_after.png: mode, size, terrain fraction; the rendered skyline (top alpha >= 128 row per
      column) against the skyline ray-marched from YOUR dem_* and that camera: median / p90 row error and the best
      horizontal shift (a shift of several px = heading off, e.g. by the convergence); alpha above the skyline
      shading of view_before on ray-cast terrain points against the spec sun / the opposite sun; cast-shadow darkness
      whether view_after shows the cut on the skyline; sheet: renders with model (red) and rendered (green) skylines
The functions are importable: read, horn, lambert, cast_shadow, corr, view_camera, skyline, march_hits."""
import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
from osgeo import gdal, osr
from scipy import ndimage

gdal.UseExceptions()


# ------------------------------------------------------------------------------------------------------ raster math
def read(path):
    ds = gdal.Open(str(path))
    b = ds.GetRasterBand(1)
    a = b.ReadAsArray()
    return {"a": a, "gt": ds.GetGeoTransform(), "wkt": ds.GetProjection(), "nodata": b.GetNoDataValue(),
            "W": ds.RasterXSize, "H": ds.RasterYSize, "bands": ds.RasterCount,
            "dtype": gdal.GetDataTypeName(b.DataType)}


def valid_of(r):
    a = r["a"]
    v = np.isfinite(a.astype(np.float64))
    if r["nodata"] is not None:
        v &= a != r["nodata"]
    return v


def filled(z, valid):
    """nearest-neighbour fill of nodata (for gradients only)"""
    z = np.asarray(z, dtype=np.float64)
    if valid.all():
        return z
    idx = ndimage.distance_transform_edt(~valid, return_distances=False, return_indices=True)
    return z[tuple(idx)]


def horn(z, px, py):
    """Horn (3x3) gradients: dz/d(east), dz/d(north) in height units per metre; row 0 = north"""
    p = np.pad(z, 1, mode="edge")
    a, b, c = p[:-2, :-2], p[:-2, 1:-1], p[:-2, 2:]
    d, f = p[1:-1, :-2], p[1:-1, 2:]
    g, h, i = p[2:, :-2], p[2:, 1:-1], p[2:, 2:]
    dzdx = ((c + 2 * f + i) - (a + 2 * d + g)) / (8.0 * px)
    dzdn = ((a + 2 * b + c) - (g + 2 * h + i)) / (8.0 * py)
    return dzdx, dzdn


def sun_vec(az_deg, alt_deg):
    az, alt = math.radians(az_deg), math.radians(alt_deg)
    return np.array([math.sin(az) * math.cos(alt), math.cos(az) * math.cos(alt), math.sin(alt)])


def lambert(z, px, py, az_deg, alt_deg, exag, xscale=1.0):
    """cosine of the angle between the surface normal and the sun, clipped at 0 (no shadows)"""
    gx, gn = horn(z, px, py)
    gx, gn = gx * exag * xscale, gn * exag
    s = sun_vec(az_deg, alt_deg)
    return np.clip((-gx * s[0] - gn * s[1] + s[2]) / np.sqrt(gx * gx + gn * gn + 1.0), 0.0, 1.0)


def cast_shadow(z, px, az_deg, alt_deg, exag, step=0.5, eps=1.0):
    """True where the line from the cell centre towards the sun hits the (exaggerated) DEM: ray-marched in steps
    of `step` pixels with bilinear heights. Includes self-occlusion along the ray."""
    H, W = z.shape
    ze = z * exag
    az, alt = math.radians(az_deg), math.radians(alt_deg)
    dr, dc = -math.cos(az), math.sin(az)                 # one horizontal pixel towards the sun (row 0 = north)
    rise = px * math.tan(alt)                            # height gain of the ray per pixel
    nmax = int(math.ceil((float(ze.max() - ze.min()) / rise) / step)) + 2
    R, Cc = np.mgrid[0:H, 0:W].astype(np.float64)
    shadow = np.zeros((H, W), bool)
    for k in range(1, nmax + 1):
        t = k * step
        rr, cc = R + t * dr, Cc + t * dc
        inside = (rr >= 0) & (rr <= H - 1) & (cc >= 0) & (cc <= W - 1)
        if not inside.any():
            break
        zs = ndimage.map_coordinates(ze, [rr, cc], order=1, mode="nearest")
        shadow |= inside & (zs > ze + t * rise + eps)
    return shadow


def corr(a, b, m):
    x, y = a[m].astype(np.float64), b[m].astype(np.float64)
    if x.size < 10 or x.std() == 0 or y.std() == 0:
        return float("nan")
    return float(np.corrcoef(x, y)[0, 1])


def gain(dn, lam, m):
    """least-squares slope of DN/255 against the Lambert model through the origin"""
    x, y = lam[m].astype(np.float64), dn[m].astype(np.float64) / 255.0
    return float((x * y).sum() / max((x * x).sum(), 1e-9))


def epsg_of(wkt):
    s = osr.SpatialReference()
    s.ImportFromWkt(wkt)
    s.AutoIdentifyEPSG()
    code = s.GetAuthorityCode(None)
    return f"EPSG:{code}" if code else None


def lonlat_to(wkt, lon, lat):
    src, dst = osr.SpatialReference(), osr.SpatialReference()
    src.ImportFromEPSG(4326)
    dst.ImportFromWkt(wkt)
    for s in (src, dst):
        s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    tr = osr.CoordinateTransformation(src, dst)
    pts = tr.TransformPoints([(float(a), float(b)) for a, b in zip(lon, lat)])
    return np.array([p[0] for p in pts]), np.array([p[1] for p in pts])


def latitude_of_centre(r):
    gt, W, H = r["gt"], r["W"], r["H"]
    x, y = gt[0] + gt[1] * W / 2, gt[3] + gt[5] * H / 2
    src, dst = osr.SpatialReference(), osr.SpatialReference()
    src.ImportFromWkt(r["wkt"])
    dst.ImportFromEPSG(4326)
    for s in (src, dst):
        s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return osr.CoordinateTransformation(src, dst).TransformPoint(x, y)[1]


# ------------------------------------------------------------------------------------------------------ tiles
def tiles_report(inputs):
    inputs = Path(inputs)
    meta = json.loads((inputs / "tiles.json").read_text())
    rows, tl = [], []
    for t in meta["tiles"]:
        r = read(inputs / t["file"])
        v = valid_of(r)
        off = float(t.get("geoid_undulation_m", 0.0)) if "ellipsoidal" in t.get("vertical_datum", "").lower() else 0.0
        gt = r["gt"]
        b = (gt[0], gt[3] + gt[5] * r["H"], gt[0] + gt[1] * r["W"], gt[3])
        tl.append((t, r, off, b))
        rows.append({"file": t["file"], "size": [r["W"], r["H"]], "pixel": [gt[1], gt[5]], "bounds_wsen": b,
                     "nodata": r["nodata"], "valid_fraction": round(float(v.mean()), 4),
                     "h_range": [round(float(r["a"][v].min()), 1), round(float(r["a"][v].max()), 1)],
                     "vertical_datum": t.get("vertical_datum"), "correction_m": -off})
    seams = []
    for i in range(len(tl)):
        for j in range(len(tl)):
            if i == j:
                continue
            (ti, ri, oi, bi), (tj, rj, oj, bj) = tl[i], tl[j]
            tol = abs(ri["gt"][1]) * 0.5
            if abs(bi[2] - bj[0]) < tol and min(bi[3], bj[3]) > max(bi[1], bj[1]):      # i west of j
                a, c = ri["a"][:, -1].astype(float), rj["a"][:, 0].astype(float)
                n = min(len(a), len(c))
                raw = float(np.median(c[:n] - a[:n]))
                seams.append({"edge": f"{ti['file']} | {tj['file']} (east-west)", "median_step_raw_m": round(raw, 2),
                              "median_step_after_datum_m": round(raw - oj + oi, 2)})
            if abs(bi[1] - bj[3]) < tol and min(bi[2], bj[2]) > max(bi[0], bj[0]):      # i north of j
                a, c = ri["a"][-1, :].astype(float), rj["a"][0, :].astype(float)
                n = min(len(a), len(c))
                raw = float(np.median(c[:n] - a[:n]))
                seams.append({"edge": f"{ti['file']} over {tj['file']} (north-south)", "median_step_raw_m": round(raw, 2),
                              "median_step_after_datum_m": round(raw - oj + oi, 2)})
    return {"tiles": rows, "seams": seams, "note": "steps between adjacent edge rows/cols include ~1 pixel of real "
                                                    "slope; a datum error shows as tens of metres"}


# ------------------------------------------------------------------------------------------------------ qc
def qc(outputs, inputs, sheet=None):
    outputs, inputs = Path(outputs), Path(inputs)
    spec = json.loads((inputs / "spec.json").read_text())
    RL = spec["relief"]
    az, alt, ex = float(RL["sun_azimuth_deg"]), float(RL["sun_altitude_deg"]), float(RL["vertical_exaggeration"])
    res = {"mosaic": None, "relief": None}
    mp, rp = outputs / "dem_mosaic.tif", outputs / "relief.tif"
    if not mp.is_file():
        res["error"] = "outputs/dem_mosaic.tif missing"
        return res
    m = read(mp)
    gt = m["gt"]
    v = valid_of(m)
    px = float(spec["grid"]["pixel_size_m"])
    res["mosaic"] = {"crs": epsg_of(m["wkt"]), "dtype": m["dtype"], "size": [m["W"], m["H"]], "pixel": [gt[1], gt[5]],
                     "origin": [gt[0], gt[3]], "origin_on_pixel_multiple": bool(abs(gt[0] / px - round(gt[0] / px)) < 1e-6
                                                                                and abs(gt[3] / px - round(gt[3] / px)) < 1e-6),
                     "nodata": m["nodata"], "valid_fraction": round(float(v.mean()), 4),
                     "h_range": [round(float(m["a"][v].min()), 1), round(float(m["a"][v].max()), 1)] if v.any() else None}
    if not rp.is_file():
        res["error"] = "outputs/relief.tif missing"
        return res
    r = read(rp)
    dn = r["a"].astype(np.float64)
    same = r["W"] == m["W"] and r["H"] == m["H"] and np.allclose(r["gt"], gt) and epsg_of(r["wkt"]) == epsg_of(m["wkt"])
    res["relief"] = {"dtype": r["dtype"], "bands": r["bands"], "same_grid_as_mosaic": bool(same),
                     "nodata_tag": r["nodata"], "dn_percentiles_5_50_95": [float(x) for x in np.percentile(dn, [5, 50, 95])],
                     "nonzero_outside_data": int((dn[~v] != 0).sum()) if same else None}
    if not same or not v.any():
        return res
    z = filled(m["a"], v)
    lat = latitude_of_centre(m)
    core = ndimage.binary_erosion(v, iterations=3)
    lam = lambert(z, abs(gt[1]), abs(gt[5]), az, alt, ex)
    sh = cast_shadow(z, abs(gt[1]), az, alt, ex)
    lit = core & ~ndimage.binary_dilation(sh, iterations=2) & (lam > 0.05)
    models = {"spec": lam,
              "sun_from_opposite_side": lambert(z, abs(gt[1]), abs(gt[5]), az + 180.0, alt, ex),
              "x_slopes_scaled_by_cos_lat": lambert(z, abs(gt[1]), abs(gt[5]), az, alt, ex, math.cos(math.radians(lat))),
              "exaggeration_1": lambert(z, abs(gt[1]), abs(gt[5]), az, alt, 1.0)}
    res["shading_on_sunlit_pixels"] = {k: {"corr": round(corr(dn, mm, lit), 4), "gain": round(gain(dn, mm, lit), 3)}
                                       for k, mm in models.items()}
    res["shading_on_sunlit_pixels"]["image_flipped_north_south"] = {
        "corr": round(corr(dn[::-1], lam, lit & lit[::-1]), 4)}
    cast_only = core & sh & (lam >= 0.25)
    res["cast_shadows"] = {"ray_marched_cast_shadow_pixels_facing_sun": int(cast_only.sum()),
                           "their_dn_median": float(np.median(dn[cast_only])) if cast_only.any() else None,
                           "fraction_dark_dn_le_25": round(float((dn[cast_only] <= 25).mean()), 3) if cast_only.any() else None,
                           "sunlit_dn_median": float(np.median(dn[lit])) if lit.any() else None}
    if sheet:
        make_sheet(sheet, dn, lam, sh, v)
        res["sheet"] = str(sheet)
    return res


# ------------------------------------------------------------------------------------------------------ perspective views
def bilinear_at(r, z, x, y):
    """bilinear value of the filled height array z (grid of r) at map coordinates x, y; nan outside the grid"""
    gt = r["gt"]
    col = (np.atleast_1d(np.asarray(x, dtype=np.float64)) - gt[0]) / gt[1] - 0.5
    row = (np.atleast_1d(np.asarray(y, dtype=np.float64)) - gt[3]) / gt[5] - 0.5
    inside = (col >= 0) & (col <= r["W"] - 1) & (row >= 0) & (row <= r["H"] - 1)
    v = ndimage.map_coordinates(z, [row, col], order=1, mode="nearest")
    return np.where(inside, v, np.nan)


def view_camera(view, r, z):
    """level pinhole camera of view.json on grid r: position (map x, y; z = ground + height above ground), heading
    converted from true north to grid north (meridian convergence measured at the viewpoint), focal length in pixels
    from the HORIZONTAL field of view"""
    vp = view["viewpoint"]
    lon, lat = float(vp["lon"]), float(vp["lat"])
    x, y = lonlat_to(r["wkt"], [lon, lon], [lat, lat + 0.01])
    conv = math.degrees(math.atan2(x[1] - x[0], y[1] - y[0]))          # grid azimuth of true north
    g = float(bilinear_at(r, z, [x[0]], [y[0]])[0])
    W, H = int(view["image"]["width"]), int(view["image"]["height"])
    f = (W / 2.0) / math.tan(math.radians(float(view["hfov_deg"])) / 2.0)
    hg = float(view["heading_deg"]) + conv
    hd = math.radians(hg)
    return {"x": float(x[0]), "y": float(y[0]), "ground": g, "z": g + float(vp["height_above_ground_m"]),
            "convergence_deg": conv, "heading_grid_deg": hg, "fw": (math.sin(hd), math.cos(hd)),
            "rt": (math.cos(hd), -math.sin(hd)), "f": f, "W": W, "H": H, "pitch_deg": float(view.get("pitch_deg", 0.0))}


def skyline(cam, r, z, step=10.0):
    """continuous image row (0 = top edge) of the terrain skyline in every image column of the level camera, by
    marching each column's vertical plane through the height field; nan where the column holds no terrain"""
    W = cam["W"]
    a = (np.arange(W) + 0.5 - W / 2.0) / cam["f"]
    dx = cam["fw"][0] + a * cam["rt"][0]
    dy = cam["fw"][1] + a * cam["rt"][1]
    L = np.sqrt(1.0 + a * a)
    dmax = math.hypot(r["W"] * r["gt"][1], r["H"] * r["gt"][5])
    best = np.full(W, -np.inf)
    d = 2 * step
    while d <= dmax:
        t = d / L
        h = bilinear_at(r, z, cam["x"] + t * dx, cam["y"] + t * dy)
        ratio = (h - cam["z"]) / t
        upd = np.isfinite(ratio) & (ratio > best)
        best = np.where(upd, ratio, best)
        d += max(step, d / 600.0)
    return np.where(np.isfinite(best), cam["H"] / 2.0 - cam["f"] * best, np.nan)


def alpha_top(alpha, thr=128):
    """first image row (from the top) whose alpha >= thr, per column; nan for columns without terrain"""
    m = alpha >= thr
    return np.where(m.any(axis=0), np.argmax(m, axis=0).astype(np.float64), np.nan)


def skyline_fit(y_r, y_m, H, margin=2.0, max_shift=15.0):
    """compare a rendered skyline with a model skyline: errors at zero shift and the best horizontal shift"""
    ok = np.isfinite(y_r) & np.isfinite(y_m) & (y_m > margin) & (y_m < H - margin)
    res = {"n_columns": int(ok.sum())}
    if ok.sum() < 20:
        res["error"] = "fewer than 20 columns with a skyline inside the frame"
        return res
    e = y_r[ok] - y_m[ok]
    res.update({"median_abs_px": round(float(np.median(np.abs(e))), 2),
                "p90_abs_px": round(float(np.percentile(np.abs(e), 90)), 2),
                "bias_px": round(float(np.median(e)), 2)})
    cols = np.arange(y_m.size, dtype=np.float64)
    best = (np.inf, 0.0)
    for s in np.arange(-max_shift, max_shift + 1e-9, 0.25):
        ys = np.interp(cols + s, cols, y_m, left=np.nan, right=np.nan)
        m = ok & np.isfinite(ys) & (ys > margin) & (ys < H - margin)
        if m.sum() < 0.8 * ok.sum():
            continue
        med = float(np.median(np.abs(y_r[m] - ys[m])))
        if med < best[0] - 1e-9 or (abs(med - best[0]) <= 1e-9 and abs(s) < abs(best[1])):
            best = (med, float(s))
    res.update({"best_shift_px": best[1], "median_abs_px_at_best_shift": round(best[0], 2)})
    return res


def march_hits(cam, r, z, a, b, dmax=30000.0):
    """first intersection with the height field of the rays through image-plane offsets a (right) and b (up), in
    units of the focal length; returns t (forward depth, nan = no hit) and the horizontal ray vectors"""
    dx = cam["fw"][0] + a * cam["rt"][0]
    dy = cam["fw"][1] + a * cam["rt"][1]
    L = np.sqrt(1.0 + a * a)
    n = a.size
    hit_t = np.full(n, np.nan)
    prev_t = np.zeros(n)
    prev_gap = np.full(n, cam["z"] - cam["ground"])
    active = np.arange(n)
    d = 2.0
    while d <= dmax and active.size:
        t = d / L[active]
        h = bilinear_at(r, z, cam["x"] + t * dx[active], cam["y"] + t * dy[active])
        gap = cam["z"] + t * b[active] - h
        fin = np.isfinite(gap)
        hit = fin & (gap <= 0)
        if hit.any():
            i = active[hit]
            pg = prev_gap[i]
            frac = pg / np.maximum(pg - gap[hit], 1e-9)
            hit_t[i] = prev_t[i] + frac * (t[hit] - prev_t[i])
        keep = fin & ~hit
        prev_t[active[keep]] = t[keep]
        prev_gap[active[keep]] = gap[keep]
        active = active[keep]
        d += max(5.0, d / 600.0)
    return hit_t, dx, dy


def read_view_png(path):
    """8-bit view render -> dict(gray float H x W, alpha uint8 H x W, mode, size)"""
    from PIL import Image
    im = Image.open(path)
    mode, size = im.mode, im.size
    if mode in ("RGBA", "LA"):
        a = np.asarray(im.getchannel("A"), dtype=np.uint8)
    else:
        a = np.full((size[1], size[0]), 255, np.uint8)
    g = np.asarray(im.convert("L") if mode not in ("RGBA", "RGB") else im.getchannel("R"), dtype=np.float64)
    return {"gray": g, "alpha": a, "mode": mode, "size": list(size), "bits": 16 if mode.startswith("I") else 8}


def view_shading(cam, r, z, sun_az_grid, alt, gray, y_sky, stride=6, dmax=25000.0):
    """sample every `stride`-th pixel below the skyline: ray-cast the terrain point it shows, then compare the render
    with a Lambert model at that point (Horn normal of the DEM, spec sun) and with the sun from the opposite side, on
    points not in a ray-marched cast shadow; and report how dark the cast-shadow points that face the sun are"""
    px = abs(r["gt"][1])
    W, H = cam["W"], cam["H"]
    jj, ii = np.mgrid[stride // 2:H:stride, stride // 2:W:stride]
    jj, ii = jj.ravel(), ii.ravel()
    ysk = y_sky[ii]
    sel = np.isfinite(ysk) & (jj + 0.5 > ysk + 3.0)
    jj, ii = jj[sel], ii[sel]
    a = (ii + 0.5 - W / 2.0) / cam["f"]
    b = (H / 2.0 - jj - 0.5) / cam["f"]
    t, dx, dy = march_hits(cam, r, z, a, b, dmax)
    ok = np.isfinite(t)
    jj, ii, a, b, t, dx, dy = jj[ok], ii[ok], a[ok], b[ok], t[ok], dx[ok], dy[ok]
    X, Y = cam["x"] + t * dx, cam["y"] + t * dy
    gx, gn = horn(z, px, px)
    nrm = np.sqrt(gx * gx + gn * gn + 1.0)
    lam = lambert(z, px, px, sun_az_grid, alt, 1.0)
    lam_o = lambert(z, px, px, sun_az_grid + 180.0, alt, 1.0)
    sh = cast_shadow(z, px, sun_az_grid, alt, 1.0)
    sh_wide = ndimage.binary_dilation(sh, iterations=2)
    sh_core = ndimage.binary_erosion(sh, iterations=1)

    def at(grid, order=1):
        gt = r["gt"]
        col = (X - gt[0]) / gt[1] - 0.5
        row = (Y - gt[3]) / gt[5] - 0.5
        return ndimage.map_coordinates(grid.astype(np.float64), [row, col], order=order, mode="nearest")

    L = at(lam)
    Lo = at(lam_o)
    nx, ny, nz = -at(gx / nrm), -at(gn / nrm), at(1.0 / nrm)
    dv = np.sqrt(dx * dx + dy * dy + b * b)
    cos_view = -(dx * nx + dy * ny + b * nz) / dv
    dist = t * np.sqrt(1.0 + a * a)
    dn = gray[jj, ii]
    good = (cos_view > 0.15) & (dist < dmax)
    lit = good & (at(sh_wide, 0) < 0.5) & (L > 0.05)
    cast = good & (at(sh_core, 0) > 0.5) & (L >= 0.25)
    res = {"n_samples": int(jj.size), "n_sunlit": int(lit.sum()),
           "corr_spec_sun": round(corr(dn, L, lit), 4), "corr_sun_opposite": round(corr(dn, Lo, lit), 4),
           "gain": round(gain(dn, L, lit), 3), "cast_shadow_samples_facing_sun": int(cast.sum()),
           "cast_fraction_dark_dn_le_25": round(float((dn[cast] <= 25).mean()), 3) if cast.any() else None,
           "cast_median_dn": float(np.median(dn[cast])) if cast.any() else None,
           "sunlit_fraction_dn_gt_25": round(float((dn[lit & (L >= 0.25)] > 25).mean()), 3)
           if (lit & (L >= 0.25)).any() else None}
    return res


def view_inputs(inputs):
    inputs = Path(inputs)
    return (json.loads((inputs / "spec.json").read_text()), json.loads((inputs / "view.json").read_text()))


def qc_view(outputs, inputs, sheet=None):
    """perspective before/after task: DEM grid facts, then for each view the skyline of the render against the
    skyline predicted from YOUR DEM and the view.json camera (plus the best horizontal shift), and for the 'before'
    view the shading of the visible terrain against the spec sun"""
    outputs, inputs = Path(outputs), Path(inputs)
    spec, view = view_inputs(inputs)
    RN = spec["render"]
    res = {}
    dems, sky = {}, {}
    for k in ("before", "after"):
        p = outputs / f"dem_{k}.tif"
        if not p.is_file():
            res["error"] = f"outputs/dem_{k}.tif missing"
            return res
        m = read(p)
        v = valid_of(m)
        gt = m["gt"]
        res[f"dem_{k}"] = {"crs": epsg_of(m["wkt"]), "dtype": m["dtype"], "size": [m["W"], m["H"]],
                           "pixel": [gt[1], gt[5]], "bounds_wsen": [gt[0], gt[3] + gt[5] * m["H"], gt[0] + gt[1] * m["W"], gt[3]],
                           "valid_fraction": round(float(v.mean()), 4),
                           "h_range": [round(float(m["a"][v].min()), 1), round(float(m["a"][v].max()), 1)] if v.any() else None}
        dems[k] = (m, filled(m["a"], v) if v.any() else None)
    if dems["before"][1] is None:
        return res
    if dems["before"][0]["a"].shape == dems["after"][0]["a"].shape:
        dd = dems["before"][1] - dems["after"][1]
        res["dem_after_minus_before"] = {"changed_pixels": int((np.abs(dd) > 0.01).sum()),
                                         "max_lowering_m": round(float(dd.max()), 1), "max_raise_m": round(float(-dd.min()), 1)}
    m0, z0 = dems["before"]
    cam = view_camera(view, m0, z0)
    res["camera"] = {k: (round(v, 3) if isinstance(v, float) else v) for k, v in cam.items() if k not in ("fw", "rt")}
    renders = {}
    for k in ("before", "after"):
        p = outputs / f"view_{k}.png"
        if not p.is_file():
            res[f"view_{k}"] = {"error": f"outputs/view_{k}.png missing"}
            continue
        im = read_view_png(p)
        renders[k] = im
        mk, zk = dems[k]
        sky[k] = skyline(cam, mk, zk) if zk is not None else None
        info = {"mode": im["mode"], "size": im["size"], "expected_size": [cam["W"], cam["H"]],
                "terrain_fraction": round(float((im["alpha"] >= 128).mean()), 4)}
        if im["size"] == [cam["W"], cam["H"]] and sky[k] is not None:
            info["skyline_vs_model_from_your_dem"] = skyline_fit(alpha_top(im["alpha"]), sky[k], cam["H"])
            above = np.arange(cam["H"])[:, None] < (sky[k][None, :] - 3.0)
            above &= np.isfinite(sky[k])[None, :]
            info["alpha_zero_above_model_skyline"] = round(float((im["alpha"][above] == 0).mean()), 4) if above.any() else None
        res[f"view_{k}"] = info
    if "before" in renders and renders["before"]["size"] == [cam["W"], cam["H"]]:
        conv = cam["convergence_deg"]
        res["shading_before"] = view_shading(cam, m0, z0, float(RN["sun_azimuth_deg"]) + conv,
                                             float(RN["sun_altitude_deg"]), renders["before"]["gray"], sky["before"])
    if sky.get("before") is not None and sky.get("after") is not None and "after" in renders \
            and renders["after"]["size"] == [cam["W"], cam["H"]]:
        notch = np.abs(sky["after"] - sky["before"]) >= 3.0
        ya = alpha_top(renders["after"]["alpha"])
        closer = np.abs(ya - sky["after"]) < np.abs(ya - sky["before"])
        res["cut_on_skyline"] = {"model_notch_columns": int(notch.sum()),
                                 "render_after_closer_to_after_model": round(float(closer[notch].mean()), 3) if notch.any() else None}
    if sheet and renders:
        view_sheet(sheet, renders, sky)
        res["sheet"] = str(sheet)
    return res


def view_sheet(path, renders, sky, maxw=1600):
    """before | after renders on grey, model skyline from the DEMs in red, rendered skyline edge in green"""
    from PIL import Image, ImageDraw
    panels = []
    for k in ("before", "after"):
        if k not in renders:
            continue
        im = renders[k]
        g = np.where(im["alpha"] >= 128, np.clip(im["gray"], 0, 255), 90).astype(np.uint8)
        p = Image.fromarray(g).convert("RGB")
        d = ImageDraw.Draw(p)
        ya = alpha_top(im["alpha"])
        for name, ys, col in (("render", ya, (0, 200, 0)), ("model", sky.get(k), (230, 0, 0))):
            if ys is None or len(ys) != p.width:
                continue
            pts = [(i, float(y)) for i, y in enumerate(ys) if np.isfinite(y)]
            for q in range(1, len(pts)):
                if pts[q][0] == pts[q - 1][0] + 1:
                    d.line([pts[q - 1], pts[q]], fill=col, width=1)
        d.text((6, 4), f"view_{k}.png  (red: skyline predicted from dem_{k}.tif + view.json, green: rendered)", fill=(255, 255, 0))
        panels.append(p)
    gap = 8
    Wt = sum(p.width for p in panels) + gap * (len(panels) - 1)
    Ht = max(p.height for p in panels)
    canvas = Image.new("RGB", (Wt, Ht), (255, 255, 255))
    x = 0
    for p in panels:
        canvas.paste(p, (x, 0))
        x += p.width + gap
    if canvas.width > maxw:
        canvas = canvas.resize((maxw, int(canvas.height * maxw / canvas.width)), Image.BILINEAR)
    canvas.save(path)


def make_sheet(path, dn, lam, sh, v, maxw=1500):
    from PIL import Image, ImageDraw
    H, W = dn.shape
    panels = [np.clip(dn, 0, 255), np.clip(lam * 255.0, 0, 255), np.where(sh, 40, np.where(v, 220, 0))]
    titles = ["relief.tif", "Lambert model from mosaic (no shadows)", "ray-marched cast shadow (dark)"]
    gap, top = 8, 22
    canvas = Image.new("L", (3 * W + 2 * gap, H + top), 255)
    d = ImageDraw.Draw(canvas)
    for k, (p, t) in enumerate(zip(panels, titles)):
        x0 = k * (W + gap)
        canvas.paste(Image.fromarray(p.astype(np.uint8)), (x0, top))
        d.text((x0 + 4, 4), t, fill=0)
        d.line([(x0 + 14, top + 40), (x0 + 14, top + 12)], fill=255, width=3)
        d.text((x0 + 10, top + 42), "N", fill=255)
    if canvas.width > maxw:
        canvas = canvas.resize((maxw, int(canvas.height * maxw / canvas.width)), Image.BILINEAR)
    canvas.convert("RGB").save(path)


def summary_lines(res):
    out = []
    for k, v in res.items():
        if k != "sheet" and v is not None:
            out.append(f"{k}: {json.dumps(v, default=str)}")
    return out


def qc_any(outputs, inputs, sheet=None):
    """map relief task (tiles.json) or perspective view task (view.json), chosen from the inputs"""
    if (Path(inputs) / "view.json").is_file():
        return qc_view(outputs, inputs, sheet)
    return qc(outputs, inputs, sheet)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    t = sp.add_parser("tiles")
    t.add_argument("inputs")
    q = sp.add_parser("qc")
    q.add_argument("--outputs", default="outputs")
    q.add_argument("--inputs", default="inputs")
    q.add_argument("--sheet", default=None)
    q.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if a.cmd == "tiles":
        print(json.dumps(tiles_report(a.inputs), indent=1))
        return
    res = qc_any(a.outputs, a.inputs, a.sheet)
    print(json.dumps(res, indent=1, default=str) if a.json else "\n".join(summary_lines(res)))


if __name__ == "__main__":
    sys.exit(main())
