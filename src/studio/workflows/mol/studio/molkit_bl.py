# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""SoL-Studio mol kit, Blender side (runs inside Blender): probe the open .blend (render settings, Molecular Nodes atoms in
Angstrom, every atom projected through the camera named like each design view) and preview renders (Cycles CPU, 400 x
300, 16 samples) for views whose outputs/<view>.png is missing. Settings are restored, nothing is saved.
Resident: blender_server.py request {"molprobe": {...}}. Cold: blender -b FIG.blend --python molkit_bl.py -- T.json OUT.json [PREVIEW_DIR VIEW ...]"""
import json
import sys

import bpy
import numpy as np

W, H = 1600, 1200


def _has_ao(nt, seen):
    for n in nt.nodes:
        if n.bl_idname == "ShaderNodeAmbientOcclusion":
            return True
        if getattr(n, "node_tree", None) is not None and n.node_tree.name not in seen:
            seen.add(n.node_tree.name)
            if _has_ao(n.node_tree, seen):
                return True
    return False


def probe(T):
    sc = bpy.context.scene
    dg = bpy.context.evaluated_depsgraph_get()
    r = {"engine": sc.render.engine, "res": [sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage],
         "view_transform": sc.view_settings.view_transform}
    if sc.render.engine == "CYCLES":
        r.update(device=sc.cycles.device, samples=sc.cycles.samples, fast_gi=bool(sc.cycles.use_fast_gi))
    bg = sc.world.node_tree.nodes.get("Background") if sc.world and sc.world.use_nodes else None
    r["world_rgb"] = [round(x, 2) for x in bg.inputs[0].default_value[:3]] if bg else None
    vis = [o for o in sc.objects if not o.hide_render]
    mats = {s.material for o in vis if o.type == "MESH" for s in o.material_slots if s.material}
    for o in vis:
        for md in o.modifiers:
            if md.type == "NODES" and md.node_group:
                for n in md.node_group.nodes:
                    for i in n.inputs:
                        if i.type == "MATERIAL" and getattr(i, "default_value", None):
                            mats.add(i.default_value)
    r["ao_node"] = any(m.use_nodes and _has_ao(m.node_tree, set()) for m in mats)
    mols = [o for o in vis if o.type == "MESH" and "chain_id" in o.data.attributes and len(o.data.vertices) > 0]
    P = []
    for o in mols:
        co = np.empty(len(o.data.vertices) * 3, np.float32)
        o.data.vertices.foreach_get("co", co)
        P.append(co.reshape(-1, 3) @ np.array(o.matrix_world)[:3, :3].T + np.array(o.matrix_world)[:3, 3])
    P = np.concatenate(P) if P else np.zeros((0, 3))
    src = P if len(P) == T["n_atoms"] else np.asarray(T["xyz"]) * 0.01
    out = {"ok": True, "render": r, "mol_objects": [o.name for o in mols], "n_atoms": len(P),
           "bbox_A": (np.r_[P.min(0), P.max(0)] / 0.01).tolist() if len(P) else None,
           "cameras": [o.name for o in bpy.data.objects if o.type == "CAMERA"], "cams": {}}
    for v in T["views"]:
        c = bpy.data.objects.get(v)
        if c is None or c.type != "CAMERA" or not len(src):
            out["cams"][v] = None
            continue
        pm = np.array(c.calc_matrix_camera(dg, x=W, y=H, scale_x=sc.render.pixel_aspect_x, scale_y=sc.render.pixel_aspect_y))
        h = np.c_[src, np.ones(len(src))] @ (pm @ np.array(c.matrix_world.inverted())).T
        ndc = h[:, :3] / h[:, 3:4]
        out["cams"][v] = {"px": np.c_[(ndc[:, 0] + 1) / 2 * W, (1 - ndc[:, 1]) / 2 * H].round(2).tolist(),
                          "behind": int((h[:, 3] <= 0).sum()), "lens": c.data.lens, "sensor_fit": c.data.sensor_fit}
    return out


def preview(views, outdir):
    sc = bpy.context.scene
    keep = (sc.camera, sc.render.engine, sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage,
            sc.render.filepath, sc.cycles.samples, sc.cycles.device)
    done = {}
    try:
        sc.render.engine = "CYCLES"
        sc.cycles.device, sc.cycles.samples = "CPU", 16
        sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = 400, 300, 100
        sc.render.image_settings.file_format = "PNG"
        for v in views:
            c = bpy.data.objects.get(v)
            if c is None or c.type != "CAMERA":
                continue
            sc.camera = c
            sc.render.filepath = f"{outdir}/preview_{v}.png"
            bpy.ops.render.render(write_still=True)
            done[v] = sc.render.filepath
    finally:
        (sc.camera, sc.render.engine, sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage,
         sc.render.filepath, sc.cycles.samples, sc.cycles.device) = keep
    return done


def run(job):
    """job = {truth: T.json path, preview_dir, preview_views} -> {probe, previews}"""
    try:
        T = json.load(open(job["truth"]))
        res = {"probe": probe(T)}
    except Exception as e:  # noqa
        return {"probe": {"ok": False, "error": repr(e)[-400:]}, "previews": {}}
    res["previews"] = preview(job.get("preview_views") or [], job.get("preview_dir")) if job.get("preview_views") else {}
    return res


if __name__ == "__main__" and "--" in sys.argv:
    a = sys.argv[sys.argv.index("--") + 1:]
    r = run({"truth": a[0], "preview_dir": a[2] if len(a) > 2 else None, "preview_views": a[3:]})
    json.dump(r, open(a[1], "w"))
    print("MOLKIT_BL_OK")
