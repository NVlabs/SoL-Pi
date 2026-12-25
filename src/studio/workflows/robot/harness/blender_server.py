# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Blender worker that keeps the scene loaded between requests.

Timed shots use frame_start + fps * t. A fingerprint detects changes to scene content.
link_save saves edits after a successful call when the open file matches the linked path.
kitprobe reads the scene and renders Workbench previews without saving changes."""
import array
import contextlib
import hashlib
import io
import math
import os
import sys
import time
import traceback
from multiprocessing.connection import Listener

import bpy

args = sys.argv[sys.argv.index("--") + 1:]
addr_file, key = args[0], bytes.fromhex(args[1])
ns = {"bpy": bpy, "__name__": "__studio__"}
lst = Listener(("127.0.0.1", 0), authkey=key)
with open(addr_file + ".tmp", "w") as f:
    f.write(f"{lst.address[0]}:{lst.address[1]}")
os.replace(addr_file + ".tmp", addr_file)
state = {"path": None, "mtime": None, "user_dirty": False}   # own flag: open/save -> clean, other code -> unsaved changes


def _vals(sock):
    v = getattr(sock, "default_value", None)
    try:
        return tuple(round(float(x), 6) for x in v)
    except TypeError:
        return v if isinstance(v, (int, float, str, bool)) or v is None else str(v)


def fingerprint():
    """Hash of the scene content an export can depend on (change detection)."""
    h = hashlib.sha1()

    def add(*v):
        h.update(repr(v).encode())

    sc = bpy.context.scene
    add(sc.frame_start, sc.frame_end, sc.frame_current, sc.render.fps, sc.camera.name if sc.camera else None,
        sc.world.name if sc.world else None)
    add(sc.unit_settings.system, round(float(sc.unit_settings.scale_length), 9), sc.render.resolution_x, sc.render.resolution_y,
        sc.render.resolution_percentage)
    for o in sorted(bpy.data.objects, key=lambda o: o.name):
        ad = o.animation_data
        add(o.name, o.type, o.parent.name if o.parent else None, o.parent_type, o.parent_bone,
            [round(x, 6) for r in o.matrix_basis for x in r], [round(x, 6) for r in o.matrix_parent_inverse for x in r],
            o.hide_render, o.hide_viewport, o.data.name if o.data else None, [m.name for m in o.modifiers],
            [sl.material.name if sl.material else None for sl in o.material_slots],
            ad.action.name if ad and ad.action else None, [c.name for c in o.constraints],
            sorted((k, repr(o[k])) for k in o.keys() if not k.startswith("_")))
    for m in sorted(bpy.data.meshes, key=lambda m: m.name):
        add(m.name, len(m.vertices), len(m.polygons), [mt.name if mt else None for mt in m.materials])
        co = array.array("f", [0.0]) * (3 * len(m.vertices))
        m.vertices.foreach_get("co", co)
        h.update(co.tobytes())
        for uv in m.uv_layers:
            buf = array.array("f", [0.0]) * (2 * len(uv.data))
            uv.data.foreach_get("uv", buf)
            add(uv.name)
            h.update(buf.tobytes())
    for a in sorted(bpy.data.actions, key=lambda a: a.name):
        for fc in a.fcurves:
            add(a.name, fc.data_path, fc.array_index, fc.mute,
                [(round(k.co[0], 4), round(k.co[1], 6), k.interpolation) for k in fc.keyframe_points])
    for c in sorted(bpy.data.cameras, key=lambda c: c.name):
        add(c.name, c.type, round(c.lens, 5), c.sensor_width, c.sensor_fit, c.clip_start, c.clip_end, c.shift_x, c.shift_y,
            c.ortho_scale)
    for lt in sorted(bpy.data.lights, key=lambda lt: lt.name):
        add(lt.name, lt.type, lt.energy, tuple(lt.color))
    for mat in sorted(bpy.data.materials, key=lambda m: m.name):
        add(mat.name, mat.use_nodes, getattr(mat, "surface_render_method", None), tuple(mat.diffuse_color))
        if mat.node_tree:
            for n in mat.node_tree.nodes:
                add(n.bl_idname, n.name, getattr(getattr(n, "image", None), "name", None),
                    [(i.identifier, _vals(i)) for i in n.inputs])
            add(sorted((l.from_node.name, l.from_socket.identifier, l.to_node.name, l.to_socket.identifier) for l in mat.node_tree.links))
    for img in sorted(bpy.data.images, key=lambda i: i.name):
        add(img.name, img.filepath, tuple(img.size), img.packed_file is not None)
    for w in sorted(bpy.data.worlds, key=lambda w: w.name):
        add(w.name, tuple(w.color))
        if w.node_tree:
            for n in w.node_tree.nodes:
                add(n.bl_idname, n.name, [(i.identifier, _vals(i)) for i in n.inputs])
    return h.hexdigest()


def disk_mtime(p):
    try:
        return os.stat(p).st_mtime_ns
    except OSError:
        return None


def open_if_needed(path, notes):
    path = os.path.abspath(path)
    cur = os.path.abspath(bpy.data.filepath) if bpy.data.filepath else None
    if cur != path:
        bpy.ops.wm.open_mainfile(filepath=path)
        notes.append(f"opened {path}")
    elif disk_mtime(path) != state["mtime"]:
        if state["user_dirty"]:
            notes.append("the file changed on disk but the session has unsaved changes: kept the session scene")
            return
        bpy.ops.wm.open_mainfile(filepath=path)
        notes.append(f"re-opened {path} (changed on disk)")
    else:
        notes.append("session scene of " + os.path.basename(path) + (" (unsaved changes)" if state["user_dirty"] else " (= file on disk)"))
        return
    state["path"], state["mtime"], state["user_dirty"] = path, disk_mtime(path), False


def sync_linked(path, notes):
    """Linked chain: before this request runs code or saves, take the chain's source from disk if another tool (an
    editor, the shell) saved it after the session loaded or saved it. The automatic save would otherwise write the
    session's older scene over that file. The file on disk wins; unsaved session changes are reported as discarded."""
    path = os.path.abspath(path)
    if not bpy.data.filepath or os.path.abspath(bpy.data.filepath) != path or disk_mtime(path) in (None, state["mtime"]):
        return
    discarded = state["user_dirty"]
    bpy.ops.wm.open_mainfile(filepath=path)
    state["path"], state["mtime"], state["user_dirty"] = path, disk_mtime(path), False
    notes.append(f"re-opened {path} (changed on disk)" + ("; unsaved session changes were discarded" if discarded else ""))


