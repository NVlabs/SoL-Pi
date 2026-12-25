#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""fixqc: read-back QC for a KiCad board test cradle (pack python3 with OCP; read-only on every input).

  fixqc board BOARD.step [--json OUT]
        assembly tree of a `kicad-cli pcb export step` file: STEP header, board body (the largest solid in plan),
        every placed part (footprint reference and bbox in the STEP frame)
  fixqc pads BOARD.kicad_pcb BOARD.d356 [--refs EXT1,EXT2]
        IPC-D-356 records (`kicad-cli pcb export ipcd356`) converted to the STEP frame of the same board
  fixqc qc [--ws .] [--sheet outputs/_qc/qc.png] [--json OUT]
        measures outputs/cradle.step against outputs/board.step, the pads of inputs/<board> (a fresh
        `kicad-cli pcb export ipcd356` into a temp dir) and inputs/cradle.json; prints one line per check and
        writes a three-panel sheet (plan at the seat, plan at the rim, side section through the first pogo column)

Frames (KiCad 9.0.9, measured): the STEP keeps the PAGE origin and flips y (STEP x = page x, STEP y = -page y,
mm); the board body spans z = 0 .. 1.51 (default 1.6 mm stack-up, dielectric), top parts start at z = 1.59,
bottom parts end at z = -0.08. IPC-D-356 coordinates are 0.0001 in from the board's aux (drill) origin with y up:
STEP x = aux_x + X, STEP y = Y - aux_y. The 6-character reference field of IPC-D-356 truncates long references
(LAN_CON1 -> LAN_CO); pad names repeat inside a footprint (shield tabs, thermal pads): match by position, not by name.
"""
import argparse
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from OCP.Bnd import Bnd_Box
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Section
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.GeomAbs import GeomAbs_Line
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.STEPControl import STEPControl_Reader
from OCP.TCollection import TCollection_AsciiString, TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_Label
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_EDGE, TopAbs_IN, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.XCAFDoc import XCAFDoc_DocumentTool

try:
    from OCP.collections import Sequence_TDF_Label as TDF_LabelSequence
except ImportError:
    from OCP.TDF import TDF_LabelSequence

IN2MM = 0.00254
_SOLID = getattr(TopoDS, "Solid", None) or getattr(TopoDS, "Solid_s")
_EDGE = getattr(TopoDS, "Edge", None) or getattr(TopoDS, "Edge_s")


# ------------------------------------------------------------------------------------------------ geometry helpers
def bbox(shape):
    b = Bnd_Box()
    b.SetGap(0.0)
    BRepBndLib.Add_s(shape, b, False)
    if b.IsVoid():
        return None
    lo, hi = b.CornerMin(), b.CornerMax()
    return [lo.X(), lo.Y(), lo.Z(), hi.X(), hi.Y(), hi.Z()]


def box(b):
    return BRepPrimAPI_MakeBox(gp_Pnt(b[0], b[1], b[2]), gp_Pnt(b[3], b[4], b[5])).Shape()


def grow(b, d, dz=None):
    dz = d if dz is None else dz
    return [b[0] - d, b[1] - d, b[2] - dz, b[3] + d, b[4] + d, b[5] + dz]


def overlap(a, b):
    return all(a[i] < b[i + 3] and b[i] < a[i + 3] for i in range(3))


def volume(shape):
    p = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, p)
    return p.Mass()


def common_volume(a, b):
    op = BRepAlgoAPI_Common(a, b)
    if not op.IsDone():
        return None
    return volume(op.Shape())


def distance(a, b):
    d = BRepExtrema_DistShapeShape(a, b)
    return d.Value() if d.IsDone() else None


def solids(shape):
    out = []
    ex = TopExp_Explorer(shape, TopAbs_SOLID)
    while ex.More():
        out.append(_SOLID(ex.Current()))
        ex.Next()
    return out


class Inside:
    """point-in-solid tests on one solid (the classifier is built once)"""

    def __init__(self, solid):
        self.c = BRepClass3d_SolidClassifier(solid)

    def __call__(self, x, y, z):
        self.c.Perform(gp_Pnt(x, y, z), 1e-6)
        return self.c.State() == TopAbs_IN


def step_header(path):
    head = Path(path).read_bytes()[:2000].decode("latin-1")
    out = {}
    for k in ("FILE_DESCRIPTION", "FILE_NAME", "FILE_SCHEMA"):
        m = re.search(rf"{k}\s*\((.*?)\);", head, re.S)
        out[k] = m.group(1).replace("\n", " ")[:300] if m else None
    return out


def read_plain(path):
    """a STEP file as one shape (the cradle)"""
    r = STEPControl_Reader()
    if r.ReadFile(str(path)) != IFSelect_RetDone:
        raise ValueError(f"cannot read STEP {path}")
    r.TransferRoots()
    return r.OneShape()


def _lname(lab):
    a = TDataStd_Name()
    if lab.FindAttribute(TDataStd_Name.GetID_s(), a):
        return TCollection_AsciiString(a.Get()).ToCString()
    return ""


def _part_name(path):
    """Keep KiCad's instance name when the STEP model has anonymous subshapes."""
    # Some exports wrap each model in a named instance. XCAF names anonymous
    # children e.g. "=>[0:1:1:29]". Never inherit the board assembly's name.
    for name in reversed(path[1:]):
        if name and not re.fullmatch(r"=>\[[\d:]+\]", name):
            return name
    return path[-1]


