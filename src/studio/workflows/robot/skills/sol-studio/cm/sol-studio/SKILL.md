---
name: sol-studio
description: CAD script -> MuJoCo chain studio (MCP tools `chain_start`, `cad`, `mujoco`, `look`; the CAD session and MuJoCo stay open). One call writes the MJCF exporter template and links it; every CAD edit re-exports and shows the CAD model and the MuJoCo scene side by side from the same camera with hand-off facts.
---

# SoL-Studio chain: CAD script (build123d) -> MJCF -> MuJoCo

1. **Start** (first, before editing the CAD script or writing the exporter):
   `chain_start(source="outputs/cad/<name>.py", exporter="outputs/export_mjcf.py", from_file="inputs/<start>.py")`
   copies `from_file` to `source` if the source does not exist, and writes a generic exporter (its `describe()` turns
   the CAD script into a model: parts tessellated in metres, joints with origin / axis / range in radians, densities,
   colours, sites, camera) and `mjcf_writer.py` (writes <code>outputs/mjcf/scene.xml</code> + meshes: one body per part, hinge
   joints, visual meshes whose mass comes from mesh volume x density, collision hulls with CoACD for concave parts,
   position actuators, floor, light, named camera, keyframes), unless those files exist; then links them and returns
   the first side-by-side view.
2. **Edit**: the CAD script, and the exporter's EDIT block (how your CAD script states parts, units, joints,
   densities, colours, sites, camera, actuator gains); anything else in the files. `cad(code="...")` runs Python in
   ONE resident CAD session (build123d loaded): try geometry there, or write the files from it.
3. **Sync**: automatic. Every studio call after which the CAD script, the exporter or `mjcf_writer.py` changed re-runs
   the exporter and reloads MuJoCo; files edited with other tools are picked up at the next studio call. No manual
   export.
4. **Look**: `look(qpos=[{"j1": 0.5, "j2": -0.2}, {}])` (and every syncing call) returns ONE image, the CAD parts
   (through `describe()`, posed by its joint table) above the MuJoCo scene from the camera of the same name at 1-4
   joint configurations (default home, 25 % and 75 % of every range), plus up to 10 fact lines: export status, joints
   (axes / ranges vs source), actuators and reach, masses, bounding box, collision clearance, FK difference, colours,
   meshes, camera. `mujoco(code="...")` runs Python on the loaded scene (`m`, `d`).
