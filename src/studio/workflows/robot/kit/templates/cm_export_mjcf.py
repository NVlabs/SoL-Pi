# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Exporter: CAD script (build123d or CadQuery) -> MuJoCo, from the chain kit template. Run: python3 <this file>
describe() turns the CAD script into the MODEL dict documented in mjcf_writer.py (METRES, RADIANS, world coordinates
at the home pose); main() writes OUT_DIR/scene.xml + OUT_DIR/meshes/. kit-pair (and the studio) render the source
through describe() as well, so keep its name and keep it free of side effects.
Fill the EDIT block: how YOUR CAD script states its parts, units, joints, densities, colours, sites and camera."""
import importlib.util
import math  # noqa: F401
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mjcf_writer as MW  # noqa: E402

CAD_FILE = HERE / "__CAD_REL__"     # the CAD script
OUT_DIR = HERE / "__OUT_REL__"      # regenerated on every run
TESS_TOL = 0.02                     # tessellation tolerance, CAD units


def load_cad(path=CAD_FILE):
    """Execute the CAD script as a fresh module (re-read on every call)."""
    spec = importlib.util.spec_from_file_location(f"cad_{Path(path).stem}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def tessellate(solid, unit):
    """build123d Shape / CadQuery Workplane or Shape -> (V (n,3) metres, F (m,3))."""
    if hasattr(solid, "val") and not hasattr(solid, "tessellate"):   # CadQuery Workplane
        solid = solid.val()
    v, f = solid.tessellate(TESS_TOL, 0.1)
    V = np.array([[p.x, p.y, p.z] if hasattr(p, "x") else [p.X, p.Y, p.Z] for p in v], float) * unit
    return V, np.array(f, int)


def hex_rgba(h, a=1.0):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)) + (a,)


def describe():
    cad = load_cad()
    # ------------------------------------------------------------------ EDIT: your CAD script's conventions
    unit = 1.0                      # metres per CAD unit (0.001 if the script is in millimetres)
    solids = {}                     # {part name: solid at the home pose}, e.g. cad.make_parts()
    density = {}                    # {part name: kg/m^3}
    colour = {}                     # {part name: "#RRGGBB"}
    collision = {}                  # {part name: "auto" | "hull" | "islands" | "coacd" | "none"} (default "auto")
    joints = {}                     # {name: {"parent": part, "child": part, "origin": (x, y, z) METRES,
    #                                         "axis": (x, y, z), "range": (lo, hi) RADIANS}}
    sites = {}                      # {name: {"part": part, "pos": (x, y, z) METRES, "zaxis": None}}
    camera = MW.camera_lookat("view", eye=(1.0, -1.0, 0.8), target=(0.0, 0.0, 0.1), up=(0, 0, 1), fovy_deg=45.0, size=(640, 480))
    actuator = {"kp": 20.0, "kv": 1.0}
    keyframes = {}                  # {name: {joint: angle RADIANS}}
    # ------------------------------------------------------------------ END EDIT
    parts = {}
    for n, s in solids.items():
        V, F = tessellate(s, unit)
        parts[n] = {"V": V, "F": F, "rgba": hex_rgba(colour.get(n, "#B3B3B3")), "density": float(density.get(n, 1000.0)),
                    "collision": collision.get(n, "auto")}
    return {"name": Path(CAD_FILE).stem, "parts": parts, "joints": joints, "sites": sites, "camera": camera,
            "actuator": actuator, "keyframes": keyframes}


def main():
    print("wrote", MW.write_scene(describe(), str(OUT_DIR)))


if __name__ == "__main__":
    main()
