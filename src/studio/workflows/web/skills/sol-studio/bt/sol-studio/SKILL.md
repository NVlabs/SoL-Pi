---
name: sol-studio
description: Blender -> web page chain studio (MCP tools `chain_start`, `blender`, `web`, `look`; Blender and Chromium stay open). One call writes the glTF exporter and a Three.js page template and links them; every Blender edit re-exports and shows the .blend and the page side by side with hand-off facts.
---

# SoL-Studio chain: Blender -> Three.js

1. **Start** (first, before building the model or the page):
   `chain_start(source="outputs/<name>.blend", exporter="outputs/<script>.py", target="outputs/<dir>/index.html", asset="outputs/<dir>/<model>.glb", from_file="inputs/<name>.blend")`
   copies `from_file` to `source` if the source does not exist, and writes a generic exporter (glTF binary: all
   objects except lights, with cameras, materials and the animation sampled per frame in SCENE mode on one time base, +Y up) and a
   page template (`index.html` + `viewer.js`: loads the asset, camera presets taken from the file, `window.cameraNames`,
   `window.renderAt(t, camera)`), unless those files exist; then links them and returns the first side-by-side view.
2. **Edit**: the page's EDIT block in `viewer.js` (canvas size, background, loop or hold, lights) and anything else
   in the files; the .blend with `blender(code="...")` (bpy in ONE resident Blender session on the source).
3. **Sync**: automatic. Every `blender` call that changes the scene saves the .blend, re-runs the exporter and
   reloads the page; files edited on disk are picked up at the next call. No manual export, server or reload.
4. **Look**: `look(camera="<name>", times=[0, 1.5], size=[800, 500])` (and every syncing `blender` call) returns ONE
   image, the .blend (Eevee, t s = frame 1 + 24 t) above the page's `renderAt(t, camera)` canvas, plus up to 10 fact
   lines: export status, objects, cameras, size, motion timing, textures seen on each side, page errors.
   `web(path, js="...")` evaluates in the page or takes a screenshot.