def read_assembly(path):
    """XCAF walk of a kicad-cli STEP: leaves with accumulated instance locations. Returns
    {header, leaves: [{name, path, bbox, shape}], body: index of the board body (largest plan area)}"""
    doc = TDocStd_Document(TCollection_ExtendedString("fixqc"))
    rd = STEPCAFControl_Reader()
    rd.SetNameMode(True)
    if rd.ReadFile(str(path)) != IFSelect_RetDone:
        raise ValueError(f"cannot read STEP {path}")
    if not rd.Transfer(doc):
        raise ValueError(f"STEP transfer failed {path}")
    st = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    roots = TDF_LabelSequence()
    st.GetFreeShapes(roots)
    leaves = []

    def walk(lab, loc, pth):
        nm = _lname(lab)
        proto = lab
        if st.IsReference_s(lab):
            r = TDF_Label()
            st.GetReferredShape_s(lab, r)
            proto = r
            loc = loc.Multiplied(st.GetLocation_s(lab))
        kids = TDF_LabelSequence()
        st.GetComponents_s(proto, kids, False)
        if kids.Length() == 0:
            shp = st.GetShape_s(proto).Moved(loc)
            bb = bbox(shp)
            if bb is not None:
                path = pth + [nm]
                leaves.append({"name": _part_name(path), "path": path, "bbox": bb, "shape": shp})
            return
        for i in range(1, kids.Length() + 1):
            walk(kids.Value(i), loc, pth + [nm])

    for i in range(1, roots.Length() + 1):
        walk(roots.Value(i), TopLoc_Location(), [])
    if not leaves:
        raise ValueError(f"no shapes in {path}")
    bi = max(range(len(leaves)), key=lambda i: (leaves[i]["bbox"][3] - leaves[i]["bbox"][0]) *
             (leaves[i]["bbox"][4] - leaves[i]["bbox"][1]))
    return {"header": step_header(path), "leaves": leaves, "body": bi}


def leaves_of(asm, ref):
    """leaves of one footprint reference (KiCad names the instance after the reference; extra models get _N)"""
    pat = re.compile(rf"^{re.escape(ref)}(_\d+)?$")
    return [lf for i, lf in enumerate(asm["leaves"]) if i != asm["body"] and pat.match(lf["name"] or "")]


def union_bbox(bbs):
    return [min(b[0] for b in bbs), min(b[1] for b in bbs), min(b[2] for b in bbs),
            max(b[3] for b in bbs), max(b[4] for b in bbs), max(b[5] for b in bbs)]


# ------------------------------------------------------------------------------------------------ board file + d356
def aux_origin(board):
    """(aux_axis_origin X Y) of the .kicad_pcb setup block (page mm); absent = (0, 0)"""
    m = re.search(r"\(aux_axis_origin\s+([-\d.]+)\s+([-\d.]+)\)", Path(board).read_text(errors="replace"))
    return (float(m.group(1)), float(m.group(2))) if m else (0.0, 0.0)


