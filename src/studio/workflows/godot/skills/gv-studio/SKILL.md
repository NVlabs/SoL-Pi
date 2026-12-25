---
name: gv-studio
description: Heavy Blender kit -> glTF -> Godot chain studio (MCP tools `chain_start`, `blender`, `look`; the .blend stays open in one warm Blender, Godot stays resident). One call scaffolds the build and links it; every change of the build files re-runs your build, re-imports into Godot and shows the .blend and the Godot capture side by side from the review cameras with hand-off facts.
---

# GV-Studio chain: .blend -> glTF -> Godot

1. **Start** (first, before writing any build file):
   `chain_start(source="inputs/kit.blend", build="outputs/make.sh", game="outputs/game", preview="inputs/game/preview.tscn")`
   writes what is missing (never overwrites): <code>outputs/make.sh</code> (copies `inputs/game` into the game folder and runs
   `blender -b <source> --python outputs/export_kit.py`), a generic <code>outputs/export_kit.py</code> (EDIT block: kit
   conventions; keeps only the objects carrying `lod_switch_m` + their children, bakes procedural base colours,
   applies modifiers, converts the scene unit scale to metres, tags `<P>_col` hulls `-convcolonly`, writes
   `kit_lods.json`), and in the game folder `kit_import.gd` (post-import: LOD visibility ranges from `kit_lods.json`),
   `kit.glb.import` (pinned to that script) and `kit.tscn`. It opens the source ONCE in a warm Blender (the heavy
   scene stays loaded: no 10+ s reopen per question), runs the build, imports into a resident Godot and returns the
   build contract plus the first sheet.
2. **Edit** the build with your usual tools: the EDIT block and anything else in `export_kit.py`, `make.sh`,
   `kit_import.gd`, the `.import` file, `kit.tscn`. Inspect the .blend with `blender(code="...")` (bpy in the warm
   session: objects, modifiers, materials, node trees, custom properties, units). The inputs are read-only and the
   build always reads the file on disk.
3. **Sync**: automatic. Every studio call first checks the source and every build file; if one changed it runs
   `bash outputs/make.sh` exactly as the user will, re-imports the game into the resident Godot and captures it. No
   manual `make.sh`, `godot --import` or screenshot scripts are needed.
4. **Look**: `look()` (and every syncing call) returns ONE image: top row the .blend as authored (EEVEE, each prop at
   the LOD its `lod_switch_m` band picks for that camera, under the preview's sun), bottom row the Godot capture of
   `preview.tscn`, same cameras, plus up to 10 fact lines: build status + import warnings, then per prop placement,
   drawn LOD meshes / triangles / visibility ranges vs `lod_switch_m`, collider body / shape, size vs source,
   roughness / metalness / albedo texture / normal map / emission vs source (`-- ok` or `-- MISMATCH: ...`), and
   anything else that ended up in the kit. View the image itself, not only the fact lines: the two rows are the
   acceptance check. Fix every MISMATCH, then finish when the two rows agree.
