# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""PyMOL design dump (SoL-Studio template; edit freely). Runs a PyMOL design script and writes what a Blender build
needs: every atom (chain, residue, name, element, xyz in Angstrom, PyMOL colour as RGB 0..1, shown representations),
the stored views (cmd.get_view after `view NAME, recall`), field of view, orthoscopic flag, transparency, background,
plus a PDB of the atoms as the design leaves them (OUT.pdb next to OUT.json).
usage: pymol -cq pml_dump.py -- DESIGN.pml OUT.json      (or: python pml_dump.py DESIGN.pml OUT.json)
PyMOL view convention: R = view[0:9] reshaped 3x3 and transposed; camera-space p = (x - view[12:15]) @ R.T + view[9:12];
the camera looks down -z; field_of_view is vertical (degrees)."""
import json
import re
import sys
from pathlib import Path

REPS = {"lines": 128, "sticks": 1, "spheres": 2, "surface": 4, "label": 8, "nb_spheres": 16, "cartoon": 32, "ribbon": 64,
        "dots": 256, "mesh": 512}


def _bg(cmd):
    bg = str(cmd.get("bg_rgb")).strip()
    try:
        return [float(x) for x in json.loads(bg)]
    except ValueError:
        return [float(x) for x in cmd.get_color_tuple(bg)]


def dump(cmd, design, out):
    text = Path(design).read_text()
    cmd.reinitialize()
    cmd.do(f"@{design}")
    cmd.sync()
    L = []
    cmd.iterate("all", "L.append((model, chain, resi, resn, name, elem, alt, color, reps))", space={"L": L})
    xyz = cmd.get_coords("all")
    rgb = {c: [round(x, 4) for x in cmd.get_color_tuple(c)] for c in {a[7] for a in L}}
    names = cmd.get_names("objects")
    atoms = [{"object": a[0], "chain": a[1], "resi": a[2], "resn": a[3], "name": a[4], "elem": a[5], "alt": a[6],
              "xyz": [round(float(v), 3) for v in p], "rgb": rgb[a[7]], "reps": [k for k, b in REPS.items() if a[8] & b]}
             for a, p in zip(L, xyz if xyz is not None else [])]
    views = {}
    for v in re.findall(r"^\s*view\s+(\w+)\s*,\s*store", text, re.M):
        cmd.view(v, "recall", animate=0)
        views[v] = [float(x) for x in cmd.get_view()]
    D = {"design": design, "n_atoms": len(atoms), "atoms": atoms, "views": views,
         "field_of_view": float(cmd.get("field_of_view")), "orthoscopic": int(cmd.get("orthoscopic")),
         "bg_rgb": _bg(cmd),
         "transparency": {n: float(cmd.get("transparency", n)) for n in names},
         "cartoon_transparency": {n: float(cmd.get("cartoon_transparency", n)) for n in names}}
    Path(out).write_text(json.dumps(D))
    cmd.save(str(Path(out).with_suffix(".pdb")), "all")
    print(f"pml_dump: {len(atoms)} atoms, views {list(views)} -> {out}")


if __name__ in ("__main__", "pymol"):
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[-2:]
    try:
        from pymol import cmd as _cmd
        _cmd.get_version()
    except Exception:  # plain python: start a headless PyMOL
        import pymol2
        _p = pymol2.PyMOL()
        _p.start()
        _cmd = _p.cmd
    dump(_cmd, args[0], args[1])
