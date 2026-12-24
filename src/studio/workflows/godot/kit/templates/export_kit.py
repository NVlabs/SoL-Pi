# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Kit export: .blend -> GLB for Godot (studio template; edit freely).
usage: blender -b inputs/kit.blend --python outputs/export_kit.py -- OUT.glb LODS.json
Keeps only the kit (every object carrying LOD_PROP plus its children: LODs, collider), bakes procedural base colours
to textures (Cycles diffuse colour on LOD0's UVs), applies the modifiers, converts the scene's unit scale to metres,
tags the collider children for Godot (COLLIDER_HINT), exports GLB without cameras / lights, and writes each prop's
LOD switch distances for the Godot post-import script (game/kit_import.gd)."""
import json
import sys

import bpy
from mathutils import Matrix

# ---- EDIT: conventions of your .blend --------------------------------------------------------------------------
KIT_COLLECTION = None          # collection holding the game kit; None = the objects carrying LOD_PROP + their children
LOD_PROP = "lod_switch_m"      # custom property on each prop's LOD0 object: [d1, d2] switch distances in metres
LOD_SUFFIXES = ("_LOD1", "_LOD2")
COLLIDER_SUFFIX = "_col"       # child that is the collision hull
COLLIDER_HINT = "-convcolonly"  # Godot import hint: static body + convex shape, mesh not drawn
BAKE_PROCEDURAL = True         # bake Base Color fed by non-image nodes (glTF only carries images / constants)
BAKE_PX = 1024
APPLY_MODIFIERS = True
# ---- END EDIT --------------------------------------------------------------------------------------------------

out, lods_out = sys.argv[sys.argv.index("--") + 1:][:2]
sc = bpy.context.scene
k = sc.unit_settings.scale_length if sc.unit_settings.system != "NONE" else 1.0
if KIT_COLLECTION:
    kit = set(bpy.data.collections[KIT_COLLECTION].all_objects)
    roots = [o for o in kit if o.parent not in kit]
else:
    roots = [o for o in sc.objects if LOD_PROP in o.keys()]
    kit = set(roots)
    for r in roots:
        kit.update(r.children_recursive)
for ob in list(sc.objects):
    if ob not in kit:
        bpy.data.objects.remove(ob)


def needs_bake(m):
    bs = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if m and m.use_nodes else None
    if not bs or not bs.inputs["Base Color"].is_linked:
        return False
    return bs.inputs["Base Color"].links[0].from_node.type != "TEX_IMAGE"


if BAKE_PROCEDURAL:
    sc.render.engine = "CYCLES"
    sc.cycles.device, sc.cycles.samples = "CPU", 8
    done = set()
    for r in sorted(kit, key=lambda o: (o not in roots, o.name)):   # LOD0 first: its UVs define the bake
        if r.type != "MESH":
            continue
        for m in {s.material for s in r.material_slots if needs_bake(s.material)} - done:
            nt = m.node_tree
            img = bpy.data.images.new(m.name + "_baked", BAKE_PX, BAKE_PX)
            tn = nt.nodes.new("ShaderNodeTexImage")
            tn.image = img
            nt.nodes.active = tn
            bpy.ops.object.select_all(action="DESELECT")
            r.select_set(True)
            bpy.context.view_layer.objects.active = r
            bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, margin=8)
            img.pack()
            bs = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
            nt.links.new(tn.outputs["Color"], bs.inputs["Base Color"])
            done.add(m)
            print("BAKED", m.name, "on", r.name)

# world matrices in metres (parents first), meshes evaluated (modifiers applied) and scaled to metres
dg = bpy.context.evaluated_depsgraph_get()
W = {ob: ob.matrix_world.copy() for ob in kit}
S = Matrix.Scale(k, 4)
for ob in kit:
    if ob.type == "MESH":
        if APPLY_MODIFIERS:
            me = bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
            ob.modifiers.clear()
            ob.data = me
        else:
            ob.data = ob.data.copy()
        ob.data.transform(S)
depth = {ob: 0 for ob in kit}
for ob in kit:
    p = ob.parent
    while p is not None:
        depth[ob] += 1
        p = p.parent
for ob in sorted(kit, key=lambda o: depth[o]):
    w = W[ob]
    ob.matrix_world = Matrix.LocRotScale(w.translation * k, w.to_quaternion(), w.to_scale())

lods = {r.name: [float(x) for x in r[LOD_PROP]] for r in roots if LOD_PROP in r.keys()}
for ob in kit:
    if ob.name.endswith(COLLIDER_SUFFIX):
        ob.name = ob.name + COLLIDER_HINT
bpy.ops.export_scene.gltf(filepath=out, export_format="GLB", export_yup=True, export_apply=True, export_cameras=False,
                          export_lights=False, export_animations=False)
json.dump(lods, open(lods_out, "w"), indent=1)
print("EXPORT_OK", out, lods)
