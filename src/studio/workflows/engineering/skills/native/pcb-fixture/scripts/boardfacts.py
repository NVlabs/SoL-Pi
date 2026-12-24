# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""boardfacts.py: mechanical facts of a KiCad board as JSON (run with kpython = KiCad 9's Python with pcbnew).

  kpython boardfacts.py BOARD.kicad_pcb [-o facts.json]

KiCad page frame (mm, y grows DOWN). Keys:
  outline       Edge.Cuts polygon(s) (outer + cut-outs), edges bbox [x0, y0, x1, y1], thickness
  step_origin   [0, 0]: KiCad 9.0.9 `kicad-cli pcb export step` without origin options keeps the PAGE origin and
                flips y (STEP x = x, STEP y = -y; measured on exported boards: the board body lands exactly on the
                Edge.Cuts outline in this frame). The board body solid spans z = 0 .. dielectric (1.51 for a 1.6 mm
                default stack-up); component models sit on z = -0.08 (bottom) and z = 1.59 (top) - read them from the
                STEP rather than from `thickness`.
  aux_origin    drill/aux origin (the origin of `kicad-cli pcb export ipcd356` / pos --use-drill-file-origin)
  holes         every non-plated hole (ref, pad, x, y, drill) + plated holes with drill >= 2 mm
  footprints    ref, value, fpid, side (F/B), x, y, rot, attributes, dnp, models (file, offset, scale, rotate),
                pads (number, net, x, y, size, drill, type, layers F/B), body boxes per graphic layer in the board
                frame and in the footprint-local frame (rotation 0, unflipped, origin = footprint anchor)
Reads only; the board file is never written."""
import argparse
import json
import sys

import pcbnew

LAYERS = ("F.Fab", "B.Fab", "F.SilkS", "B.SilkS", "F.CrtYd", "B.CrtYd", "F.Courtyard", "B.Courtyard")


def mm(v):
    return round(pcbnew.ToMM(v), 4)


def boxes(fp):
    out = {}
    for it in fp.GraphicalItems():
        if "SHAPE" not in it.GetClass().upper():
            continue
        ln = it.GetLayerName()
        if ln not in LAYERS:
            continue
        bb = it.GetBoundingBox()
        b = [mm(bb.GetX()), mm(bb.GetY()), mm(bb.GetRight()), mm(bb.GetBottom())]
        o = out.get(ln)
        out[ln] = b if o is None else [min(o[0], b[0]), min(o[1], b[1]), max(o[2], b[2]), max(o[3], b[3])]
    return out


def pads(fp):
    out = []
    for p in fp.Pads():
        a = p.GetAttribute()
        typ = {pcbnew.PAD_ATTRIB_PTH: "PTH", pcbnew.PAD_ATTRIB_NPTH: "NPTH", pcbnew.PAD_ATTRIB_SMD: "SMD"}.get(a, "CONN")
        sz = padsize(p)
        out.append({"pad": p.GetNumber(), "net": p.GetNetname(), "x": mm(p.GetPosition().x), "y": mm(p.GetPosition().y),
                    "size": [mm(sz.x), mm(sz.y)], "drill": [mm(p.GetDrillSize().x), mm(p.GetDrillSize().y)],
                    "type": typ, "F": bool(p.IsOnLayer(pcbnew.F_Cu)), "B": bool(p.IsOnLayer(pcbnew.B_Cu))})
    return out


def padsize(p):
    """KiCad 9 pads have per-layer sizes (GetSize(layer)); older builds only GetSize()."""
    for lay in (pcbnew.F_Cu, pcbnew.B_Cu):
        try:
            if p.IsOnLayer(lay):
                return p.GetSize(lay)
        except TypeError:
            break
    try:
        return p.GetSize()
    except TypeError:
        return p.GetSize(pcbnew.F_Cu)


def unflip_zero(fp):
    if fp.IsFlipped():
        try:
            fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
        except (AttributeError, TypeError):
            fp.Flip(fp.GetPosition(), True)
    fp.SetOrientationDegrees(0)
    fp.SetPosition(pcbnew.VECTOR2I(0, 0))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("board")
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    b = pcbnew.LoadBoard(a.board)
    ds = b.GetDesignSettings()
    bb = b.GetBoardEdgesBoundingBox()
    ebox = [mm(bb.GetX()), mm(bb.GetY()), mm(bb.GetRight()), mm(bb.GetBottom())]
    poly = pcbnew.SHAPE_POLY_SET()
    b.GetBoardPolygonOutlines(poly)
    outl = []
    for i in range(poly.OutlineCount()):
        o = poly.Outline(i)
        rings = [[[mm(o.CPoint(k).x), mm(o.CPoint(k).y)] for k in range(o.PointCount())]]
        for h in range(poly.HoleCount(i)):
            hh = poly.Hole(i, h)
            rings.append([[mm(hh.CPoint(k).x), mm(hh.CPoint(k).y)] for k in range(hh.PointCount())])
        outl.append(rings)
    aux = ds.GetAuxOrigin()
    facts = {"board": a.board, "kicad": pcbnew.Version() if hasattr(pcbnew, "Version") else pcbnew.GetBuildVersion(),
             "thickness": mm(ds.GetBoardThickness()), "edges_bbox": ebox,
             "outline": outl, "step_origin": [0.0, 0.0],
             "aux_origin": [mm(aux.x), mm(aux.y)], "holes": [], "footprints": []}
    fps = list(b.GetFootprints())
    for fp in fps:
        ref = fp.GetReference()
        pos = fp.GetPosition()
        d = {"ref": ref, "value": fp.GetValue(), "fpid": fp.GetFPIDAsString(),
             "side": "B" if fp.IsFlipped() else "F", "x": mm(pos.x), "y": mm(pos.y),
             "rot": round(fp.GetOrientationDegrees(), 4), "attributes": int(fp.GetAttributes()),
             "dnp": bool(fp.IsDNP()) if hasattr(fp, "IsDNP") else False,
             "models": [{"file": m.m_Filename, "show": bool(m.m_Show),
                         "offset": [m.m_Offset.x, m.m_Offset.y, m.m_Offset.z],
                         "scale": [m.m_Scale.x, m.m_Scale.y, m.m_Scale.z],
                         "rotate": [m.m_Rotation.x, m.m_Rotation.y, m.m_Rotation.z]} for m in fp.Models()],
             "pads": pads(fp), "boxes": boxes(fp)}
        for p in d["pads"]:
            if p["type"] == "NPTH" or (p["type"] == "PTH" and p["drill"][0] >= 2.0):
                facts["holes"].append({"ref": ref, "pad": p["pad"], "x": p["x"], "y": p["y"], "drill": p["drill"][0],
                                       "type": p["type"]})
        facts["footprints"].append(d)
    # footprint-local frame (in memory only; the board is not saved)
    for fp, d in zip(fps, facts["footprints"]):
        unflip_zero(fp)
        d["local_boxes"] = boxes(fp)
        d["local_pads"] = [{"pad": p["pad"], "x": p["x"], "y": p["y"], "size": p["size"], "drill": p["drill"],
                            "type": p["type"]} for p in pads(fp)]
    txt = json.dumps(facts, indent=1)
    if a.out:
        with open(a.out, "w") as f:
            f.write(txt + "\n")
    else:
        sys.stdout.write(txt + "\n")


if __name__ == "__main__":
    main()
