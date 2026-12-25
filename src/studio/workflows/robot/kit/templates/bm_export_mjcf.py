# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Exporter: Blender .blend -> MuJoCo, from the chain kit template (blender-mjcf style: mesh objects = links, Empties =
hinge joints). Run: blender -b <file.blend> --python <this file>
describe() reads the open .blend into the MODEL dict documented in mjcf_writer.py (METRES -- the scene's unit scale is
applied --, RADIANS, world transforms baked, Z up as in Blender); main() writes OUT_DIR/scene.xml + OUT_DIR/meshes/.
kit-pair (and the studio) render the source through describe() as well, so keep its name and keep it free of side
effects. Fill the EDIT block with the conventions of YOUR .blend. Every mesh part must be the root or be moved by
exactly one joint Empty (its nearest joint ancestor)."""
import math
import os
import sys

import bpy
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mjcf_writer as MW  # noqa: E402

OUT_DIR = os.path.join(HERE, "__OUT_REL__")     # regenerated on every run
# ---------------------------------------------------------------------- EDIT: conventions of your .blend
JOINT_PREFIX = "joint_"         # Empties whose name starts with this are hinge joints (joint name = Empty name)
JOINT_AXIS = "Z"                # hinge axis = this local axis of the Empty ("X", "Y" or "Z")
LIMIT_PROPS = ("min", "max")    # custom properties on the Empty holding the limits
LIMIT_UNIT = "deg"              # "deg" or "rad"
DENSITY_PROP = "density"        # custom property on each mesh part, kg/m^3
DEFAULT_DENSITY = 1000.0
SITES = {}                      # {site name: object name}; the site's z axis = the object's local +Z
CAMERA = None                   # camera object name (None = the scene camera)
COLLISION = {}                  # {part: "auto" | "hull" | "islands" | "coacd" | "none"} (default "auto")
ACTUATOR = {"kp": 20.0, "kv": 1.0}
KEYFRAMES = {}                  # {name: {joint: angle RADIANS}}
# ---------------------------------------------------------------------- END EDIT


def lin_to_srgb(c):
    c = min(max(c, 0.0), 1.0)
    return c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def base_colour(ob):
    """Material Base Color (Blender stores it linear) -> sRGB rgba, as the colour you see / pick in Blender."""
    for sl in ob.material_slots:
        m = sl.material
        if m is None:
            continue
        if m.use_nodes and m.node_tree:
            for nd in m.node_tree.nodes:
                if nd.type == "BSDF_PRINCIPLED":
                    return tuple(lin_to_srgb(x) for x in nd.inputs["Base Color"].default_value[:3]) + (1.0,)
        return tuple(lin_to_srgb(x) for x in m.diffuse_color[:3]) + (1.0,)
    return (0.7, 0.7, 0.7, 1.0)


def world_mesh(ob, scale):
    dg = bpy.context.evaluated_depsgraph_get()
    ev = ob.evaluated_get(dg)
    me = ev.to_mesh()
    me.calc_loop_triangles()
    M = np.array(ob.matrix_world)
    V = np.array([tuple(v.co) for v in me.vertices], float)
    V = (V @ M[:3, :3].T + M[:3, 3]) * scale
    F = np.array([tuple(t.vertices) for t in me.loop_triangles], int).reshape(-1, 3)
    ev.to_mesh_clear()
    return V, F


def is_joint(o):
    return o is not None and o.type == "EMPTY" and o.name.startswith(JOINT_PREFIX)


def joint_of(o):
    """Nearest joint Empty above o (None if a mesh part comes first or there is none)."""
    p = o.parent
    while p is not None:
        if is_joint(p):
            return p
        if p.type == "MESH":
            return None
        p = p.parent
    return None


def describe():
    sc = bpy.context.scene
    S = float(sc.unit_settings.scale_length or 1.0)     # metres per Blender unit
    meshes = [o for o in sc.objects if o.type == "MESH" and not o.hide_render]
    parts, moved_by = {}, {}
    for o in meshes:
        V, F = world_mesh(o, S)
        parts[o.name] = {"V": V, "F": F, "rgba": base_colour(o), "density": float(o.get(DENSITY_PROP, DEFAULT_DENSITY)),
                         "collision": COLLISION.get(o.name, "auto")}
        j = joint_of(o)
        if j is not None:
            moved_by[j.name] = o.name
    root = [o.name for o in meshes if joint_of(o) is None and o.name not in moved_by.values()]
    ax_i = "XYZ".index(JOINT_AXIS)
    joints = {}

    def part_above(o):
        p = o.parent
        while p is not None:
            if p.name in parts:
                return p.name
            if is_joint(p) and p.name in moved_by:
                return moved_by[p.name]
            p = p.parent
        return root[0] if root else None
    for e in [o for o in sc.objects if is_joint(o) and o.name in moved_by]:
        M = np.array(e.matrix_world)
        parent = part_above(e)
        lo, hi = (float(e[k]) for k in LIMIT_PROPS)
        if LIMIT_UNIT == "deg":
            lo, hi = math.radians(lo), math.radians(hi)
        joints[e.name] = {"parent": parent, "child": moved_by[e.name], "origin": M[:3, 3] * S,
                          "axis": M[:3, ax_i] / np.linalg.norm(M[:3, ax_i]), "range": (lo, hi)}
    sites = {}
    for sn, on in SITES.items():
        o = sc.objects[on]
        M = np.array(o.matrix_world)
        sites[sn] = {"part": part_above(o), "pos": M[:3, 3] * S, "zaxis": M[:3, 2] / np.linalg.norm(M[:3, 2])}
    cam = sc.objects[CAMERA] if CAMERA else sc.camera
    cd = cam.data
    W = sc.render.resolution_x * sc.render.resolution_percentage // 100
    H = sc.render.resolution_y * sc.render.resolution_percentage // 100
    fit = cd.sensor_fit if cd.sensor_fit != "AUTO" else ("HORIZONTAL" if W >= H else "VERTICAL")
    if fit == "HORIZONTAL":
        fovx = 2 * math.atan(cd.sensor_width / 2 / cd.lens)
        fovy = 2 * math.atan(math.tan(fovx / 2) * H / W)
    else:
        fovy = 2 * math.atan((cd.sensor_width if cd.sensor_fit == "AUTO" else cd.sensor_height) / 2 / cd.lens)
    CM = np.array(cam.matrix_world)
    camera = {"name": cam.name, "pos": CM[:3, 3] * S, "xaxis": CM[:3, 0] / np.linalg.norm(CM[:3, 0]),
              "yaxis": CM[:3, 1] / np.linalg.norm(CM[:3, 1]), "fovy": math.degrees(fovy), "size": (W, H)}
    name = os.path.splitext(os.path.basename(bpy.data.filepath))[0] or "robot"
    return {"name": name, "parts": parts, "joints": joints, "sites": sites, "camera": camera, "actuator": ACTUATOR,
            "keyframes": KEYFRAMES}


def main():
    print("wrote", MW.write_scene(describe(), OUT_DIR))


if __name__ == "__main__":
    main()