def read_d356(path, aux):
    """IPC-D-356 records 317 (through), 327 (SMD), 367 (non-plated) in the STEP frame"""
    ax, ay = aux
    recs = []
    for ln in Path(path).read_text(errors="replace").splitlines():
        if ln[:3] not in ("317", "327", "367"):
            continue
        m = re.search(r"X([+-]?\d+)Y([+-]?\d+)", ln)
        if not m:
            continue
        dm = re.search(r"D(\d{4})", ln[26:])
        recs.append({"code": ln[:3], "net": ln[3:17].strip(), "ref6": ln[20:26].strip(), "pin": ln[27:31].strip(),
                     "x": round(ax + int(m.group(1)) * IN2MM, 4), "y": round(int(m.group(2)) * IN2MM - ay, 4),
                     "drill": round(int(dm.group(1)) * IN2MM, 4) if dm else None})
    return recs


def pads_of(recs, ref):
    return [r for r in recs if r["code"] in ("317", "327") and r["ref6"] == ref[:6]]


def holes_of(recs, pattern):
    rx = re.compile("^" + pattern.replace("*", ".*") + "$")
    return [r for r in recs if r["code"] == "367" and rx.match(r["ref6"]) and r["drill"]]


def export_d356(board, outdir):
    """fresh IPC-D-356 of the board with the kicad-cli on PATH (the board is read only)"""
    out = Path(outdir) / "board.d356"
    exe = shutil.which("kicad-cli")
    if not exe:
        raise RuntimeError("kicad-cli not on PATH")
    p = subprocess.run([exe, "pcb", "export", "ipcd356", "-o", str(out), str(board)], stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, timeout=600)
    if p.returncode != 0 or not out.is_file():
        raise RuntimeError(f"kicad-cli ipcd356 rc={p.returncode}: {p.stdout.decode(errors='replace')[-400:]}")
    return out


# ------------------------------------------------------------------------------------------------ measurements
def ray_radius(inside, x, y, z, ang, rmax=2.5, step=0.1):
    """distance from (x, y) along direction ang to the first material point (None = free up to rmax)"""
    c, s = math.cos(ang), math.sin(ang)
    prev = 0.0
    r = step
    while r <= rmax + 1e-9:
        if inside(x + r * c, y + r * s, z):
            lo, hi = prev, r
            for _ in range(7):
                mid = (lo + hi) / 2
                if inside(x + mid * c, y + mid * s, z):
                    hi = mid
                else:
                    lo = mid
            return (lo + hi) / 2
        prev = r
        r += step
    return None


def circle_fit(pts):
    """algebraic (Kasa) circle fit -> cx, cy, r"""
    n = len(pts)
    sx = sum(p[0] for p in pts) / n
    sy = sum(p[1] for p in pts) / n
    u = [(p[0] - sx, p[1] - sy) for p in pts]
    suu = sum(a * a for a, _ in u)
    svv = sum(b * b for _, b in u)
    suv = sum(a * b for a, b in u)
    suuu = sum(a ** 3 for a, _ in u)
    svvv = sum(b ** 3 for _, b in u)
    suvv = sum(a * b * b for a, b in u)
    svuu = sum(b * a * a for a, b in u)
    det = suu * svv - suv * suv
    if abs(det) < 1e-12:
        return None
    rhs1 = 0.5 * (suuu + suvv)
    rhs2 = 0.5 * (svvv + svuu)
    uc = (rhs1 * svv - rhs2 * suv) / det
    vc = (suu * rhs2 - suv * rhs1) / det
    r = math.sqrt(uc * uc + vc * vc + (suu + svv) / n)
    return sx + uc, sy + vc, r


