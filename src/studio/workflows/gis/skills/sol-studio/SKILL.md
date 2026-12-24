---
name: sol-studio
description: QGIS project -> build script -> MapLibre 3D page chain studio (MCP tools `chain_start`, `qgis`, `map`, `look`; QGIS and a Chromium page stay open). One call links your build script; every change of the inputs or the build files rebuilds the page and shows the QGIS project and the page side by side from the same views, with hand-off facts.
---

# SoL-Studio chain: QGIS project -> outputs/make.sh -> MapLibre page (outputs/web/)

1. **Start**: `chain_start(build="outputs/make.sh")` links the chain: the QGIS project and data in `inputs/` -> your
   build step (`bash outputs/make.sh`, run from the workspace root, as the office will run it) -> <code>outputs/web/index.html</code>.
   Where <code>outputs/make.sh</code> / <code>outputs/build.py</code> do not exist yet it writes a minimal skeleton (it never overwrites).
   It builds once and returns the first sheet.
2. **Edit** the build script(s) with any tool. `qgis(code="...")` runs PyQGIS in ONE resident QGIS session: `project`
   is the workspace's project (re-read when the .qgz changes), `qgis.core` is imported, plus `sip` and `qgis._3d as q3`
   with the 3D types registered (`layer.renderer3D()` works). Variables persist between calls.
3. **Sync**: automatic. After any studio call, if a file in `inputs/` or in `outputs/` outside `outputs/web/` changed
   (edited through the studio or with other tools), the studio runs `bash outputs/make.sh` and returns the new sheet.
   No separate build or capture step; a failing build returns the last lines of its output.
4. **Look**: `look()` (and every syncing call) returns ONE image plus up to 10 fact lines. Row 1: the QGIS project
   rendered by QGIS | your page, same top-down box (terrain off). Row 2: your page at the <code>inputs/view.json</code> camera
   (terrain on). Facts: page load / offline requests / page errors, tiles found, feature ids in tiles vs the project,
   initial camera vs view.json, terrain and extrusions in 3D, extrusion heights vs the project's 3D renderer, extrusion
   bases vs terrain, terrain height vs dem.tif, fill and line colours vs QGIS.
5. `map(js="...")` evaluates JavaScript in your page (`map` = `window.map`; an expression, or a body with `return`;
   `await` allowed), e.g. `map.getStyle().layers.map(l => l.id)` or `map.queryTerrainElevation([lon, lat])`.
