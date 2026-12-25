---
name: sol-studio
description: KiCad board -> STEP -> build123d enclosure with the `studio` MCP tools (chain_start, cad, look). The build runs by itself after each edit and comes back as one sheet (the board as KiCad exported it next to the case with the board in it, same cameras) plus a few fact lines.
---

# sol-studio: KiCad -> STEP -> build123d case

The `studio` tools keep a CAD session (build123d) and a renderer running for this workspace and link your build to
them.

| tool | what it does |
|---|---|
| `chain_start(build="outputs/make.sh", source="outputs/enclosure.py")` | Writes a starting `make.sh` (kicad-cli STEP export, then `python3 <source>`) and a starting case script if these files are missing. It never overwrites your files. Then it runs `bash <build>` and returns the sheet. |
| `cad(code)` | Python in one persistent build123d session (`from build123d import *`, `np`). After a build, `board`, `parts`, `base` and `lid` are the current STEP contents, for measuring (`.bounding_box()`, `&`, `.volume`, `.distance_to`). |
| `look(section=None)` | The sheet now. `section="y=-95.5"` / `"x=150"` / `"z=1.2"` sets the cut of the last column (STEP coordinates). |

After `chain_start`, an edit to the build script, the source or any other `.py` / `.sh` / `.json` under `outputs/`
(outside `outputs/build/`), made with any tool, re-runs your build at the next studio call. That call returns the new
sheet:
- **top row:** `board.step` as KiCad exported it;
- **bottom row:** `enclosure_base` + `enclosure_lid` with the board in place;
- **columns:** iso, top, -y, +x, -x and a section, with the same cameras in both rows.

The fact lines give:
- the build's return code and time (only the error lines if it failed);
- board, base and lid extents;
- the approximate minimum clearance from the populated board to the case, and where it is;
- the interference volume, the base/lid overlap, and what sticks out of the case box.

## Notes for this chain

- KiCad's STEP frame is x = pcb x, y = -pcb y, z = 0 at the board's bottom face. Keep it, so that the parts open
  assembled.
- `kicad-cli pcb export step --subst-models -f -o outputs/board.step <board>.kicad_pcb` exports the board with its 3D
  models (about 10-40 s). The board is the solid with the largest xy area; the rest are the parts.
- Size openings from the part's own geometry in `board.step` (for example the front slice of a connector), not from
  numbers read off one export. Then they follow the board when it changes.
- The review sheet in <code>outputs/review.png</code> is your own build step. The studio sheet is for looking while you work.