def pogo_channel(inside, x, y, zbot, guide, free_r, wall_r):
    """one pogo position: free core over the full depth (cradle bottom to the seat), guided bore over the first
    `guide` mm above the cradle bottom (8-ray boundary, circle fit), material at wall_r"""
    zs_full = [zbot + 0.2 + i * (-0.1 - zbot - 0.2) / 7 for i in range(8)]
    blocked = []
    for z in zs_full:
        for k in range(9):
            px, py = (x, y) if k == 8 else (x + free_r * math.cos(k * math.pi / 4), y + free_r * math.sin(k * math.pi / 4))
            if inside(px, py, z):
                blocked.append(round(z, 2))
                break
    fits = []
    walls = 0
    nwall = 0
    for z in (zbot + 0.3 + 0.25 * (guide - 0.6), zbot + 0.3 + 0.75 * (guide - 0.6)):
        rs = [ray_radius(inside, x, y, z, k * math.pi / 4) for k in range(8)]
        pts = [(x + r * math.cos(k * math.pi / 4), y + r * math.sin(k * math.pi / 4)) for k, r in enumerate(rs) if r]
        f = circle_fit(pts) if len(pts) >= 6 else None
        fits.append({"z": round(z, 2), "rays": [None if r is None else round(r, 3) for r in rs],
                     "centre_offset": None if f is None else round(math.hypot(f[0] - x, f[1] - y), 3),
                     "d": None if f is None else round(2 * f[2], 3)})
        for k in range(8):
            nwall += 1
            walls += inside(x + wall_r * math.cos(k * math.pi / 4 + math.pi / 8),
                            y + wall_r * math.sin(k * math.pi / 4 + math.pi / 8), z)
    offs = [f["centre_offset"] for f in fits]
    ds = [f["d"] for f in fits]
    return {"through": not blocked, "blocked_at_z": sorted(set(blocked))[:6],
            "guided": all(o is not None for o in offs),
            "centre_offset": max(offs) if all(o is not None for o in offs) else None,
            "d": round(sum(ds) / len(ds), 3) if all(d is not None for d in ds) else None,
            "wall_fraction": round(walls / nwall, 3), "fits": fits}


def envelope_box(bb, mate, length, margin):
    """connector keep-out: the part's bbox, extended `length` mm along the mating direction, grown by `margin`"""
    b = list(bb)
    ax = {"x": 0, "y": 1, "z": 2}[mate[1]]
    if mate[0] == "+":
        b[ax + 3] += length
    else:
        b[ax] -= length
    return grow(b, margin)


def measure(cradle_shape, asm, recs, spec, sample=True):
    """all QC numbers of one cradle; thresholds are applied by the caller (e.g. the QC print)"""
    out = {}
    sl = solids(cradle_shape)
    out["n_solids"] = len(sl)
    out["valid"] = bool(BRepCheck_Analyzer(cradle_shape).IsValid())
    if not sl:
        return out
    cr = max(sl, key=volume)
    out["volume"] = round(volume(cr), 1)
    cb = bbox(cr)
    out["cradle_bbox"] = [round(v, 3) for v in cb]
    inside = Inside(cr)
    body = asm["leaves"][asm["body"]]
    bb = body["bbox"]
    zt = bb[5]
    out["board_bbox"] = [round(v, 3) for v in bb]
    # board body
    out["body_overlap_mm3"] = round(common_volume(cr, body["shape"]) or 0.0, 4)
    # every placed part: overlap and clearance
    parts = []
    for i, lf in enumerate(asm["leaves"]):
        if i == asm["body"]:
            continue
        g = grow(lf["bbox"], 0.6)
        if not overlap(g, cb) or (common_volume(cr, box(g)) or 0.0) < 1e-6:
            continue  # no cradle material within 0.6 mm of the part's box: clearance > 0.6
        v = common_volume(cr, lf["shape"]) or 0.0
        d = distance(cr, lf["shape"])
        parts.append({"ref": lf["name"], "overlap_mm3": round(v, 4), "clearance": None if d is None else round(d, 3),
                      "zmin": round(lf["bbox"][2], 3)})
    out["parts"] = sorted(parts, key=lambda p: (p["clearance"] if p["clearance"] is not None else 1e9))
    # connectors
    cons = []
    for c in spec.get("connectors", []):
        lv = leaves_of(asm, c["ref"])
        if not lv:
            cons.append({"ref": c["ref"], "found": False})
            continue
        env = envelope_box(union_bbox([lf["bbox"] for lf in lv]), c["mate"], c["insertion"], spec["connector_margin"])
        v = common_volume(cr, box(env)) if overlap(env, cb) else 0.0
        cons.append({"ref": c["ref"], "found": True, "mate": c["mate"], "envelope": [round(e, 3) for e in env],
                     "overlap_mm3": round(v or 0.0, 4)})
    out["connectors"] = cons
    # pogo channels
    pg = spec["pogo"]
    pogo = []
    for ref in pg["targets"]:
        pads = pads_of(recs, ref)
        if not pads:
            pogo.append({"ref": ref, "pad": None, "found": False})
        for p in pads:
            r = pogo_channel(inside, p["x"], p["y"], cb[2], pg["guide_len"], pg["free_r"], pg["wall_r"])
            r.update({"ref": ref, "pad": p["pin"], "x": p["x"], "y": p["y"], "found": True})
            pogo.append(r)
    out["pogo"] = pogo
    # locating pins in the mounting holes
    pins = []
    loc = spec["locate"]
    zp = zt / 2
    for h in holes_of(recs, loc["holes"]):
        rr = h["drill"] / 2 - loc["pin_probe_inset"]
        ring = sum(inside(h["x"] + rr * math.cos(k * math.pi / 4), h["y"] + rr * math.sin(k * math.pi / 4), zp)
                   for k in range(8))
        free = sum(inside(h["x"] + (h["drill"] / 2 + 0.05) * math.cos(k * math.pi / 4),
                          h["y"] + (h["drill"] / 2 + 0.05) * math.sin(k * math.pi / 4), zp) for k in range(8))
        pins.append({"ref": h["ref6"], "x": h["x"], "y": h["y"], "drill": h["drill"],
                     "centre": inside(h["x"], h["y"], zp), "ring_in": ring, "ring_r": round(rr, 3),
                     "beyond_hole_in": free})
    out["pins"] = pins
    # seat: support just under the board, per quadrant
    if sample:
        xm, ym = (bb[0] + bb[3]) / 2, (bb[1] + bb[4]) / 2
        q = {"x-y-": [0, 0], "x+y-": [0, 0], "x-y+": [0, 0], "x+y+": [0, 0]}
        x = bb[0] + 1.0
        while x < bb[3] - 1.0:
            y = bb[1] + 1.0
            while y < bb[4] - 1.0:
                k = ("x-" if x < xm else "x+") + ("y-" if y < ym else "y+")
                q[k][1] += 1
                q[k][0] += inside(x, y, -0.05)
                y += 1.0
            x += 1.0
        out["seat"] = {k: {"support": v[0], "points": v[1]} for k, v in q.items()}
        # pocket walls: material outside each board edge at the rim height
        zw = min(loc["wall_probe_z"], zt * 0.5)
        off = loc["wall_probe_offset"]
        walls = {}
        for side, pts in (("x-", [(bb[0] - off, y) for y in frange(bb[1], bb[4])]),
                          ("x+", [(bb[3] + off, y) for y in frange(bb[1], bb[4])]),
                          ("y-", [(x, bb[1] - off) for x in frange(bb[0], bb[3])]),
                          ("y+", [(x, bb[4] + off) for x in frange(bb[0], bb[3])])):
            walls[side] = round(0.5 * sum(inside(px, py, zw) for px, py in pts), 1)
        out["walls_mm"] = walls
    return out


