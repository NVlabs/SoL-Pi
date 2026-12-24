# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Godot Studio: source side of the sheet, run INSIDE the resident Blender on the session scene (blender_server "gvprobe").
run(job) -> {"ok", "unit_m", "props": [...], "others": {...}, "looks": {cam: png}, "secs"}
props = objects carrying job["lod_prop"] (the two LOD switch distances in metres); per prop: position in Godot
coordinates (Y up, metres: g = k * (x, z, -y), k = the scene's unit scale), the LOD objects (<P>, <P><suffix>...) with
evaluated triangle counts, the collider object (<P><col_suffix>) and LOD0's materials as authored (Principled BSDF).
looks: the props as authored, seen from the Godot preview cameras (job["cams"]: name, rows = Godot basis rows, origin,
fov = vertical degrees), each prop drawn with the LOD its lod_prop band picks for that camera, on a grey floor under
the preview's sun, EEVEE, Standard view. Only the props, the floor and the sun are evaluated / drawn (everything else
hidden while probing); every flag, setting and datablock is restored afterwards, nothing is saved."""
import math
import os
import time

import bpy
from mathutils import Matrix, Vector

C = Matrix(((1, 0, 0), (0, 0, -1), (0, 1, 0)))   # Godot axes -> Blender axes


def unit_k(sc):
    us = sc.unit_settings
    return float(us.scale_length) if us.system != "NONE" else 1.0


def to_godot(v, k):
    return [round(k * v[0], 4), round(k * v[2], 4), round(-k * v[1], 4)]


def srgb_lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def tris(ob, dg):
    if ob is None or ob.type != "MESH":
        return None
    ev = ob.evaluated_get(dg)
    me = ev.to_mesh()
    try:
        me.calc_loop_triangles()
        return len(me.loop_triangles)
    finally:
        ev.to_mesh_clear()


def sock(bs, name):
    i = bs.inputs.get(name)
    if i is None:
        return None
    if i.is_linked:
        n = i.links[0].from_node
        return "tex" if n.type == "TEX_IMAGE" else ("normal map" if n.type in ("NORMAL_MAP", "BUMP") else "procedural")
    v = i.default_value
    try:
        return [round(float(x), 3) for x in v][:3]
    except TypeError:
        return round(float(v), 3)


def material(m):
    if m is None:
        return None
    d = {"name": m.name}
    bs = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if m.use_nodes and m.node_tree else None
    if bs is None:
        d["bsdf"] = None
        return d
    d.update(base=sock(bs, "Base Color"), rough=sock(bs, "Roughness"), metal=sock(bs, "Metallic"),
             normal=sock(bs, "Normal"), alpha=sock(bs, "Alpha"))
    es, ec = sock(bs, "Emission Strength"), sock(bs, "Emission Color")
    d["emission"] = bool(es and (not isinstance(es, float) or es > 0) and ec and (not isinstance(ec, list) or max(ec) > 0))
    return d


def find_child(root, name):
    for c in root.children_recursive:
        if c.name == name:
            return c
    return bpy.data.objects.get(name)


def run(job):
    t0 = time.time()
    sc = bpy.context.scene
    vl = bpy.context.view_layer
    k = unit_k(sc)
    lp, sufs, csuf = job.get("lod_prop", "lod_switch_m"), job.get("lod_suffixes", ["_LOD1", "_LOD2"]), job.get("col_suffix", "_col")
    roots = sorted([o for o in sc.objects if lp in o.keys()], key=lambda o: o.name)
    if not roots:
        return {"ok": False, "error": f"no object in the scene has the custom property {lp!r}", "unit_m": k}
    members = set()
    for r in roots:
        members.add(r)
        members.update(r.children_recursive)
    hv = {o.name: o.hide_viewport for o in sc.objects}
    hr = {o.name: o.hide_render for o in sc.objects}
    tmp = {"objects": [], "meshes": [], "materials": [], "lights": [], "cameras": [], "worlds": []}
    rs = sc.render
    old = (sc.camera, sc.world, rs.engine, rs.resolution_x, rs.resolution_y, rs.resolution_percentage, rs.filepath,
           rs.film_transparent, sc.view_settings.view_transform, sc.view_settings.look, sc.view_settings.exposure,
           sc.view_settings.gamma, rs.image_settings.file_format, rs.image_settings.color_mode)
    ee = sc.eevee
    old_ee = ee.taa_render_samples
    out = {"ok": True, "unit_m": k, "props": [], "looks": {}}
    try:
        for o in sc.objects:
            if o not in members and not o.hide_viewport:
                o.hide_viewport = True
        dg = bpy.context.evaluated_depsgraph_get()
        for r in roots:
            lods = [r] + [find_child(r, r.name + s) for s in sufs]
            col = find_child(r, r.name + csuf)
            ev = r.evaluated_get(dg)
            bb = [ev.matrix_world @ Vector(c) for c in ev.bound_box]
            ctr = sum(bb, Vector()) / 8.0
            lo = [min(v[i] for v in bb) for i in range(3)]
            hi = [max(v[i] for v in bb) for i in range(3)]
            try:
                lod_m = [round(float(x), 3) for x in r[lp]]
            except TypeError:
                lod_m = [round(float(r[lp]), 3)]
            out["props"].append({
                "name": r.name, "pos": to_godot(r.matrix_world.translation, k), "center": to_godot(ctr, k),
                "size_m": [round(k * (hi[0] - lo[0]), 3), round(k * (hi[2] - lo[2]), 3), round(k * (hi[1] - lo[1]), 3)],
                "lod_m": lod_m, "lods": [{"name": o.name, "tris": tris(o, dg)} if o else None for o in lods],
                "col": {"name": col.name, "tris": tris(col, dg), "type": col.type} if col else None,
                "materials": [material(s.material) for s in r.material_slots],
                "modifiers": sorted({m.type for o in lods if o for m in o.modifiers}),
                "children_other": sorted(c.name for c in r.children_recursive if c not in lods and c != col)[:6]})
        oth = [o for o in sc.objects if o not in members and not hr[o.name] and o.type in ("MESH", "CURVE", "LIGHT", "CAMERA", "EMPTY", "FONT", "SURFACE", "META", "VOLUME", "GPENCIL", "GREASEPENCIL")]
        out["others"] = {"count": len(oth), "names": sorted(o.name for o in oth)[:12],
                         "types": sorted({o.type for o in oth}), "instances": sum(1 for o in oth if o.instance_type == "COLLECTION")}
        if job.get("cams"):
            out["looks"] = looks(job, sc, vl, k, out["props"], tmp)
    except Exception as e:  # noqa
        import traceback
        out = {"ok": False, "error": traceback.format_exc(limit=4)[-1500:], "unit_m": k}
    finally:
        (sc.camera, sc.world, rs.engine, rs.resolution_x, rs.resolution_y, rs.resolution_percentage, rs.filepath,
         rs.film_transparent, sc.view_settings.view_transform, sc.view_settings.look, sc.view_settings.exposure,
         sc.view_settings.gamma, rs.image_settings.file_format, rs.image_settings.color_mode) = old
        ee.taa_render_samples = old_ee
        for coll in ("objects", "cameras", "lights", "meshes", "materials", "worlds"):
            for d in tmp[coll]:
                try:
                    getattr(bpy.data, coll).remove(d)
                except Exception:  # noqa
                    pass
        for o in sc.objects:
            if o.name in hv and o.hide_viewport != hv[o.name]:
                o.hide_viewport = hv[o.name]
            if o.name in hr and o.hide_render != hr[o.name]:
                o.hide_render = hr[o.name]
    out["secs"] = round(time.time() - t0, 2)
    return out


def looks(job, sc, vl, k, props, tmp):
    rs = sc.render
    w, h = job.get("res", [480, 270])
    coll = sc.collection
    # floor (Godot: 80 m PlaneMesh at y = 0, albedo sRGB 0.42 0.44 0.46, roughness 0.9)
    fl = job.get("floor") or {"size": 80.0, "albedo": [0.42, 0.44, 0.46], "rough": 0.9}
    me = bpy.data.meshes.new("_gvs_floor")
    s = fl["size"] / 2.0 / k
    me.from_pydata([(-s, -s, 0), (s, -s, 0), (s, s, 0), (-s, s, 0)], [], [(0, 1, 2, 3)])
    mat = bpy.data.materials.new("_gvs_floor")
    mat.use_nodes = True
    bs = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bs.inputs["Base Color"].default_value = [srgb_lin(c) for c in fl["albedo"]] + [1.0]
    bs.inputs["Roughness"].default_value = fl["rough"]
    me.materials.append(mat)
    fo = bpy.data.objects.new("_gvs_floor", me)
    coll.objects.link(fo)
    tmp["meshes"].append(me)
    tmp["materials"].append(mat)
    tmp["objects"].append(fo)
    sun = job.get("sun")
    if sun:
        ld = bpy.data.lights.new("_gvs_sun", "SUN")
        ld.energy = float(job.get("sun_strength", 3.0)) * float(sun.get("energy", 1.0))
        ld.use_shadow = True
        lo = bpy.data.objects.new("_gvs_sun", ld)
        lo.matrix_world = Matrix.LocRotScale(None, (C @ Matrix(sun["rows"])).to_quaternion(), None)
        coll.objects.link(lo)
        tmp["lights"].append(ld)
        tmp["objects"].append(lo)
    wo = bpy.data.worlds.new("_gvs_world")
    wo.use_nodes = True
    bg = wo.node_tree.nodes.get("Background")
    bg.inputs["Color"].default_value = list(job.get("world_rgb", [0.36, 0.42, 0.52])) + [1.0]
    bg.inputs["Strength"].default_value = float(job.get("world_strength", 1.0))
    tmp["worlds"].append(wo)
    sc.world = wo
    cd = bpy.data.cameras.new("_gvs_cam")
    co = bpy.data.objects.new("_gvs_cam", cd)
    coll.objects.link(co)
    tmp["cameras"].append(cd)
    tmp["objects"].append(co)
    sc.camera = co
    rs.engine = "BLENDER_EEVEE_NEXT"
    sc.eevee.taa_render_samples = int(job.get("samples", 16))
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"
    sc.view_settings.exposure, sc.view_settings.gamma = 0.0, 1.0
    rs.film_transparent = False
    rs.resolution_x, rs.resolution_y, rs.resolution_percentage = int(w), int(h), 100
    rs.image_settings.file_format, rs.image_settings.color_mode = "PNG", "RGB"
    keep = {o.name for o in tmp["objects"]}
    shown = {}
    res = {}
    for cam in job["cams"]:
        R = Matrix(cam["rows"])
        o = Vector(cam["origin"])
        co.matrix_world = Matrix.LocRotScale(C @ o / k, (C @ R).to_quaternion(), None)
        cd.sensor_fit = "VERTICAL"
        cd.angle_y = math.radians(float(cam.get("fov", 75.0)))
        cd.clip_start, cd.clip_end = 0.05 / k, 4000.0 / k
        draw = set(keep)
        pick = {}
        for p in props:
            d = (Vector(p["center"]) - o).length
            lm = p["lod_m"]
            i = sum(1 for x in lm if d >= x)
            lods = [x for x in p["lods"]]
            while i > 0 and (i >= len(lods) or lods[i] is None):
                i -= 1
            if lods and lods[i]:
                draw.add(lods[i]["name"])
                pick[p["name"]] = i
        for ob in sc.objects:
            want = ob.name not in draw
            if ob.hide_render != want:
                ob.hide_render = want
            if ob.name in draw and ob.hide_viewport:
                ob.hide_viewport = False
        png = os.path.join(job["out_dir"], f"src_{cam['name']}.png")
        rs.filepath = png
        bpy.ops.render.render(write_still=True)
        res[cam["name"]] = png
        shown[cam["name"]] = pick
    return {"png": res, "lod_shown": shown}
