---
name: sol-studio
description: Blender -> MuJoCo chain studio (MCP tools `chain_start`, `blender`, `mujoco`, `look`; Blender and MuJoCo stay open). One call writes the MJCF exporter template and links it; every Blender edit re-exports and shows the .blend and the MuJoCo scene side by side from the same camera with hand-off facts.
---

# SoL-Studio chain: Blender -> MJCF -> MuJoCo

1. **Start** (first, before building the model or writing the exporter):
   `chain_start(source="outputs/<name>.blend", exporter="outputs/export_mjcf.py", from_file="inputs/<name>.blend")`
   copies `from_file` to `source` if the source does not exist, and writes a generic exporter in blender-mjcf style
   (its `describe()` reads the .blend: mesh objects = parts, Empties with a name prefix = hinge joints about a local
   axis with limits from custom properties, world transforms and the scene unit scale baked into metres, Z up, colours
   from the material Base Color, site Empties, the camera) and `mjcf_writer.py` (writes <code>outputs/mjcf/scene.xml</code> + OBJ
   meshes: one body per part, hinge joints, visual meshes whose mass comes from mesh volume x density, collision hulls
   with CoACD for concave parts, position actuators, floor, light, named camera, keyframes), unless those files exist;
   then links them and returns the first side-by-side view.
2. **Edit**: the exporter's EDIT block (joint prefix / axis / limit properties, density property, sites, camera,
   collision, actuator gains, keyframes) and anything else in the files; the .blend with `blender(code="...")` (bpy in
   ONE resident Blender session on the source).
3. **Sync**: automatic. Every `blender` call that changes the scene saves the .blend, re-runs the exporter and reloads
   MuJoCo; files edited on disk are picked up at the next studio call. No manual export.
4. **Look**: `look(qpos=[{"j1": 0.5, "j2": -0.2}, {}], camera="<name>")` (and every syncing `blender` call) returns ONE
   image, the .blend (Workbench, parts posed by the joint table of `describe()`) above the MuJoCo scene from the camera
   of the same name at 1-4 joint configurations (default home, 25 % and 75 % of every range), plus up to 10 fact lines:
   export status, joints (axes / ranges vs source), actuators and reach, masses, bounding box, collision clearance, FK
   difference, colours, meshes, camera. `mujoco(code="...")` runs Python on the loaded scene (`m`, `d`).