def frange(a, b, step=0.5):
    out = []
    v = a + step / 2
    while v < b:
        out.append(v)
        v += step
    return out


def board_frame_check(asm, board):
    """board body vs the Edge.Cuts lines of the .kicad_pcb (page frame -> STEP x = x, y = -y)"""
    txt = Path(board).read_text(errors="replace")
    xs, ys = [], []
    for m in re.finditer(r"\(gr_(?:line|arc|rect)\s+\(start\s+([-\d.]+)\s+([-\d.]+)\)(?:\s+\(mid\s+([-\d.]+)\s+([-\d.]+)\))?"
                         r"\s+\(end\s+([-\d.]+)\s+([-\d.]+)\)(.*?)\(layer\s+\"?Edge\.Cuts", txt, re.S):
        if "(gr_" in m.group(7):
            continue
        for i in (1, 3, 5):
            if m.group(i) is not None:
                xs.append(float(m.group(i)))
                ys.append(float(m.group(i + 1)))
    if not xs:
        return None
    ob = [min(xs), -max(ys), max(xs), -min(ys)]
    bb = asm["leaves"][asm["body"]]["bbox"]
    return {"edges_step": [round(v, 4) for v in ob], "body": [round(bb[i], 4) for i in (0, 1, 3, 4)],
            "max_err": round(max(abs(bb[0] - ob[0]), abs(bb[1] - ob[1]), abs(bb[3] - ob[2]), abs(bb[4] - ob[3])), 4)}


