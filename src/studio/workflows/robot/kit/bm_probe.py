# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Source side of the bm chain (.blend). Runs INSIDE Blender, cold for kit-pair
  blender -b --factory-startup <file.blend> --python bm_probe.py -- <job.json>
and, unchanged, inside the studio's resident Blender (op "kitprobe" -> run(job)).
Imports the exporter, calls its describe() (MODEL as plain JSON) and renders the source parts with Workbench
(material colours = the materials' Base Color, Standard view, transparent film) from the model camera at each
pose: parts moved by the joint table (kit/kinematics.py). Everything it changes is restored, nothing is saved.
job = {"exporter", "poses": [{joint: rad}] or null (= kinematics.default_poses), "out": json path, "png_dir", "camera": name or null}"""
import importlib.util
import json
import os
import sys
import time
import traceback

import bpy
import numpy as np
from mathutils import Matrix

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import kinematics as KIN  # noqa: E402


def _plain(x):
    if isinstance(x, dict):
        return {str(k): _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    if isinstance(x, np.ndarray):
        return _plain(x.tolist())
    if isinstance(x, np.floating):
        return float(x)
    if isinstance(x, np.integer):
        return int(x)
    return x


def describe(exporter):
    ws = os.path.dirname(os.path.abspath(exporter))
    for k, m in list(sys.modules.items()):
        f = getattr(m, "__file__", None) or ""
        if f and os.path.abspath(f).startswith(ws + os.sep):
            del sys.modules[k]
    spec = importlib.util.spec_from_file_location("kit_exporter_probe", exporter)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not hasattr(mod, "describe"):
        raise ValueError(f"{os.path.basename(exporter)} has no describe() (the kit renders the source through it)")
    M = mod.describe()
    keep = {k: M.get(k) for k in ("name", "parts", "joints", "sites", "camera")}
    for p in (keep.get("parts") or {}).values():
        for k in [k for k in p if k not in ("V", "F", "rgba", "density")]:
            p.pop(k)
    return _plain(keep)


def render(model, poses, png_dir, camera=None):
    sc = bpy.context.scene
    S = float(sc.unit_settings.scale_length or 1.0)
    parts = model["parts"]
    obs = {n: bpy.data.objects.get(n) for n in parts}
    cam = bpy.data.objects.get(camera or (model.get("camera") or {}).get("name") or "")
    if cam is None or cam.type != "CAMERA":
        cam = sc.camera
    if cam is None:
        raise ValueError("no camera to render the source from")
    W, H = (int(x) for x in (model.get("camera") or {}).get("size") or (sc.render.resolution_x, sc.render.resolution_y))
    basis = {o.name: o.matrix_basis.copy() for o in bpy.data.objects}
    # Linux port: assigning matrix_basis re-decomposes it (euler round trip, not bit-exact with every libm), so the
    # raw channels are restored too; a warm session (studio) then stays bit-identical to a cold one (kit-pair).
    CH = ("location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale")
    chans = {o.name: (o.rotation_mode, *[tuple(getattr(o, c)) for c in CH]) for o in bpy.data.objects}

    def unpose(o):
        o.matrix_basis = basis[o.name]
        o.rotation_mode = chans[o.name][0]
        for c, v in zip(CH, chans[o.name][1:]):
            setattr(o, c, v)
    hide = {o.name: o.hide_render for o in bpy.data.objects}
    mats = {}
    for m in bpy.data.materials:
        mats[m.name] = tuple(m.diffuse_color)
    old = (sc.camera, sc.render.engine, sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage,
           sc.render.filepath, sc.render.film_transparent, sc.view_settings.view_transform, sc.display.shading.light,
           sc.display.shading.color_type, sc.display.render_aa, sc.render.image_settings.file_format,
           sc.render.image_settings.color_mode)
    pngs = []
    try:
        for m in bpy.data.materials:
            if m.use_nodes and m.node_tree:
                for nd in m.node_tree.nodes:
                    if nd.type == "BSDF_PRINCIPLED":
                        m.diffuse_color = tuple(nd.inputs["Base Color"].default_value[:3]) + (1.0,)
                        break
        for o in bpy.data.objects:
            if o.type == "MESH":
                o.hide_render = o.name not in parts
        sc.camera = cam
        sc.render.engine = "BLENDER_WORKBENCH"
        sc.display.shading.light = "STUDIO"
        sc.display.shading.color_type = "MATERIAL"
        sc.display.render_aa = "8"
        sc.view_settings.view_transform = "Standard"
        sc.render.film_transparent = True
        sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = W, H, 100
        sc.render.image_settings.file_format = "PNG"
        sc.render.image_settings.color_mode = "RGBA"
        M0 = {n: np.array(o.matrix_world) for n, o in obs.items() if o is not None}

        def depth(o):
            k = 0
            while o.parent is not None:
                o, k = o.parent, k + 1
            return k
        order = sorted([o for o in obs.values() if o is not None], key=depth)
        for i, q in enumerate(poses):
            T = KIN.part_transforms(parts, model.get("joints") or {}, q)
            for o in order:
                Tb = np.array(T[o.name], float)
                Tb[:3, 3] = Tb[:3, 3] / S
                o.matrix_world = Matrix((Tb @ M0[o.name]).tolist())
                bpy.context.view_layer.update()
            f = os.path.join(png_dir, f"src_{i}.png")
            sc.render.filepath = f
            bpy.ops.render.render(write_still=True)
            pngs.append(f)
            for o in order:
                unpose(o)
            bpy.context.view_layer.update()
        return pngs, cam.name
    finally:
        for o in bpy.data.objects:
            unpose(o)
            o.hide_render = hide[o.name]
        for m in bpy.data.materials:
            m.diffuse_color = mats[m.name]
        (sc.camera, sc.render.engine, sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage,
         sc.render.filepath, sc.render.film_transparent, sc.view_settings.view_transform, sc.display.shading.light,
         sc.display.shading.color_type, sc.display.render_aa, sc.render.image_settings.file_format,
         sc.render.image_settings.color_mode) = old
        bpy.context.view_layer.update()


def run(job):
    t0 = time.time()
    try:
        model = describe(job["exporter"])
        poses = job["poses"] if job.get("poses") is not None else KIN.default_poses(model.get("joints") or {})
        pngs, cam = render(model, poses, job["png_dir"], job.get("camera")) if job.get("png_dir") else ([], None)
        return {"ok": True, "model": model, "poses": poses, "pngs": pngs, "camera": cam, "secs": round(time.time() - t0, 2)}
    except BaseException:  # noqa
        return {"ok": False, "error": traceback.format_exc(limit=5)[-1500:]}


if __name__ == "__main__" and "--" in sys.argv:
    job = json.loads(open(sys.argv[sys.argv.index("--") + 1]).read())
    res = run(job)
    with open(job["out"], "w") as fh:
        json.dump(res, fh)
