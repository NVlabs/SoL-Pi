---
name: photonics-studio
description: The `studio` MCP server for gdsfactory -> GDS -> KLayout DRC work. It runs your whole build on the host (layout script, GDS, SiEPIC DRC), waits for it, and returns read-back QC of every layout (grid, hierarchy and placements, layers, SiEPIC pins, bend radii, narrowest Si gaps, DRC markers with locations, one picture) in one call. It re-runs the build automatically when inputs or scripts change. It also runs single KLayout batch commands and the SiEPIC DRC deck.
---

# Studio (gdsfactory -> GDS -> KLayout DRC)

The `studio` MCP server is attached to this workspace. It runs on the host and blocks until the chain has finished,
so you never need to poll or sleep while layouts are written and checked.

## Tools

### `chain_start(build="outputs/make.sh")`
1. Links your build script and runs it once as `bash outputs/make.sh` from the workspace root. Your script writes
   the GDS and runs the DRC, however you chain them.
2. Waits for the build to finish.
3. Returns the QC of every `.gds` / `.oas` under `outputs/` (paths starting with `_` are skipped, up to 4 layouts):
   - DBU and vertices off the 1 nm grid;
   - the cell hierarchy: shapes per layer in each cell and the placements in the top cell (cell, position,
     rotation);
   - layers with shape and text counts and bboxes; merged Si polygons;
   - SiEPIC pins: PinRec path centre, direction, width and label;
   - bends: circle fits (centreline radius, width) and the local minimum radius;
   - the narrowest Si-Si gaps with their location;
   - the items of the layout's DRC report (`outputs/**/<stem>.lyrdb`): category, cell and bbox;
   - **one picture**: the whole cell in EBeam layer colours with DRC markers in red, plus a zoom on the first
     marker (or the narrowest gap, or the first bend).

The studio never writes your script; write <code>outputs/make.sh</code> first.

### `look()`
- Returns the same QC now.
- If anything under `inputs/` or a script under `outputs/` changed since the last build (whichever tool changed it),
  the linked build runs again first.

### `siepic_drc(layout, report="", topcell="")`
- Runs the SiEPIC EBeam PDK DRC deck (unmodified, KLayout 0.30.14 batch) on one layout and returns the item count
  per category. Same as `siepic-drc LAYOUT REPORT [TOPCELL]` in the shell.
- The report defaults to `outputs/_try/<stem>.lyrdb`, out of the deliverable paths.

### `klayout(argv)`
- Runs one KLayout 0.30.14 command in batch mode in the workspace root and returns its output. `-b` is added if
  neither `-b` nor `-zz` is given.
- Example: a measuring macro with variables:
  `["-b", "-r", "outputs/_try/measure.rb", "-rd", "gds=outputs/x.gds"]`.

If a `siepic_drc` or `klayout` call changes a chain file, the build and QC follow automatically.

## Notes
- The QC is the same `layqc.py` measurement as in the photonics-layout skill, so the numbers match what you get by
  running `layqc LAYOUT.gds --rdb REPORT.lyrdb` yourself. `layqc --json` and the KLayout Python module are still
  available in the shell for custom checks.
- The full build log of every studio build is kept in `outputs/_studio/`.
- Keep scratch layouts and reports in `outputs/_try/` and out of the deliverable paths.