# ------------------------------------------------------------------------------------------------ sheet
def section_polylines(shape, origin, normal):
    try:
        op = BRepAlgoAPI_Section(shape, gp_Pln(gp_Pnt(*origin), gp_Dir(*normal)), True)
        sec = op.Shape()
    except Exception:  # noqa: BLE001
        return []
    lines = []
    ex = TopExp_Explorer(sec, TopAbs_EDGE)
    while ex.More():
        c = BRepAdaptor_Curve(_EDGE(ex.Current()))
        a, b = c.FirstParameter(), c.LastParameter()
        n = 1 if c.GetType() == GeomAbs_Line else 24
        lines.append([(c.Value(a + (b - a) * i / n).X(), c.Value(a + (b - a) * i / n).Y(),
                       c.Value(a + (b - a) * i / n).Z()) for i in range(n + 1)])
        ex.Next()
    return lines


def sheet(path, cradle_shape, asm, recs, spec, m):
    from PIL import Image, ImageDraw
    cb = m["cradle_bbox"]
    bb = m["board_bbox"]
    s = 8.0
    pad = 30
    wx, wy = cb[3] - cb[0], cb[4] - cb[1]
    hz = cb[5] - cb[2] + 25
    W = int(2 * wx * s + wy * s + 4 * pad)
    H = int(max(wy, hz) * s + 2 * pad + 40)
    im = Image.new("RGB", (W, H), "white")
    dr = ImageDraw.Draw(im)
    pogo_bad = {(p["ref"], p["pad"]) for p in m["pogo"] if not p.get("through") or not p.get("guided")}

    def rect(a, b, col):
        dr.rectangle([min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])], outline=col)

    def plan(ox, z, title):
        def P(x, y):
            return ox + (x - cb[0]) * s, pad + 30 + (cb[4] - y) * s
        dr.text((ox, 8), title, fill="black")
        rect(P(bb[0], bb[4]), P(bb[3], bb[1]), (0, 150, 0))
        for i, lf in enumerate(asm["leaves"]):
            b = lf["bbox"]
            if i == asm["body"] or not (b[2] < z + 0.6 and b[5] > z - 0.6) and not (z < 0 and b[2] < 0):
                continue
            rect(P(b[0], b[4]), P(b[3], b[1]), (80, 80, 255))
        for c in m["connectors"]:
            if c.get("found"):
                e = c["envelope"]
                rect(P(max(e[0], cb[0] - 3), min(e[4], cb[4] + 3)), P(min(e[3], cb[3] + 3), max(e[1], cb[1] - 3)),
                     (255, 0, 0) if c["overlap_mm3"] > 0.01 else (255, 160, 160))
        for ln in section_polylines(cradle_shape, (0, 0, z), (0, 0, 1)):
            dr.line([P(p[0], p[1]) for p in ln], fill="black", width=2)
        for p in m["pogo"]:
            if p.get("found"):
                x, y = P(p["x"], p["y"])
                col = (220, 0, 0) if (p["ref"], p["pad"]) in pogo_bad else (0, 140, 0)
                dr.line([x - 4, y, x + 4, y], fill=col)
                dr.line([x, y - 4, x, y + 4], fill=col)
        for h in m["pins"]:
            x, y = P(h["x"], h["y"])
            r = h["drill"] / 2 * s
            dr.ellipse([x - r, y - r, x + r, y + r], outline=(0, 140, 0) if h["centre"] else (220, 0, 0))

    plan(pad, -0.05, "plan z=-0.05 (seat); black = cradle section, green = board, blue = parts, red = connector keep-outs")
    plan(2 * pad + wx * s, min(0.4, bb[5] / 2), "plan z=0.4 (pocket walls, pins)")
    ox = 3 * pad + 2 * wx * s
    tg = [p for p in m["pogo"] if p.get("found")]
    xc = tg[0]["x"] if tg else (bb[0] + bb[3]) / 2
    z0 = cb[5] + 12

    def S(y, z):
        return ox + (cb[4] - y) * s, pad + 30 + (z0 - z) * s
    dr.text((ox, 8), f"side section x={xc:.2f} (pogo column; y left = board +y)", fill="black")
    rect(S(bb[4], bb[5]), S(bb[1], bb[2]), (0, 150, 0))
    for ln in section_polylines(cradle_shape, (xc, 0, 0), (1, 0, 0)):
        dr.line([S(p[1], p[2]) for p in ln], fill="black", width=2)
    for p in tg:
        if abs(p["x"] - xc) < 0.01:
            a, b = S(p["y"], cb[2]), S(p["y"], 0)
            dr.line([a, b], fill=(220, 0, 0) if (p["ref"], p["pad"]) in pogo_bad else (0, 140, 0))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    im.save(path)
    return path


