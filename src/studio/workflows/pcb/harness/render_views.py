# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Render a pcbkit job (rows x views, Workbench, orthographic) inside Blender. One code path, two ways to run it:
  cold:      blender -b --factory-startup --python render_views.py -- job.json
  resident:  blender -b --factory-startup --python render_views.py -- --serve <addr_file> <authkey_hex>
             (requests {"op": "render", "job": {...}} / {"op": "quit"}; the scene is reset for every job)"""
import json
import os
import sys
import time
import traceback
from pathlib import Path

import bpy
from mathutils import Vector


def _reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.engine = "BLENDER_WORKBENCH"
    sc.display.shading.light = "STUDIO"
    sc.display.shading.color_type = "OBJECT"
    sc.display.shading.show_cavity = True
    sc.display.shading.show_backface_culling = False
    sc.render.film_transparent = False
    sc.world = bpy.data.worlds.new("w")
    sc.world.color = (0.92, 0.92, 0.92)
    return sc


def render(job):
    sc = _reset()
    sc.render.resolution_x, sc.render.resolution_y = job["w"], job["h"]
    objs = {}
    for kind, table in (("full", job["stl"]), ("sec", job.get("sec_stl") or {})):
        for name, path in sorted(table.items()):
            bpy.ops.wm.stl_import(filepath=path)
            o = bpy.context.selected_objects[0]
            o.name, o.color = f"{kind}_{name}", tuple(job["colors"][name])
            objs[(kind, name)] = o
    cam_data = bpy.data.cameras.new("cam")
    cam_data.type = "ORTHO"
    cam = bpy.data.objects.new("cam", cam_data)
    sc.collection.objects.link(cam)
    sc.camera = cam
    ctr, size = Vector(job["centre"]), job["size"]
    out = Path(job["out_dir"])
    out.mkdir(parents=True, exist_ok=True)
    done = []
    for row in job["rows"]:
        for v in job["views"]:
            kind = "sec" if v.get("section") else "full"
            for (k, n), o in objs.items():
                o.hide_render = not (k == kind and n in row["objects"])
            d = Vector(v["dir"]).normalized()
            cam.location = ctr - d * size * 3
            cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
            cam_data.ortho_scale = v["scale"]
            cam_data.clip_start, cam_data.clip_end = 0.1, size * 10
            sc.render.filepath = str(out / f"{row['name']}_{v['name']}.png")
            bpy.ops.render.render(write_still=True)
            done.append(sc.render.filepath)
    return done


def serve(addr_file, key):
    from multiprocessing.connection import Listener
    lst = Listener(("127.0.0.1", 0), authkey=bytes.fromhex(key))
    with open(addr_file + ".tmp", "w") as f:
        f.write(f"{lst.address[0]}:{lst.address[1]}")
    os.replace(addr_file + ".tmp", addr_file)
    while True:
        conn = lst.accept()
        try:
            while True:
                try:
                    req = conn.recv()
                except EOFError:
                    break
                if req.get("op") == "quit":
                    conn.send({"ok": True})
                    sys.exit(0)
                t0 = time.time()
                try:
                    conn.send({"ok": True, "files": render(req["job"]), "secs": round(time.time() - t0, 3)})
                except Exception:  # noqa
                    conn.send({"ok": False, "error": traceback.format_exc(limit=4)[-1500:]})
        finally:
            conn.close()


if __name__ == "__main__":
    a = sys.argv[sys.argv.index("--") + 1:]
    if a[0] == "--serve":
        serve(a[1], a[2])
    else:
        render(json.loads(Path(a[0]).read_text()))
