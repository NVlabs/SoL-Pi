---
name: studio-ldtk
description: >-
  The `studio` MCP tools for LDtk -> Godot work: one linked, self-rebuilding chain (inputs -> your build -> Godot
  import with the LDtk plugin -> game). Every call returns one sheet image: the main scene rendered by Godot with the
  .ldtk entity rectangles over it, and the world drawn straight from the .ldtk. Fact lines read back from the
  imported game come with it. Use them to build and inspect instead of assembling import/probe/render/check steps by
  hand.
---

# Studio for LDtk + Godot

Tools (MCP server `studio`; each call blocks until the engines finish):

- `chain_start(build="outputs/make.sh")` links your rebuild script and runs it once, then returns the sheet. A
  starter is written only if the file does not exist; it installs `vendor/ldtk-importer` into
  `outputs/game/addons/`, copies the `.ldtk` and its tileset image into `outputs/game/world/` and re-imports.
- `look(view="all"|"game"|"ldtk")` re-runs the build first if any chain file changed since the last build, then
  returns the sheet.
  - Chain files: anything in `inputs/`, `outputs/` files, `outputs/tools/`, and `outputs/game/` except `.godot/` and
    the importer's generated `world/levels`/`world/tilesets`, edited by any tool.
  - `game` = the rendered scene with overlays only; `ldtk` = the .ldtk drawing only.
- `entity(key)` shows one LDtk entity (`Door`, `Coin2`, `Level_1/Coin2` or an iid prefix): its .ldtk px, pivot, size,
  rectangle and centre next to the game node carrying its iid (class, groups, global position, collision shapes,
  draw rank), with an enlarged crop of the render.
- `ray(coords=[x0, y0, x1, y1, ...])` casts physics rays (world pixels) in the settled main scene, with characters
  excluded. It returns the hit point, normal and collider, drawn on the rendered scene with the .ldtk Wall cells
  outlined.

**Sheet facts:**
- the .ldtk content
- `Level_*` node positions
- entity nodes vs LDtk rectangle centres
- solid tiles and where they are placed
- per-level draw order
- the first character body after settling
- render status and stale files

A failed build returns its error lines instead.

**Typical loop:** write <code>outputs/make.sh</code> and your tools, call `chain_start`, then edit and call `look` / `entity` /
`ray` until the sheet and facts show what the task asks for. The same engines and measurements are available as
plain commands (see the ldtkkit skill); Studio only fuses them and re-runs your build for you.
