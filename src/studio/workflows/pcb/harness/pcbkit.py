# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""dom/pcb studio core, shared by the resident kernel (studio_pcb.py) and the cold path, so both
give the same sheet and the same fact lines for the same files.
  load(ws, td)        import outputs/board.step, enclosure_base.step, enclosure_lid.step (build123d), split the board
                      (largest solid in xy) from its parts, write the STLs the renderer reads, return the solids
  facts(...)          <= 10 short lines: build, board, case parts, clearance, interference, base/lid overlap, outside
  render_job(...)     the job for render_views.py: two rows (source = the board as KiCad exported it; target = the case
                      with the board in it), the same cameras in both rows (iso, top, -y, +x, -x, one section)
  compose(...)        the rendered views -> one labelled sheet (PIL)
No task knowledge: nothing here reads the task's criteria."""
import json
import re
from pathlib import Path

import numpy as np

FILES = {"board": "outputs/board.step", "base": "outputs/enclosure_base.step", "lid": "outputs/enclosure_lid.step"}
COLORS = {"pcb": (0.05, 0.35, 0.12, 1), "parts": (0.55, 0.55, 0.6, 1), "base": (0.25, 0.4, 0.75, 1), "lid": (0.9, 0.6, 0.2, 1)}
VIEW_W, VIEW_H = 360, 270


