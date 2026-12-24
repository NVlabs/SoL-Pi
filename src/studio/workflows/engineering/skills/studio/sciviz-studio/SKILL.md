---
name: sciviz-studio
description: The `studio` MCP server for ParaView -> Blender figure work. It runs your whole build on the host (ParaView extraction, Blender render, colour bar), waits for it, and returns figure QC (sheet + facts) in one call. It re-runs the build automatically when inputs or scripts change. It also runs Blender and pvpython snippets.
---

# Studio (ParaView -> Blender figures)

The `studio` MCP server is attached to this workspace. It runs on the host and blocks until the chain has finished,
so you never need to poll or sleep while ParaView or Blender work.

## Tools

### `chain_start(build="outputs/make.sh")`
1. Links your build script and runs it once as `bash outputs/make.sh` from the workspace root. Your script does the
   ParaView extraction, the Blender renders and the colour bar, however you chain them.
2. Waits for the build to finish.
3. Returns QC of every output named in <code>inputs/spec.json</code>:
   - **Surfaces:**
     - points, triangles, area, bbox, point arrays;
     - the field value at your surface points against the iso value (median/p99 error);
     - your colour array against the field sampled at your points; for time series, the error at every time step and
       the best-matching step.
   - **Views:**
     - size, mode, bit depth;
     - silhouette IoU against a model image rasterised from YOUR surface through the spec camera, and opaque pixels
       on the image border;
     - median/p95 colour error in DN against the spec colour mapping, the errors of wrong-pipeline models (sRGB values
       used as linear, decoded twice, data-driven range), and the closest model.
   - **Colour bar:** the line best matching the table (orientation, coverage, which end is low).
   - **One sheet image:** yours | model | |diff| for each view.

The studio never writes your script; write <code>outputs/make.sh</code> first.

### `look()`
- Returns the same QC now.
- If anything under `inputs/` or a script under `outputs/` changed since the last build (whichever tool changed it),
  the linked build runs again first.

### `blender(code, blend=None)`
- Runs bpy code in background Blender 4.5 (factory scene, or a workspace `.blend`) and returns what it printed.
- Blender's Python has numpy but not VTK or ParaView.
- Use it to try mesh building, colour attributes, the view transform, camera matrices and field of view, or a small
  test render.

### `pvpython(code)`
- Runs Python in ParaView 5.13's `pvpython` in the workspace root and returns what it printed.
- Available: `paraview.simple`, `vtkmodules`, numpy, scipy, matplotlib.
- Use it to inspect arrays, ranges and time steps, try a filter, or check a written `.vtp`.

If a `blender` or `pvpython` call changes a chain file, the build and QC follow automatically.

## Notes
- The QC is the same `vizqc.py` measurement as in the sciviz-figures skill, so the numbers match what you get by
  running it yourself.
- The full build log of every studio build is kept in `outputs/_studio/`.
