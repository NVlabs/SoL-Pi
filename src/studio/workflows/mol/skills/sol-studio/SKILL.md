---
name: sol-studio
description: PyMOL design -> Blender + Molecular Nodes chain studio (MCP tools `chain_start`, `blender`, `pymol`, `look`; PyMOL and Blender stay open). One call links your build script and the design; every edit re-runs the build and shows each PyMOL view next to the Blender camera of the same name, with hand-off facts.
---

# SoL-Studio chain: PyMOL design -> Molecular Nodes -> Cycles

1. **Start**: `chain_start(make="outputs/make.sh", design="inputs/design.pml")` links the build script (run as
   `bash outputs/make.sh inputs/design.pml outputs` from the workspace root) and the design. It writes
   <code>outputs/pml_dump.py</code> unless that file exists: a generic dump (`pymol -cq outputs/pml_dump.py -- <design.pml>
   <out.json>`) of every atom as the design leaves it (chain, residue, name, element, xyz in Angstrom, PyMOL colour as
   RGB, shown representations), the stored views (`get_view` matrices), field of view, transparency, background, plus a
   PDB of those atoms. It then runs the build once (if the script exists) and returns the first side-by-side view.
2. **Edit**: your build script and anything it calls, in any way you like. `blender(code="...")` runs bpy (with
   `import molecularnodes as mn`) in ONE resident Blender session holding the last <code>outputs/figure.blend</code>;
   `pymol(code="...")` runs Python with `cmd` in ONE resident PyMOL session with the design loaded.
3. **Sync**: automatic. When the build script, a script under `outputs/` or the design changed on disk, the next studio
   call re-runs the build exactly as above (engine logs stripped; on failure the last error lines come back).
4. **Look**: `look()` (and every syncing call) returns ONE image, per stored view the PyMOL ray image (left) next to
   `outputs/<view>.png`, or a quick Cycles preview from the camera of that name when the PNG is missing (right), plus up
   to 10 fact lines: build status, atoms Molecular Nodes vs design, bounding-box offset, render settings (engine,
   device, size, samples, AO, world colour), design settings, and per view the camera, how well the projected atoms
   overlap PyMOL's, chain-centre offsets in pixels and colour areas PyMOL vs Blender.