def sig(ws, names):
    out = []
    for n in names:
        p = Path(ws) / n
        try:
            st = p.stat()
            out.append((n, st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((n, None, None))
    return tuple(out)


def _bb(s):
    b = s.bounding_box()
    return np.array([b.min.X, b.min.Y, b.min.Z]), np.array([b.max.X, b.max.Y, b.max.Z])


def load(ws, td):
    """-> dict(board, parts, base, lid (build123d shapes or None), notes, stl {name: path}, boxes)."""
    from build123d import Compound, export_stl, import_step
    ws, td = Path(ws), Path(td)
    td.mkdir(parents=True, exist_ok=True)
    r = {"board": None, "parts": [], "base": None, "lid": None, "notes": [], "stl": {}}
    p = ws / FILES["board"]
    if p.is_file():
        try:
            sol = list(import_step(str(p)).solids())
            bx = [_bb(s) for s in sol]
            bi = max(range(len(sol)), key=lambda i: (bx[i][1][0] - bx[i][0][0]) * (bx[i][1][1] - bx[i][0][1]))
            r["board"], r["parts"] = sol[bi], [s for i, s in enumerate(sol) if i != bi]
        except Exception as e:  # noqa
            r["notes"].append(f"board.step does not load: {str(e)[:120]}")
    else:
        r["notes"].append("no outputs/board.step")
    for k in ("base", "lid"):
        p = ws / FILES[k]
        if not p.is_file():
            r["notes"].append(f"no {FILES[k]}")
            continue
        try:
            sh = import_step(str(p))
            ss = list(sh.solids())
            r[k] = ss[0] if len(ss) == 1 else Compound(ss)
            r[k + "_n"] = len(ss)
        except Exception as e:  # noqa
            r["notes"].append(f"{FILES[k]} does not load: {str(e)[:120]}")
    for name, shp in (("pcb", r["board"]), ("parts", Compound(r["parts"]) if r["parts"] else None),
                      ("base", r["base"]), ("lid", r["lid"])):
        if shp is not None:
            f = td / f"{name}.stl"
            export_stl(shp, str(f), tolerance=0.02)
            r["stl"][name] = str(f)
    return r


def section_stls(L, td, plane):
    """Cut every group at `plane` ("x=..", "y=..", "z=..") keeping the far half (seen from the low side) -> STLs."""
    from build123d import Box, Compound, Pos, export_stl
    ax, v = plane
    td = Path(td)
    out = {}
    for name, shp in (("pcb", L["board"]), ("parts", Compound(L["parts"]) if L["parts"] else None),
                      ("base", L["base"]), ("lid", L["lid"])):
        if shp is None:
            continue
        lo, hi = _bb(shp)
        lo, hi = lo - 1, hi + 1
        i = "xyz".index(ax)
        lo[i] = max(lo[i], v)
        if lo[i] >= hi[i]:
            continue
        c = (lo + hi) / 2
        try:
            cut = shp & (Pos(*c) * Box(*(hi - lo)))
            if cut is None or not list(cut.solids()):
                continue
            f = td / f"sec_{name}.stl"
            export_stl(cut, str(f), tolerance=0.02)
            out[name] = str(f)
        except Exception:  # noqa
            continue
    return out


def parse_plane(s, L):
    """'y=-95' / 'x=150.2' / None (default: y through the middle of the board)."""
    if s:
        m = re.fullmatch(r"\s*([xyz])\s*=\s*(-?[\d.]+)\s*", str(s))
        if not m:
            raise ValueError("section must look like 'y=-95.0' (x, y or z, STEP coordinates in mm)")
        return m.group(1), float(m.group(2))
    if L["board"] is None:
        return None
    lo, hi = _bb(L["board"])
    return "y", round(float(lo[1] + hi[1]) / 2, 2)


def frame(L):
    shapes = [s for s in [L["board"], L["base"], L["lid"], *L["parts"]] if s is not None]
    if not shapes:
        return None
    bbs = [_bb(s) for s in shapes]
    lo = np.min([b[0] for b in bbs], axis=0)
    hi = np.max([b[1] for b in bbs], axis=0)
    return lo, hi


VIEWS = [("iso", "iso", (-1, 1, -0.8)), ("top", "top", (0, 0, -1)), ("front", "-y side", (0, 1, 0)),
         ("right", "+x side", (-1, 0, 0)), ("left", "-x side", (1, 0, 0))]


def render_job(L, sec, plane, td):
    fr = frame(L)
    if fr is None:
        return None
    lo, hi = fr
    ctr = ((lo + hi) / 2).tolist()
    size = float(max(hi - lo))
    views = [{"name": n, "label": lab, "dir": list(d), "scale": size * (1.3 if n == "iso" else 1.15)} for n, lab, d in VIEWS]
    if plane:
        ax, v = plane
        d = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}[ax]   # the high half is kept; look at the cut face from the low side
        views.append({"name": "section", "label": f"section {ax}={v:g}", "dir": list(d), "scale": size * 1.15, "section": True})
    rows = [{"name": "source", "objects": ["pcb", "parts"]}, {"name": "target", "objects": ["pcb", "parts", "base", "lid"]}]
    return {"centre": ctr, "size": size, "views": views, "rows": rows, "stl": L["stl"], "sec_stl": sec, "colors": COLORS,
            "w": VIEW_W, "h": VIEW_H, "out_dir": str(Path(td) / "views")}


def compose(job, out_png):
    from PIL import Image, ImageDraw
    pad, head, left = 8, 18, 0
    W, H = job["w"], job["h"]
    nv = len(job["views"])
    sheet = Image.new("RGB", (nv * (W + pad) + pad, 2 * (H + head) + 3 * pad), "white")
    dr = ImageDraw.Draw(sheet)
    titles = {"source": "SOURCE: board.step as KiCad exported it", "target": "TARGET: enclosure_base + enclosure_lid with the board"}
    for r, row in enumerate(job["rows"]):
        y = pad + r * (H + head + pad)
        for k, v in enumerate(job["views"]):
            x = pad + k * (W + pad) + left
            f = Path(job["out_dir"]) / f"{row['name']}_{v['name']}.png"
            if f.exists():
                sheet.paste(Image.open(f).convert("RGB").resize((W, H)), (x, y + head))
            dr.text((x + 2, y + 3), (titles[row["name"]] + "  |  " if k == 0 else "") + v["label"], fill="black")
    sheet.save(out_png)
    return sheet


def _vol(a, b):
    try:
        x = a & b
        return float(sum(s.volume for s in x.solids())) if x is not None else 0.0
    except Exception:  # noqa
        return float("nan")


def _overlap(b1, b2, m=0.0):
    return bool(np.all(b1[0] - m <= b2[1]) and np.all(b2[0] - m <= b1[1]))


def facts(L, build=None):
    """<= 10 lines. Approximate clearance: populated-board mesh vertices vs dense case surface samples (+-0.1 mm)."""
    import trimesh
    from scipy.spatial import cKDTree
    out = []
    if build is not None:
        out.append(f"build: {build['cmd']} rc {build['rc']} in {build['secs']:.1f} s" +
                   ("" if build["rc"] == 0 else "  FAILED: " + " | ".join(build["tail"])[-400:]))
    out += L["notes"][:3]
    if L["board"] is not None:
        lo, hi = _bb(L["board"])
        out.append(f"board.step: board x {lo[0]:.2f}..{hi[0]:.2f} y {lo[1]:.2f}..{hi[1]:.2f} z {lo[2]:.2f}..{hi[2]:.2f}; "
                   f"{len(L['parts'])} part solids")
    for k in ("base", "lid"):
        if L[k] is not None:
            lo, hi = _bb(L[k])
            out.append(f"{k}: {L.get(k + '_n', 1)} solid(s), x {lo[0]:.2f}..{hi[0]:.2f} y {lo[1]:.2f}..{hi[1]:.2f} "
                       f"z {lo[2]:.2f}..{hi[2]:.2f}, {L[k].volume:.0f} mm3")
    case = [L[k] for k in ("base", "lid") if L[k] is not None]
    pop = [s for s in [L["board"], *L["parts"]] if s is not None]
    if case and pop:
        cm = [trimesh.load(L["stl"][k]) for k in ("base", "lid") if k in L["stl"]]
        cmesh = trimesh.util.concatenate(cm)
        pts, _ = trimesh.sample.sample_surface_even(cmesh, 250000, seed=0)
        tree = cKDTree(pts)
        pv = np.vstack([trimesh.load(L["stl"][k]).vertices for k in ("pcb", "parts") if k in L["stl"]])
        clo, chi = cmesh.bounds
        inside = np.all((pv > clo) & (pv < chi), axis=1)
        if inside.any():
            d, _ = tree.query(pv[inside])
            j = int(np.argmin(d))
            p = pv[inside][j]
            out.append(f"clearance populated board -> case: min ~{d[j]:.2f} mm at ({p[0]:.1f}, {p[1]:.1f}, {p[2]:.1f}); "
                       f"{int((d < 0.5).sum())} board/part vertices closer than 0.5 mm")
        hits = []
        for k, c in (("base", L["base"]), ("lid", L["lid"])):
            if c is None:
                continue
            cb = _bb(c)
            v = 0.0
            for s in pop:
                if _overlap(_bb(s), cb):
                    v += _vol(s, c)
            hits.append(f"{k} {v:.2f}")
        out.append("interference board+parts with case (mm3): " + ", ".join(hits))
        out_parts = sum(1 for q in pop if not np.all((_bb(q)[0] >= clo) & (_bb(q)[1] <= chi)))
        lo, hi = frame({"board": L["board"], "parts": L["parts"], "base": None, "lid": None})
        ext = [f"{a}{s} {e:.2f} mm" for a, i in (("x", 0), ("y", 1), ("z", 2))
               for s, e in (("-", clo[i] - lo[i]), ("+", hi[i] - chi[i])) if e > 0.01]
        out.append(f"populated board outside the case box: {', '.join(ext) if ext else 'none'} ({out_parts} solids reach out)")
    if L["base"] is not None and L["lid"] is not None:
        out.append(f"base / lid overlap: {_vol(L['base'], L['lid']):.2f} mm3")
    return out[:10]


def dump_job(job, path):
    Path(path).write_text(json.dumps(job))
