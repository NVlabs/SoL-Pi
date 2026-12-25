# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""vizqc.py: measure ParaView -> Blender scientific figures against their spec (run with pvpython).

usage:
  vizqc qc --outputs outputs --inputs inputs [--sheet qc.png] [--json]
  vizqc surface outputs/some_surface.vtp [--inputs inputs]   (facts of one surface only)

What it measures (the spec is inputs/spec.json):
  SURFACES (each .vtp named in spec "surfaces"):
    - points, triangles, area, bounding box;
    - if the spec has an "isosurface": the field's iso array sampled (trilinear) at your vertices vs the iso value;
    - the colour array (spec "color.array") at your vertices vs the same quantity sampled from the field
      (a magnitude is taken of the grid vectors first, then interpolated, as a Calculator + Contour would);
    - for time series (spec "field.pvd"): which time step of the .pvd your surface's values match best.
  VIEWS (each image in spec "views"):
    - size, mode and bit depth;
    - a pinhole model of the spec camera (position, look_at, up, vertical_fov_deg; image rows top-down);
    - YOUR surface rasterised (z-buffer, perspective-correct interpolation of the colour array) and mapped
      through the spec colour table and range: this is the image your surface should give;
    - IoU of your alpha mask vs that model;
    - whether your opaque pixels touch the image border;
    - colour differences in the interior (max channel |dDN|): median, p95, fraction <= 6 DN;
    - the same differences under wrong models, to show what went wrong:
      sRGB values used as linear colours (too bright), decoded twice (too dark), auto range (data min/max),
      and a mirror/rotated geometry is visible as a low IoU.
  COLORBAR (spec "colorbar.image"):
    - finds the row or column that follows the colour table, its coverage of the table and its direction.

The pinhole model: forward f = normalize(look_at - position), right r = normalize(f x up), true up u = r x f;
  focal_px = (H/2) / tan(vertical_fov/2); a point p maps to x = W/2 + focal_px (p-c).r / (p-c).f,
  y = H/2 - focal_px (p-c).u / (p-c).f, pixel (i, j) has its centre at (i + 0.5, j + 0.5).
  This is a Blender camera with sensor_fit VERTICAL and angle_y = vertical_fov looking along -Z_local with +Y_local up.