# ------------------------------------------------------------------------------------------------ CLI
def qc(ws, sheet_path=None):
    ws = Path(ws)
    spec = json.loads((ws / "inputs/cradle.json").read_text())
    board = ws / "inputs" / spec["board"]
    res = {"problems": []}
    for f in ("outputs/cradle.step", "outputs/board.step"):
        if not (ws / f).is_file():
            res["problems"].append(f"missing {f}")
    if res["problems"]:
        return res
    asm = read_assembly(ws / "outputs/board.step")
    res["board_step_header"] = asm["header"]
    res["board_frame"] = board_frame_check(asm, board)
    with tempfile.TemporaryDirectory() as td:
        recs = read_d356(export_d356(board, td), aux_origin(board))
    cr = read_plain(ws / "outputs/cradle.step")
    m = measure(cr, asm, recs, spec)
    res["measure"] = m
    if sheet_path:
        res["sheet"] = str(sheet(sheet_path, cr, asm, recs, spec, m))
    return res


def summary_lines(res, spec=None):
    m = res.get("measure", {})
    out = list(res.get("problems", []))
    if not m:
        return out
    fr = res.get("board_frame") or {}
    out.append(f"board.step body vs Edge.Cuts (STEP frame): max error {fr.get('max_err')} mm")
    out.append(f"cradle: {m['n_solids']} solid(s), valid {m['valid']}, volume {m.get('volume')} mm3, bbox {m.get('cradle_bbox')}")
    out.append(f"board body overlap {m.get('body_overlap_mm3')} mm3")
    worst = m.get("parts", [])[:5]
    out.append("closest parts (ref clearance overlap): " + ", ".join(f"{p['ref']} {p['clearance']} {p['overlap_mm3']}" for p in worst))
    for c in m.get("connectors", []):
        out.append(f"connector {c['ref']}: " + (f"keep-out {c['mate']} overlap {c['overlap_mm3']} mm3" if c.get("found") else "NOT in board.step"))
    for p in m.get("pogo", []):
        out.append(f"pogo {p['ref']}-{p['pad']}: " + (f"through {p['through']} guided {p['guided']} d {p['d']} offset {p['centre_offset']} "
                                                    f"wall {p['wall_fraction']}" if p.get("found") else "no such pads in IPC-D-356"))
    for h in m.get("pins", []):
        out.append(f"hole {h['ref']} d{h['drill']} at ({h['x']}, {h['y']}): pin centre {h['centre']} ring {h['ring_in']}/8 at r {h['ring_r']}")
    if "seat" in m:
        out.append("seat support per quadrant: " + ", ".join(f"{k} {v['support']}/{v['points']}" for k, v in m["seat"].items()))
        out.append(f"pocket wall length per side (mm): {m['walls_mm']}")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("board")
    b.add_argument("step")
    b.add_argument("--json")
    p = sub.add_parser("pads")
    p.add_argument("board")
    p.add_argument("d356")
    p.add_argument("--refs", default="")
    q = sub.add_parser("qc")
    q.add_argument("--ws", default=".")
    q.add_argument("--sheet", default=None)
    q.add_argument("--json", default=None)
    a = ap.parse_args()
    if a.cmd == "board":
        asm = read_assembly(a.step)
        body = asm["leaves"][asm["body"]]
        print("header", json.dumps(asm["header"]))
        print(f"body {body['name']!r} bbox {[round(v, 3) for v in body['bbox']]}")
        rows = [{"name": lf["name"], "bbox": [round(v, 3) for v in lf["bbox"]]} for i, lf in enumerate(asm["leaves"])
                if i != asm["body"]]
        for r in rows:
            print(f"  {r['name']:<14} {r['bbox']}")
        if a.json:
            Path(a.json).write_text(json.dumps({"header": asm["header"], "body": body["bbox"], "parts": rows}, indent=1))
        return 0
    if a.cmd == "pads":
        recs = read_d356(a.d356, aux_origin(a.board))
        want = [r for r in a.refs.split(",") if r]
        for r in recs:
            if not want or any(r["ref6"] == w[:6] for w in want):
                print(json.dumps(r))
        return 0
    res = qc(a.ws, a.sheet)
    for ln in summary_lines(res):
        print(ln)
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1, default=str))
    return 1 if res.get("problems") else 0


if __name__ == "__main__":
    sys.exit(main())
