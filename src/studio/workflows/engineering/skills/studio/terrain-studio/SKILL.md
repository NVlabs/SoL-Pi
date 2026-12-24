---
name: terrain-studio
description: The `studio` MCP server for GDAL -> Blender terrain work. It runs your whole build on the host (mosaic, Blender render, georeference), waits for it, and returns relief QC (sheet + facts) in one call. It re-runs the build automatically when inputs or scripts change. It also runs Blender snippets and GDAL tools.
---

# Studio (GDAL -> Blender terrain)

The `studio` MCP server is attached to this workspace. It runs on the host and blocks until the chain has finished,
so you never need to poll or sleep while Blender renders.

## Tools

### `chain_start(build="outputs/make.sh")`
1. Links your build script and runs it once as `bash outputs/make.sh` from the workspace root. Your script does the
   GDAL mosaic, the Blender render and the georeferencing, however you chain them.
2. Waits for the build to finish.
3. Returns QC of <code>outputs/dem_mosaic.tif</code> and <code>outputs/relief.tif</code>:
   - **Facts:**
     - grid: CRS, pixel size, origin alignment, size, valid fraction, height range;
     - relief: type, same grid as the mosaic, zero outside the data;
     - correlation and gain against a Lambert model from your mosaic, plus the scores of the wrong-model controls
       (sun from the opposite side, N/S flip, cos(lat)-scaled x-slopes, exaggeration 1);
     - ray-marched cast-shadow pixels and how dark they are in your render.
   - **One sheet image:** relief | Lambert model | shadow mask.
   - **Perspective view tasks** (<code>inputs/view.json</code> present) instead get:
     - DEM grid facts for `dem_before.tif` / `dem_after.tif` and what changed between them;
     - the camera derived from `view.json` (map position, ground height, meridian convergence, grid heading, focal
       length in px);
     - for each view, the rendered skyline against the skyline ray-marched from your DEMs (row error, best
       horizontal shift) and the alpha above the skyline;
     - the shading of the before view against the spec sun and the opposite sun, and its cast shadows;
     - whether the cut shows on the skyline;
     - a sheet with both renders, the model skylines in red and your rendered skylines in green.

The studio never writes your script; write <code>outputs/make.sh</code> first.

### `look()`
- Returns the same QC now.
- If anything under `inputs/` or a script under `outputs/` changed since the last build (whichever tool changed it),
  the linked build runs again first.

### `blender(code, blend=None)`
- Runs bpy code in background Blender 4.5 (factory scene, or a workspace `.blend`) and returns what it printed.
- Blender's Python has numpy but not GDAL.
- Use it to try mesh building, the sun orientation and camera framing, or a small test render.

### `gdal(argv)`
- Runs one GDAL/PROJ command-line tool in the workspace root and returns its output, e.g.
  `["gdalinfo", "-stats", "inputs/tiles/tile_east.tif"]` or
  `["gdallocationinfo", "-valonly", "-wgs84", "outputs/dem_mosaic.tif", "9.52", "47.14"]`.

If a `blender` or `gdal` call changes a chain file, the build and QC follow automatically.

## Notes
- The QC is the same `reliefqc.py` measurement as in the terrain-relief skill, so the numbers match what you get by
  running it yourself.
- The full build log of every studio build is kept in `outputs/_studio/`.