Colour mapping: t = clamp((value - lo) / (hi - lo), 0, 1); the table's entries are at t = i/(n-1) with linear
  interpolation between them; table values are sRGB in 0..1; expected pixel DN = round(255 * colour)."""
import argparse
import json
import math
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage
from scipy.spatial import cKDTree
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkFiltersCore import vtkTriangleFilter
from vtkmodules.vtkIOXML import vtkXMLImageDataReader, vtkXMLPolyDataReader


# ------------------------------------------------------------------------------------------------ inputs
def load_spec(inputs):
    return json.loads((Path(inputs) / "spec.json").read_text())


def color_table(inputs, spec):
    t = json.loads((Path(inputs) / spec["color"]["table"]).read_text())
    return np.asarray(t["rgb"], dtype=np.float64)


def lut(table, t):
    t = np.clip(np.asarray(t, dtype=np.float64), 0.0, 1.0)
    x = np.linspace(0.0, 1.0, len(table))
    return np.stack([np.interp(t, x, table[:, c]) for c in range(3)], axis=-1)


def srgb_encode(lin):
    lin = np.clip(lin, 0.0, 1.0)
    return np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * np.power(lin, 1 / 2.4) - 0.055)


def srgb_decode(s):
    s = np.clip(s, 0.0, 1.0)
    return np.where(s <= 0.04045, s / 12.92, np.power((s + 0.055) / 1.055, 2.4))


def read_vti(path):
    r = vtkXMLImageDataReader()
    r.SetFileName(str(path))
    r.Update()
    im = r.GetOutput()
    nx, ny, nz = im.GetDimensions()
    if nx * ny * nz == 0:
        raise ValueError(f"cannot read image data {path}")
    out = {"dims": (nx, ny, nz), "origin": im.GetOrigin(), "spacing": im.GetSpacing(), "arrays": {}}
    pd = im.GetPointData()
    for i in range(pd.GetNumberOfArrays()):
        a = pd.GetArray(i)
        v = vtk_to_numpy(a)
        nc = a.GetNumberOfComponents()
        out["arrays"][a.GetName()] = v.reshape(nz, ny, nx) if nc == 1 else v.reshape(nz, ny, nx, nc)
    return out


def pvd_steps(pvd):
    """[(time, file path)] of a ParaView .pvd collection, sorted by time"""
    pvd = Path(pvd)
    steps = []
    for ds in ET.parse(pvd).getroot().iter("DataSet"):
        steps.append((float(ds.get("timestep")), pvd.parent / ds.get("file")))
    return sorted(steps)


def field_files(inputs, spec):
    f = spec["field"]
    if "pvd" in f:
        return pvd_steps(Path(inputs) / f["pvd"])
    return [(None, Path(inputs) / f["file"])]


def scalar_grid(F, spec_color):
    """the colour quantity on the grid: an array, or the magnitude of a vector array, in the spec's colour units
    (value = field * field_scale + field_offset, e.g. kelvin -> degC: scale 1, offset -273.15)"""
    if spec_color.get("magnitude_of"):
        v = F["arrays"][spec_color["magnitude_of"]].astype(np.float64)
        g = np.sqrt((v * v).sum(axis=-1))
    else:
        g = F["arrays"][spec_color["field_array"]].astype(np.float64)
    return g * float(spec_color.get("field_scale", 1.0)) + float(spec_color.get("field_offset", 0.0))


def sample(F, grid, P):
    o, s = F["origin"], F["spacing"]
    coords = [(P[:, 2] - o[2]) / s[2], (P[:, 1] - o[1]) / s[1], (P[:, 0] - o[0]) / s[0]]
    return ndimage.map_coordinates(np.asarray(grid, dtype=np.float64), coords, order=1, mode="nearest")


# ------------------------------------------------------------------------------------------------ surfaces
def read_surface(path):
    path = Path(path)
    if path.suffix.lower() != ".vtp":
        raise ValueError(f"{path.name}: expected a VTK XML PolyData .vtp file")
    r = vtkXMLPolyDataReader()
    r.SetFileName(str(path))
    r.Update()
    t = vtkTriangleFilter()
    t.SetInputConnection(r.GetOutputPort())
    t.PassVertsOff()
    t.PassLinesOff()
    t.Update()
    pd = t.GetOutput()
    if pd.GetNumberOfPoints() == 0 or pd.GetNumberOfPolys() == 0:
        raise ValueError(f"{path.name}: no points or no polygons")
    P = vtk_to_numpy(pd.GetPoints().GetData()).astype(np.float64)
    tris = vtk_to_numpy(pd.GetPolys().GetConnectivityArray()).astype(np.int64).reshape(-1, 3)
    arrays = {}
    d = pd.GetPointData()
    for i in range(d.GetNumberOfArrays()):
        a = d.GetArray(i)
        if a is not None and a.GetName():
            arrays[a.GetName()] = vtk_to_numpy(a).astype(np.float64)
    return {"P": P, "tris": tris, "arrays": arrays}


def area(S):
    P, T = S["P"], S["tris"]
    c = np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])
    return float(0.5 * np.sqrt((c * c).sum(axis=1)).sum())


def surface_facts(S, spec, fields, when=None):
    """facts of one surface against the field (fields = {time: F}); when = the spec time of this surface"""
    P = S["P"]
    out = {"points": int(len(P)), "triangles": int(len(S["tris"])), "area": round(area(S), 2),
           "bbox_min": [round(float(v), 3) for v in P.min(axis=0)], "bbox_max": [round(float(v), 3) for v in P.max(axis=0)],
           "point_arrays": sorted(S["arrays"])}
    F = fields[when] if when in fields else next(iter(fields.values()))
    iso = spec.get("isosurface")
    if iso:
        v = sample(F, F["arrays"][iso["array"]], P)
        e = np.abs(v - float(iso["value"]))
        out["iso"] = {"array": iso["array"], "value": iso["value"], "median_abs_err": float(np.median(e)),
                      "p99_abs_err": float(np.percentile(e, 99)), "max_abs_err": float(e.max())}
    name = spec["color"]["array"]
    if name in S["arrays"] and S["arrays"][name].ndim == 1:
        mine = S["arrays"][name]
        per_t = {}
        for t, Ft in fields.items():
            ref = sample(Ft, scalar_grid(Ft, spec["color"]), P)
            per_t[t] = np.abs(mine - ref)
        e = per_t[when] if when in per_t else next(iter(per_t.values()))
        out["color_array"] = {"name": name, "min": round(float(mine.min()), 4), "max": round(float(mine.max()), 4),
                              "median_abs_err_vs_field": float(np.median(e)), "p99_abs_err_vs_field": float(np.percentile(e, 99))}
        if len(per_t) > 1:
            best = min(per_t, key=lambda t: float(np.median(per_t[t])))
            out["color_array"]["best_matching_time"] = best
            out["color_array"]["median_abs_err_by_time"] = {str(t): round(float(np.median(v)), 4) for t, v in per_t.items()}
    else:
        out["color_array"] = {"name": name, "present": False,
                              "note": f"point array '{name}' (1 component) not found in the surface"}
    return out


# ------------------------------------------------------------------------------------------------ camera / raster
def cam_frame(cam):
    pos = np.asarray(cam["position"], dtype=np.float64)
    f = np.asarray(cam["look_at"], dtype=np.float64) - pos
    f /= np.linalg.norm(f)
    r = np.cross(f, np.asarray(cam["up"], dtype=np.float64))
    r /= np.linalg.norm(r)
    return pos, r, np.cross(r, f), f


def project(P, cam, W, H):
    pos, r, u, f = cam_frame(cam)
    d = P - pos
    xc, yc, zc = d @ r, d @ u, d @ f
    fpx = (H / 2.0) / math.tan(math.radians(float(cam["vertical_fov_deg"])) / 2.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        return W / 2.0 + fpx * xc / zc, H / 2.0 - fpx * yc / zc, zc


def rasterize(P, tris, vals, cam, W, H):
    """z-buffer at pixel centres; returns depth (inf = empty) and the perspective-correct interpolated value"""
    u, v, z = project(P, cam, W, H)
    depth = np.full((H, W), np.inf)
    val = np.full((H, W), np.nan)
    T = tris[(z[tris] > 1e-6).all(axis=1)]
    uu, vv, zz, ww = u.tolist(), v.tolist(), z.tolist(), np.asarray(vals, dtype=np.float64).tolist()
    for a, b, c in T.tolist():
        xa, xb, xc_ = uu[a], uu[b], uu[c]
        ya, yb, yc_ = vv[a], vv[b], vv[c]
        x0 = max(int(math.floor(min(xa, xb, xc_) - 0.5)), 0)
        x1 = min(int(math.ceil(max(xa, xb, xc_) - 0.5)), W - 1)
        y0 = max(int(math.floor(min(ya, yb, yc_) - 0.5)), 0)
        y1 = min(int(math.ceil(max(ya, yb, yc_) - 0.5)), H - 1)
        if x0 > x1 or y0 > y1:
            continue
        den = (yb - yc_) * (xa - xc_) + (xc_ - xb) * (ya - yc_)
        if abs(den) < 1e-12:
            continue
        px = np.arange(x0, x1 + 1)[None, :] + 0.5
        py = np.arange(y0, y1 + 1)[:, None] + 0.5
        l0 = ((yb - yc_) * (px - xc_) + (xc_ - xb) * (py - yc_)) / den
        l1 = ((yc_ - ya) * (px - xc_) + (xa - xc_) * (py - yc_)) / den
        l2 = 1.0 - l0 - l1
        inside = (l0 >= -1e-9) & (l1 >= -1e-9) & (l2 >= -1e-9)
        if not inside.any():
            continue
        w0, w1, w2 = l0 / zz[a], l1 / zz[b], l2 / zz[c]
        s = w0 + w1 + w2
        dep = 1.0 / s
        sub_d = depth[y0:y1 + 1, x0:x1 + 1]
        sub_v = val[y0:y1 + 1, x0:x1 + 1]
        m = inside & (dep < sub_d)
        if m.any():
            sub_d[m] = dep[m]
            sub_v[m] = ((w0 * ww[a] + w1 * ww[b] + w2 * ww[c]) / s)[m]
    return depth, val


def expected_rgb(val, table, lo, hi):
    t = (val - lo) / (hi - lo)
    rgb = lut(table, np.nan_to_num(t, nan=0.0))
    return rgb  # sRGB 0..1


def read_png(path):
    path = Path(path)
    raw = path.read_bytes()[:32]
    bits = raw[24] if raw[:8] == b"\x89PNG\r\n\x1a\n" and len(raw) > 25 else None
    im = Image.open(path)
    mode = im.mode
    a = np.asarray(im.convert("RGBA")).astype(np.float64)
    return {"rgb": a[..., :3], "alpha": a[..., 3], "mode": mode, "size": [im.width, im.height], "bits": bits}


def compare_view(img, val, table, lo, hi, auto_range=None, erode=2):
    """compare a delivered RGBA image with the model image (val = interpolated colour quantity, nan = empty)"""
    cover = np.isfinite(val)
    mine = img["alpha"] >= 128
    inter = (cover & mine).sum()
    union = (cover | mine).sum()
    out = {"iou": round(float(inter / union), 4) if union else 0.0, "model_pixels": int(cover.sum()),
           "your_opaque_pixels": int(mine.sum())}
    edge = np.zeros_like(mine)
    edge[0, :] = edge[-1, :] = True
    edge[:, 0] = edge[:, -1] = True
    out["opaque_on_border"] = int((mine & edge).sum())
    exp = expected_rgb(val, table, lo, hi) * 255.0
    # interior: away from silhouettes and from colour jumps of the model
    core = ndimage.binary_erosion(cover, iterations=erode) & ndimage.binary_erosion(img["alpha"] >= 250, iterations=erode)
    jump = np.zeros_like(cover)
    for c in range(3):
        e = np.where(cover, exp[..., c], 0.0)
        jump |= (ndimage.maximum_filter(e, 3) - ndimage.minimum_filter(e, 3)) > 6.0
    core &= ~jump
    out["compared_pixels"] = int(core.sum())
    if core.sum() < 50:
        out["colors"] = None
        return out, exp, cover
    mineq = img["rgb"][core]

    def stats(model):
        d = np.abs(mineq - model[core]).max(axis=1)
        return {"median_dn": round(float(np.median(d)), 2), "p95_dn": round(float(np.percentile(d, 95)), 2),
                "frac_le_6dn": round(float((d <= 6).mean()), 4)}

    out["colors"] = stats(exp)
    hyp = {"srgb_values_used_as_linear": srgb_encode(exp / 255.0) * 255.0,
           "srgb_decoded_twice": srgb_decode(exp / 255.0) * 255.0}
    if auto_range and auto_range[1] > auto_range[0]:
        hyp["auto_range_" + f"{auto_range[0]:.4g}_{auto_range[1]:.4g}"] = expected_rgb(val, table, *auto_range) * 255.0
    out["wrong_models"] = {k: stats(v)["median_dn"] for k, v in hyp.items()}
    best = min([("spec", out["colors"]["median_dn"])] + list(out["wrong_models"].items()), key=lambda kv: kv[1])
    out["closest_model"] = best[0]
    return out, exp, cover


# ------------------------------------------------------------------------------------------------ colorbar
def colorbar_facts(path, table):
    img = read_png(path)
    rgb, al = img["rgb"], img["alpha"]
    H, W = al.shape
    T = np.linspace(0.0, 1.0, 1024)
    tree = cKDTree(lut(table, T) * 255.0)
    dist, idx = tree.query(rgb.reshape(-1, 3))
    good = (dist.reshape(H, W) <= 6.0) & (al >= 200)
    tt = T[idx].reshape(H, W)
    best = None
    for orient, n in (("row", H), ("column", W)):
        for k in range(n):
            g = good[k, :] if orient == "row" else good[:, k]
            if g.sum() < 20:
                continue
            t = (tt[k, :] if orient == "row" else tt[:, k])[g]
            pos = np.nonzero(g)[0].astype(np.float64)
            if np.ptp(t) < 1e-6:
                continue
            c = float(np.corrcoef(pos, t)[0, 1])
            cov = float(t.max() - t.min())
            score = cov * abs(c)
            if best is None or score > best["score"]:
                low_end = ("left" if c > 0 else "right") if orient == "row" else ("top" if c > 0 else "bottom")
                best = {"score": round(score, 4), "orientation": orient, "index": k, "coverage": round(cov, 4),
                        "monotonic_corr": round(c, 4), "low_end": low_end, "matching_pixels": int(g.sum())}
    return {"size": img["size"], "mode": img["mode"], "best_line": best}


# ------------------------------------------------------------------------------------------------ qc
def load_fields(inputs, spec):
    return {t: read_vti(p) for t, p in field_files(inputs, spec)}


def qc(outputs, inputs, sheet=None):
    outputs, inputs = Path(outputs), Path(inputs)
    spec = load_spec(inputs)
    table = color_table(inputs, spec)
    lo, hi = (float(x) for x in spec["color"]["range"])
    fields = load_fields(inputs, spec)
    res = {"color": {"array": spec["color"]["array"], "range": [lo, hi], "table": spec["color"]["table"]}}
    surfs = {}
    for s in spec["surfaces"]:
        p = outputs.parent / s["file"]
        key = s["file"]
        try:
            S = read_surface(p)
            surfs[key] = S
            res["surface " + key] = surface_facts(S, spec, fields, s.get("time"))
        except Exception as ex:  # noqa: BLE001
            res["surface " + key] = {"error": f"{type(ex).__name__}: {str(ex)[:200]}"}
    tiles = []
    for v in spec["views"]:
        key = v["image"]
        p = outputs.parent / key
        W, H = v["size"]
        if not p.is_file():
            res["view " + key] = {"error": "missing"}
            continue
        img = read_png(p)
        facts = {"size": img["size"], "expected_size": [W, H], "mode": img["mode"], "bits": img["bits"]}
        S = surfs.get(v["surface"])
        if S is None or img["size"] != [W, H] or spec["color"]["array"] not in S["arrays"]:
            facts["note"] = "no model image: surface unreadable / colour array missing / wrong image size"
            res["view " + key] = facts
            continue
        vals = S["arrays"][spec["color"]["array"]]
        _, val = rasterize(S["P"], S["tris"], vals, v["camera"], W, H)
        cmp_, exp, cover = compare_view(img, val, table, lo, hi, auto_range=(float(vals.min()), float(vals.max())))
        facts.update(cmp_)
        res["view " + key] = facts
        tiles.append((key, img, exp, cover))
    cb = spec.get("colorbar")
    if cb:
        p = outputs.parent / cb["image"]
        res["colorbar " + cb["image"]] = colorbar_facts(p, table) if p.is_file() else {"error": "missing"}
    if sheet and tiles:
        res["sheet"] = make_sheet(tiles, sheet)
    return res


def make_sheet(tiles, path, tw=520):
    rows = []
    for key, img, exp, cover in tiles:
        H, W = img["alpha"].shape
        bg = np.where(((np.indices((H, W)) // 16).sum(axis=0) % 2)[..., None] == 0, 200.0, 160.0)
        a = img["alpha"][..., None] / 255.0
        mine = img["rgb"] * a + bg * (1 - a)
        model = np.where(cover[..., None], exp, bg)
        d = np.where(cover[..., None] | (img["alpha"][..., None] > 0), np.abs(img["rgb"] - exp).max(axis=2)[..., None], 0.0)
        heat = np.concatenate([np.clip(d * 8, 0, 255), np.clip(d * 2, 0, 255) * 0, np.zeros_like(d)], axis=2)
        heat = np.where((cover | (img["alpha"] > 0))[..., None], heat, 40.0)
        sc = tw / W
        ims = [Image.fromarray(np.clip(x, 0, 255).astype(np.uint8)).resize((tw, max(1, int(H * sc)))) for x in (mine, model, heat)]
        row = Image.new("RGB", (3 * tw + 20, ims[0].height + 18), (255, 255, 255))
        for i, im in enumerate(ims):
            row.paste(im, (i * (tw + 10), 18))
        ImageDraw.Draw(row).text((4, 2), f"{key}: yours | model from your surface + spec camera/colours | |diff| x8 (red)",
                                 fill=(0, 0, 0))
        rows.append(row)
    sheet = Image.new("RGB", (max(r.width for r in rows), sum(r.height for r in rows)), (255, 255, 255))
    y = 0
    for r in rows:
        sheet.paste(r, (0, y))
        y += r.height
    sheet.save(path)
    return str(path)


def summary_lines(res):
    out = []
    for k, v in res.items():
        if k != "sheet":
            out.append(f"{k}: {json.dumps(v, default=str)}")
    return out


def main(argv):
    if argv and argv[0] == "--":
        argv = argv[1:]
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("qc")
    q.add_argument("--outputs", default="outputs")
    q.add_argument("--inputs", default="inputs")
    q.add_argument("--sheet", default=None)
    q.add_argument("--json", action="store_true")
    s = sub.add_parser("surface")
    s.add_argument("path")
    s.add_argument("--inputs", default="inputs")
    s.add_argument("--time", type=float, default=None)
    a = ap.parse_args(argv)
    if a.cmd == "qc":
        try:
            res = qc(a.outputs, a.inputs, a.sheet)
        except Exception as ex:  # noqa: BLE001
            res = {"error": f"{type(ex).__name__}: {str(ex)[:400]}"}
        print(json.dumps(res, default=str, indent=1) if a.json else "\n".join(summary_lines(res)))
    else:
        spec = load_spec(a.inputs)
        fields = load_fields(a.inputs, spec)
        print(json.dumps(surface_facts(read_surface(a.path), spec, fields, a.time), default=str, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
