---
name: studio-game
description: >-
  The `studio` MCP tools for sprite/level -> Godot 2D game work: one linked, self-rebuilding chain (inputs -> your
  build -> LibreSprite / Godot import -> game) that answers every call with one sheet image (the main scene rendered
  by Godot, each animation's frames next to the .ase frames) plus fact lines read back from the running game. Use them
  to build and inspect instead of assembling export/import/render/check steps by hand.
---

# Studio for LibreSprite / LDtk + Godot

Tools (MCP server `studio`; each call blocks until the engines finish):

- `chain_start(build="outputs/make.sh")` — links your rebuild script (writes a starter only if the file does not
  exist: it exports every `inputs/*.ase` with LibreSprite into `outputs/game/art/` and re-imports `outputs/game/`),
  runs it once and returns the sheet.
- `look(view="all"|"game"|"frames")` — if any chain file changed since the last build (anything in `inputs/`,
  `outputs/` files, `outputs/tools/`, `outputs/game/` except `.godot/`, edited by any tool), the build re-runs first;
  then the sheet. `game` = rendered scene only, `frames` = animation strips only.
- `frames(anim)` — one animation enlarged: each Godot frame next to the .ase frame, ms, AtlasTexture region/margin,
  identical or how many pixels differ.
- `ray(coords=[x0, y0, x1, y1, ...])` — physics rays (world pixels) cast in the settled main scene: hit point, normal,
  collider, drawn on the rendered scene.

The sheet facts: main scene, per animation frame count / ms / loop / pixels identical to the .ase tag, bodies after
physics settles (supported, floor below, where sprite feet are drawn), TileMapLayers (z order, cells, collision),
render status and stale files. A failed build returns its error lines instead.

Typical loop: write <code>outputs/make.sh</code> + your tools, `chain_start`, then edit and `look` / `frames` / `ray` until the
sheet and facts show what the task asks for. The same engines and measurements are available as plain commands (see
the gamekit skill); Studio only fuses them and re-runs your build for you.
