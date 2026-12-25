---
name: sol-studio
description: IFC -> web viewer chain studio (MCP tools `chain_start`, `python`, `look`; an ifcopenshell session and a headless browser stay open). Links your build script; every change rebuilds and shows the IFC and your page side by side from the same camera with hand-off facts.
---

# SoL-Studio chain: building.json -> build script -> IFC + web page

1. **Start**: `chain_start(build="outputs/make.sh")` links the chain; the script can still be missing (then the next
   studio call after it appears builds). It runs the script the way the user does (`sh outputs/make.sh` from the
   workspace root), opens `outputs/site/` in a resident headless browser and returns a side-by-side view.
2. **Edit**: your build files with any tool, or Python in the studio: `python(code="...")` runs in ONE resident
   session with ifcopenshell (api, geom, util.element) and numpy loaded; `ifc` is the current
   <code>outputs/site/model.ifc</code>, reopened when it changes. Variables persist between calls.
3. **Sync**: automatic. When a file under `inputs/` or `outputs/` (outside `outputs/site/`) has changed, the next
   studio call re-runs the build script and reloads the page. Build output is not shown, only the tail of a failed
   build.
4. **Look**: `look(storey="First Floor")` (and every syncing call) returns ONE image: left `model.ifc` drawn straight
   from the IFC (ifcopenshell geometry, flat `view.json` palette, hidden classes left out), right your `index.html`
   screenshot, both from the `view.json` camera; top row the whole model, bottom row one storey (`?storey=`). Plus up
   to 10 fact lines: build result, IFC schema / unit / counts vs `building.json`, window-opening and space relations,
   page errors, `AEC_VIEW` counts / map / storey boxes vs the IFC, pixel overlap IFC vs page and palette colours on
   screen.
