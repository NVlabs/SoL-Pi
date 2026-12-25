---
name: sol-studio
description: Aseprite -> web game chain studio (MCP tools `chain_start`, `aseprite`, `web`, `look`; Chromium stays open). One call writes the atlas export script and a p5.js sprite-player template and links them; every Aseprite edit re-exports and shows the sprite frames and the game side by side with hand-off facts.
---

# SoL-Studio chain: Aseprite -> p5.js

1. **Start** (first, before drawing or writing the game):
   `chain_start(source="outputs/<name>.aseprite", exporter="outputs/<script>.sh", target="outputs/<dir>/index.html", asset="outputs/<dir>/<atlas>.png", from_file="inputs/<path>/<name>.aseprite")`
   copies `from_file` to `source` if the source does not exist, and writes a generic export script (Aseprite CLI:
   all visible layers, frames left to right in frame order, JSON array with frame rectangles, trim offsets, durations,
   tags) and a page template (`index.html` + `sketch.js`: frames in order, each for its own duration, looping, trim
   offsets honoured, nearest-neighbour scale, `window.renderAt(t)`), unless those files exist; then links them and
   returns the first side-by-side view.
2. **Edit**: the page's EDIT block in `sketch.js` (canvas size, scale, background, sprite anchor) and anything else
   in the files; the sprite with `aseprite(script="<lua>")` (Lua on the source, `app.activeSprite`).
3. **Sync**: automatic. Every `aseprite` script that changes the sprite saves it, re-runs the export script and
   reloads the page; files edited on disk are picked up at the next call. No manual export, server or reload.
4. **Look**: `look(times=[0.1, 0.3], crop=[x, y, w, h], scale=4, background="#RRGGBB")` (and every `aseprite` call)
   returns ONE image, the sprite frames Aseprite shows at those times above the page's `renderAt(t)` canvas
   (optionally a cropped region, enlarged), plus up to 10 fact lines: export status, frames and durations, tags,
   size, frame shown at each time, layers seen on each side, page errors. `web(path, js="...")` evaluates in the
   page or takes a screenshot.
