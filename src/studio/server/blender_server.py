# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Runs INSIDE a resident `blender -b --factory-startup --python blender_server.py -- <addr_file> <authkey_hex>` (SoL-Studio).
Behaviour:
  * `open` also accepts a .glb/.gltf (imported into an empty scene);
  * looks render with BLENDER_WORKBENCH (shading.light STUDIO, color_type TEXTURE);
  * time t -> frame_start + t * fps / fps_base of the scene;
  * camera may be a camera_path.json: pose at t = its nearest frame (position, quaternion_wxyz, fov_y_deg, VERTICAL fit);
  * default size = scene (or camera_path) resolution scaled to at most 960 px on the longer side.
The scene stays loaded between requests; every look restores the render settings it changed."""
import contextlib
import io
import json
import math
import os
import sys
import time
import traceback
from multiprocessing.connection import Listener

import bpy
from mathutils import Quaternion, Vector

args = sys.argv[sys.argv.index("--") + 1:]
addr_file, key = args[0], bytes.fromhex(args[1])
ns = {"bpy": bpy, "__name__": "__studio__"}
lst = Listener(("127.0.0.1", 0), authkey=key)
with open(addr_file + ".tmp", "w") as f:
    f.write(f"{lst.address[0]}:{lst.address[1]}")
os.replace(addr_file + ".tmp", addr_file)
state = {"path": None, "mtime": None, "user_dirty": False}   # own flag: open/save -> clean, other code -> unsaved changes
DEFAULT_MAX = 960


def disk_mtime(p):
    try:
        return os.stat(p).st_mtime_ns
    except OSError:
        return None


def load(path):
    if path.lower().endswith((".glb", ".gltf")):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=path)
    else:
        bpy.ops.wm.open_mainfile(filepath=path)


def open_if_needed(path, notes):
    path = os.path.abspath(path)
    cur = state["path"]
    if cur != path:
        load(path)
        notes.append(f"opened {path}")
    elif disk_mtime(path) != state["mtime"]:
        if state["user_dirty"]:
            notes.append("the file changed on disk but the session has unsaved changes: kept the session scene")
            return
        load(path)
        notes.append(f"re-opened {path} (changed on disk)")
    else:
        notes.append("session scene of " + os.path.basename(path) + (" (unsaved changes)" if state["user_dirty"] else " (= file on disk)"))
        return
    state["path"], state["mtime"], state["user_dirty"] = path, disk_mtime(path), False


def fit(w, h, cap=DEFAULT_MAX):
    s = min(1.0, cap / max(w, h))
    return max(16, int(round(w * s))), max(16, int(round(h * s)))


def shots(req):
    sc = bpy.context.scene
    sh = sc.display.shading
    old = (sc.camera, sc.render.engine, sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage,
           sc.render.filepath, sc.render.film_transparent, sc.frame_current, sh.light, sh.color_type)
    settings = sc.render.image_settings
    image_format = (settings.file_format, settings.color_mode, settings.color_depth)
    subframe = sc.frame_subframe
    tmp_world = tmp_cam = None
    info = {}
    try:
        if req.get("camera_path"):
            cp = json.load(open(req["camera_path"]))
            frames = sorted(cp["frames"], key=lambda x: x["t"])
            data = bpy.data.cameras.new("studio_look_cam")
            tmp_cam = bpy.data.objects.new("studio_look_cam", data)
            sc.collection.objects.link(tmp_cam)
            sc.camera = tmp_cam
            res = req.get("res") or list(fit(int(cp.get("width", 640)), int(cp.get("height", 480))))
            cam_label = os.path.relpath(req["camera_path"], req.get("cwd") or os.getcwd())
        else:
            cam_name = req.get("camera")
            if cam_name:
                cam = bpy.data.objects.get(cam_name)
                if cam is None or cam.type != "CAMERA":
                    names = [o.name for o in bpy.data.objects if o.type == "CAMERA"]
                    raise ValueError(f"no camera named {cam_name!r}; cameras in the scene: {names} (or pass a camera_path.json path)")
                sc.camera = cam
            if sc.camera is None:
                raise ValueError("the scene has no active camera; pass look.camera (a camera name or a camera_path.json path)")
            pct = sc.render.resolution_percentage / 100.0
            res = req.get("res") or list(fit(int(sc.render.resolution_x * pct), int(sc.render.resolution_y * pct)))
            cam_label = sc.camera.name
        sc.render.engine = "BLENDER_WORKBENCH"
        sh.light = "STUDIO"
        sh.color_type = "TEXTURE"
        sc.render.film_transparent = False
        sc.render.resolution_x, sc.render.resolution_y = int(res[0]), int(res[1])
        sc.render.resolution_percentage = 100
        sc.render.image_settings.file_format = "PNG"
        sc.render.image_settings.color_mode = "RGB"
        if sc.world is None:
            sc.world = tmp_world = bpy.data.worlds.new("studio_look_world")
        used = []
        fps = sc.render.fps / (sc.render.fps_base or 1.0)
        for s in req["shots"]:
            t = float(s["t"])
            if tmp_cam is not None:
                f = min(frames, key=lambda x: abs(x["t"] - t))
                tmp_cam.location = Vector(f["position"])
                tmp_cam.rotation_mode = "QUATERNION"
                tmp_cam.rotation_quaternion = Quaternion(f["quaternion_wxyz"])
                tmp_cam.data.sensor_fit = "VERTICAL"
                tmp_cam.data.angle_y = math.radians(float(f.get("fov_y_deg", 50.0)))
                bpy.context.view_layer.update()
                used.append(f["t"])
            else:
                fr = sc.frame_start + t * fps
                sc.frame_set(int(math.floor(fr)), subframe=fr - math.floor(fr))
                used.append(round(fr, 3))
            sc.render.filepath = s["png"]
            bpy.ops.render.render(write_still=True)
        info = {"camera": cam_label, "resolution": [sc.render.resolution_x, sc.render.resolution_y],
                "frames": ({"camera_path_t_used": used} if tmp_cam is not None else {"scene_frames": used, "fps": fps})}
        return info
    finally:
        (sc.camera, sc.render.engine, sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage,
         sc.render.filepath, sc.render.film_transparent, fc, sh.light, sh.color_type) = old
        # Setting the file format can implicitly change the supported channel
        # and depth enums. Restore the format before the other two fields.
        settings.file_format, settings.color_mode, settings.color_depth = image_format
        sc.frame_set(fc, subframe=subframe)
        sc.camera = old[0]  # camera markers may have switched it in frame_set
        if tmp_world is not None:
            sc.world = None
            bpy.data.worlds.remove(tmp_world)
        if tmp_cam is not None:
            data = tmp_cam.data
            bpy.data.objects.remove(tmp_cam, do_unlink=True)
            bpy.data.cameras.remove(data)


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
            out, ok, info, notes = io.StringIO(), True, {}, []
            try:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    if req.get("cwd"):
                        os.chdir(req["cwd"])
                    if req.get("open"):
                        open_if_needed(req["open"], notes)
                    if req.get("code"):
                        fp0 = bpy.data.filepath
                        m0 = disk_mtime(fp0) if fp0 else None
                        try:
                            exec(compile(req["code"], "<blender>", "exec"), ns)
                        finally:   # bpy.data.is_dirty is always True in -b mode: a save = the file's mtime changed
                            fp = bpy.data.filepath
                            m = disk_mtime(fp) if fp else None
                            saved = bool(fp) and m is not None and (fp != fp0 or m != m0)
                            state["user_dirty"] = not saved
                            if saved:
                                state["path"], state["mtime"] = os.path.abspath(fp), m
                    if req.get("shots"):
                        info = shots(req)
            except SystemExit:
                raise
            except BaseException:
                ok = False
                out.write(traceback.format_exc(limit=6))
            info.update(file=state["path"] or (bpy.data.filepath or None),
                        unsaved_changes=bool(state["user_dirty"]) if state["path"] else None,
                        cameras=[o.name for o in bpy.data.objects if o.type == "CAMERA"])
            conn.send({"ok": ok, "text": out.getvalue()[-6000:], "notes": notes, "info": info, "secs": round(time.time() - t0, 3)})
    finally:
        conn.close()
