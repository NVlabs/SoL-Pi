---
name: print-studio
description: The `studio` MCP server for OpenSCAD -> STL -> OrcaSlicer work. It runs your whole build on the host (OpenSCAD renders, slicing for every printer), waits for it, and returns read-back QC of every STL and G-code (mesh facts, G-code header/settings, printed wall loops and hole diameters in the model frame, one sheet) in one call. It re-runs the build automatically when inputs or scripts change. It also runs single OpenSCAD and OrcaSlicer commands.
---

# Studio (OpenSCAD -> OrcaSlicer)

The `studio` MCP server is attached to this workspace. It runs on the host and blocks until the chain has finished,
so you never need to poll or sleep while parts render and slice.

## Tools

### `chain_start(build="outputs/make.sh")`
1. Links your build script and runs it once as `bash outputs/make.sh` from the workspace root. Your script does the
   OpenSCAD renders and the slicing for every printer, however you chain them.
2. Waits for the build to finish.
3. Returns the QC of everything under `outputs/`:
   - **Facts for every STL:** watertight, winding, bodies, bbox, volume, and the section loops at mid-height (area,
     bbox, circle fit).
   - **Facts for every G-code:**
     - generator, printer model, dialect;
     - layer count, layer heights and max Z;
     - extrusion per feature;
     - the CONFIG_BLOCK against `inputs/profiles/<printer>/`, matched by printer model. The normal OrcaSlicer rewrites
       always show up there; anything more is a changed setting.
     - the closed wall loops of two layers in the model frame of the STL with the same stem: centre, path radius,
       printed hole/boss diameter.
   - **One sheet image** of printed layers, coloured by feature.

The studio never writes your script; write <code>outputs/make.sh</code> first.

### `look()`
- Returns the same QC now.
- If anything under `inputs/` or a script under `outputs/` changed since the last build (whichever tool changed it),
  the linked build runs again first.

### `openscad(argv)`
- Runs one OpenSCAD 2021.01 command in the workspace root (BOSL2 available) and returns its output.
- Example: render a test STL with `["-o", "outputs/_try/t.stl", "-D", "bore_d=7.2", "outputs/clip.scad"]`.
- Example: see `echo()` values with `["-o", "outputs/_try/v.echo", "outputs/clip.scad"]`.

### `orca(argv)`
- Runs one OrcaSlicer 2.5.3 command-line call in the workspace root and returns its output.
- Example: slice a test STL with one printer's profile files:
  `["--load-settings", "inputs/profiles/bbl_x1c/machine.json;inputs/profiles/bbl_x1c/process.json",
  "--load-filaments", "inputs/profiles/bbl_x1c/filament.json", "--slice", "0", "--outputdir", "outputs/_try",
  "outputs/_try/t.stl"]`.

If an `openscad` or `orca` call changes a chain file, the build and QC follow automatically.

## Notes
- The QC is the same `gcodeqc.py qc` measurement as in the print-slicing skill, so the numbers match what you get by
  running it yourself. Deeper checks (`gcodeqc layer --probe ...` for wall counts and free widths at a chosen Z) are
  still available in the shell.
- The full build log of every studio build is kept in `outputs/_studio/`.
- Keep scratch renders and slices in `outputs/_try/` and out of the deliverable paths.
