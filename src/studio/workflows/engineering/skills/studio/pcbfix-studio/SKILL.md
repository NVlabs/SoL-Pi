---
name: pcbfix-studio
description: The `studio` MCP server for KiCad -> STEP -> build123d fixture work. It runs your whole build on the host (kicad-cli exports, cradle model), waits for it, and returns the read-back QC of the cradle against the board assembly (interference and clearance per part, connector keep-outs, pogo channels, locating pins, seat and walls, one sheet) in one call. It re-runs the build automatically when inputs or scripts change. It also runs single kicad-cli commands.
---

# Studio (KiCad -> STEP -> build123d fixture)

The `studio` MCP server is attached to this workspace. It runs on the host and blocks until the chain has finished,
so you never need to poll or sleep while KiCad exports and OpenCascade booleans run.

## Tools

### `chain_start(build="outputs/make.sh")`
1. Links your build script and runs it once as `bash outputs/make.sh` from the workspace root.
2. Waits for it to finish.
3. Returns the QC of <code>outputs/cradle.step</code>, measured against <code>outputs/board.step</code> and the IPC-D-356 pads of the board
   named in <code>inputs/cradle.json</code>:
   - solids, validity and volume;
   - board-body overlap;
   - per part: overlap and minimum distance (closest first);
   - connector keep-out overlaps;
   - per pogo pad: whether the channel is through, the bore centre offset and diameter, and the wall material;
   - pins per mounting hole;
   - seat support per quadrant and pocket wall length per side;
   - one sheet image (plan sections at the seat and at the rim, and a side section through the first pogo column).

The studio never writes your script; write <code>outputs/make.sh</code> first.

### `look()`
- Returns the same QC now.
- If anything under `inputs/` or a script under `outputs/` changed since the last build, the linked build runs again
  first.

### `kicad(argv)`
- Runs one `kicad-cli` 9.0.9 command in the workspace root and returns its output.
- Examples:
  - `["version"]`
  - `["pcb", "export", "step", "--subst-models", "-f", "-o", "outputs/_try/board.step", "inputs/board/X.kicad_pcb"]`
  - `["pcb", "export", "ipcd356", "-o", "outputs/_try/board.d356", "inputs/board/X.kicad_pcb"]`

If a `kicad` call changes a chain file, the build and QC follow automatically.

## Notes
- The QC is the same `fixqc qc` measurement as in the pcb-fixture skill, so the numbers match what you get by running
  it yourself.
- The full build log of every studio build is kept in `outputs/_studio/`.
- Keep scratch exports in `outputs/_try/`, out of the deliverable paths.