def shots(req):
    sc = bpy.context.scene
    old = (sc.camera, sc.render.engine, sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage,
           sc.render.filepath, sc.render.film_transparent, sc.frame_current, sc.view_settings.view_transform)
    settings = sc.render.image_settings
    image_format = settings.file_format, settings.color_mode, settings.color_depth
    subframe, samples = sc.frame_subframe, sc.eevee.taa_render_samples
    cam_name = req.get("camera")
    try:
        if cam_name:
            cam = bpy.data.objects.get(cam_name)
            if cam is None or cam.type != "CAMERA":
                names = [o.name for o in bpy.data.objects if o.type == "CAMERA"]
                raise ValueError(f"no camera named {cam_name!r}; cameras in the scene: {names}")
            sc.camera = cam
        if sc.camera is None:
            raise ValueError("the scene has no active camera; pass camera=")
        sc.render.engine = "BLENDER_EEVEE_NEXT"
        sc.eevee.taa_render_samples = 8
        sc.view_settings.view_transform = "Standard"
        sc.render.film_transparent = False
        sc.render.resolution_x, sc.render.resolution_y = int(req["res"][0]), int(req["res"][1])
        sc.render.resolution_percentage = 100
        sc.render.image_settings.file_format = "PNG"
        sc.render.image_settings.color_mode = "RGB"
        fps = sc.render.fps / (sc.render.fps_base or 1.0)
        for s in req["shots"]:
            f = sc.frame_start + fps * float(s["t"])
            sc.frame_set(int(math.floor(f)), subframe=f - math.floor(f))
            sc.render.filepath = s["png"]
            bpy.ops.render.render(write_still=True)
        return {"camera": sc.camera.name, "resolution": [sc.render.resolution_x, sc.render.resolution_y]}
    finally:
        (sc.camera, sc.render.engine, sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage,
         sc.render.filepath, sc.render.film_transparent, fc, sc.view_settings.view_transform) = old
        settings.file_format, settings.color_mode, settings.color_depth = image_format
        sc.eevee.taa_render_samples = samples
        sc.frame_set(fc, subframe=subframe)
        sc.camera = old[0]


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
                    if req.get("link_save"):
                        sync_linked(req["link_save"], notes)
                    if req.get("code"):
                        fp0 = bpy.data.filepath
                        m0 = disk_mtime(fp0) if fp0 else None
                        fpr0 = fingerprint() if req.get("fingerprint") else None
                        try:
                            exec(compile(req["code"], "<blender>", "exec"), ns)
                        finally:   # bpy.data.is_dirty is always True in -b mode: a save = the file's mtime changed
                            fp = bpy.data.filepath
                            m = disk_mtime(fp) if fp else None
                            saved = bool(fp) and m is not None and (fp != fp0 or m != m0)
                            state["user_dirty"] = not saved
                            if saved:
                                state["path"], state["mtime"] = os.path.abspath(fp), m
                            if fpr0 is not None:
                                info["changed"] = saved or fingerprint() != fpr0
                                info["saved_by_code"] = saved
                        if (req.get("link_save") and info.get("changed") and bpy.data.filepath and state["user_dirty"]
                                and os.path.abspath(bpy.data.filepath) == os.path.abspath(req["link_save"])):
                            fpref = bpy.context.preferences.filepaths
                            keep = fpref.save_version
                            fpref.save_version = 0   # no .blend1 backup from the automatic save
                            try:
                                bpy.ops.wm.save_mainfile()
                            finally:
                                fpref.save_version = keep
                            state["path"], state["mtime"], state["user_dirty"] = os.path.abspath(bpy.data.filepath), disk_mtime(bpy.data.filepath), False
                            info["auto_saved"] = True
                    elif (req.get("link_save") and req.get("force_save") and bpy.data.filepath and state["user_dirty"]
                            and os.path.abspath(bpy.data.filepath) == os.path.abspath(req["link_save"])):
                        fpref = bpy.context.preferences.filepaths
                        keep = fpref.save_version
                        fpref.save_version = 0
                        try:
                            bpy.ops.wm.save_mainfile()
                        finally:
                            fpref.save_version = keep
                        state["path"], state["mtime"], state["user_dirty"] = os.path.abspath(bpy.data.filepath), disk_mtime(bpy.data.filepath), False
                        info["auto_saved"] = True
                    if req.get("shots"):
                        info.update(shots(req))
                    if req.get("kitprobe"):
                        kd = req["kitprobe"].get("kit_dir")
                        if kd and kd not in sys.path:
                            sys.path.insert(0, kd)
                        import bm_probe
                        info["kitprobe"] = bm_probe.run(req["kitprobe"])
            except SystemExit:
                raise
            except BaseException:
                ok = False
                out.write(traceback.format_exc(limit=6))
            info.update(file=bpy.data.filepath or None, unsaved_changes=bool(state["user_dirty"]) if bpy.data.filepath else None,
                        cameras=[o.name for o in bpy.data.objects if o.type == "CAMERA"])
            conn.send({"ok": ok, "text": out.getvalue()[-6000:], "notes": notes, "info": info, "secs": round(time.time() - t0, 3)})
    finally:
        conn.close()
