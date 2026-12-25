# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Cold source render for `kit-pair`. Runs INSIDE `blender -b --factory-startup <file.blend> --python render_blender.py
-- '<json job>'`. Identical settings to the resident Studio render (harness/blender_server.py `shots`):
Eevee 8 samples, Standard view, opaque film with the file's own world and lights, time t s -> frame start + fps * t
(subframes), a named camera, given size.
job = {"shots": [{"t", "png"}], "camera": name | null, "res": [w, h] | null, "result": path}"""
import json
import math
import sys

import bpy

job = json.loads(sys.argv[sys.argv.index("--") + 1])
sc = bpy.context.scene
out = {"ok": True, "error": None, "cameras": [o.name for o in bpy.data.objects if o.type == "CAMERA"],
       "resolution": [sc.render.resolution_x, sc.render.resolution_y]}
try:
    cam_name = job.get("camera")
    if cam_name:
        cam = bpy.data.objects.get(cam_name)
        if cam is None or cam.type != "CAMERA":
            raise ValueError(f"no camera named {cam_name!r}; cameras in the .blend: {out['cameras']}")
        sc.camera = cam
    if sc.camera is None:
        raise ValueError("the .blend has no active camera; pass a camera")
    out["camera"] = sc.camera.name
    sc.render.engine = "BLENDER_EEVEE_NEXT"
    sc.eevee.taa_render_samples = 8
    sc.view_settings.view_transform = "Standard"
    sc.render.film_transparent = False
    if job.get("res"):
        sc.render.resolution_x, sc.render.resolution_y = int(job["res"][0]), int(job["res"][1])
    sc.render.resolution_percentage = 100
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGB"
    out["resolution"] = [sc.render.resolution_x, sc.render.resolution_y]
    fps = sc.render.fps / (sc.render.fps_base or 1.0)
    for s in job["shots"]:
        f = sc.frame_start + fps * float(s["t"])
        sc.frame_set(int(math.floor(f)), subframe=f - math.floor(f))
        sc.render.filepath = s["png"]
        bpy.ops.render.render(write_still=True)
except Exception as e:  # noqa
    out.update(ok=False, error=str(e)[:600])
with open(job["result"], "w") as f:
    json.dump(out, f)
