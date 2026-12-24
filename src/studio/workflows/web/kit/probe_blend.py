# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Chain-kit source probe. Runs INSIDE `blender -b <source.blend> --python probe_blend.py --python <exporter>`
(KIT_PROBE_OUT=<json path>), BEFORE the exporter, on the file as saved. Records what a hand-off can be compared on:
mesh objects, cameras, render size, the scene frame range / fps, the world-space bounding box of all mesh objects at
every frame, each object's motion window (first/last frame its world matrix changes), and image textures (which
objects use them + one distinctive saturated colour of the image, if it has one). Restores the current frame.
Shared by K (kit-export / kit-pair) and F (studio auto-sync): identical facts for the same file."""
import colorsys
import json
import math
import os

import bpy
import numpy as np
from mathutils import Vector

sc = bpy.context.scene
fps = sc.render.fps / (sc.render.fps_base or 1.0)
f0, f1, cur = sc.frame_start, sc.frame_end, sc.frame_current
objs = sorted(sc.objects, key=lambda o: o.name)
meshes = [o for o in objs if o.type == "MESH"]
cams = [o for o in objs if o.type == "CAMERA"]
out = {"file": bpy.data.filepath, "fps": fps, "frame_start": f0, "frame_end": f1,
       "render_size": [int(sc.render.resolution_x * sc.render.resolution_percentage / 100),
                       int(sc.render.resolution_y * sc.render.resolution_percentage / 100)],
       "scene_camera": sc.camera.name if sc.camera else None,
       "mesh": [o.name for o in meshes], "cameras": [o.name for o in cams], "bbox": {}, "motion": {}, "textures": []}


def mat_key(m):
    return tuple(round(x, 5) for r in m for x in r)


track = meshes + cams
prev, first, last = {}, {}, {}
for f in range(f0, f1 + 1):
    sc.frame_set(f)
    pts = []
    for o in meshes:
        mw = o.matrix_world
        pts += [mw @ Vector(c) for c in o.bound_box]
    if pts:
        a = np.array([[p.x, p.y, p.z] for p in pts])
        out["bbox"][str(f)] = [a.min(0).round(5).tolist(), a.max(0).round(5).tolist()]
    for o in track:
        k = mat_key(o.matrix_world)
        if o.name in prev and prev[o.name] != k:
            first.setdefault(o.name, f - 1)
            last[o.name] = f
        prev[o.name] = k
sc.frame_set(cur)
out["motion"] = {n: [(first[n] - f0) / fps, (last[n] - f0) / fps] for n in first}

seen = {}
for o in meshes:
    for sl in o.material_slots:
        m = sl.material
        if not (m and m.use_nodes and m.node_tree):
            continue
        for n in m.node_tree.nodes:
            img = getattr(n, "image", None) if n.bl_idname == "ShaderNodeTexImage" else None
            if img is None:
                continue
            d = seen.setdefault(img.name, {"image": img.name, "file": os.path.basename(img.filepath) or img.name,
                                           "objects": [], "colour": None, "hue": None})
            if o.name not in d["objects"]:
                d["objects"].append(o.name)
for d in seen.values():
    img = bpy.data.images[d["image"]]
    try:
        n = len(img.pixels)
        px = np.empty(n, np.float32)
        img.pixels.foreach_get(px)
        px = px.reshape(-1, 4)
    except Exception:  # noqa
        continue
    op = px[px[:, 3] >= 0.5]
    if not len(op):
        continue
    hsv = np.array([colorsys.rgb_to_hsv(*p[:3]) for p in op[:: max(1, len(op) // 20000)]])
    sat = hsv[(hsv[:, 1] >= 0.35) & (hsv[:, 2] >= 0.2)]
    if len(sat) < 0.02 * len(hsv):
        continue
    ang = sat[:, 0] * 2 * math.pi
    h = (math.degrees(math.atan2(np.sin(ang).mean(), np.cos(ang).mean())) + 360) % 360
    r, g, b = colorsys.hsv_to_rgb(h / 360, float(np.median(sat[:, 1])), float(np.median(sat[:, 2])))
    d["hue"] = round(h, 1)
    d["colour"] = "#%02X%02X%02X" % (round(r * 255), round(g * 255), round(b * 255))
out["textures"] = sorted(seen.values(), key=lambda d: d["image"])
with open(os.environ["KIT_PROBE_OUT"], "w") as f:
    json.dump(out, f)
