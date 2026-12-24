# Toolbox — logo decal in Blender, and a web viewer that matches it

Our product team keeps the toolbox in Blender (`inputs/toolbox.blend`: the parts, the authored animation of the two lid halves opening, and
the camera presets `Cam_Front`, `Cam_Side`, `Cam_Hero`). Blender units are metres, +Z up, 24 fps; **time t seconds = Blender frame 1 + 24 t**
(the animation runs from t = 0 to t = 2.5 s and then holds its last pose).

## 1. Blender: add the brand logo

Save the product as `outputs/toolbox.blend` with our logo `inputs/logo.png` applied as a decal on the outer (top) face of `Lid_R` (local +Z), upright when the closed toolbox is seen from the front (top edge of the logo towards the back of the box). The logo must read
correctly (not mirrored, not upside down) seen from outside, be roughly centred on that face, and be **30–55 % of
the face's width** wide (keep its square aspect). It must not show on the inside. Keep everything else as authored:
the parts, their names and parenting, every keyframe of the animation, and the cameras.

Also write `outputs/export_viewer.py`, the script we will use to re-export the web asset whenever the artists change
the .blend (they adjust the animation and add or adjust camera presets): `blender -b outputs/toolbox.blend --python
outputs/export_viewer.py` must (re)write `outputs/viewer/product.glb` (resolve paths relative to the .blend, e.g.
`bpy.path.abspath("//")`), including the cameras and the animation.

## 2. Web viewer (Three.js)

`outputs/viewer/index.html` (+ your `.js`) is opened from a local web server whose root is this workspace folder
(so `inputs/` is at `/inputs/...`), in a headless Chromium, no network. Three.js r187 is in `inputs/vendor/three/`
(`build/three.module.js`, `examples/jsm/loaders/GLTFLoader.js` and the utilities it imports; those modules import the
bare specifier `three`, use an import map). The viewer:

- loads `product.glb` (relative to the page) and shows the product exactly as the .blend does: the same geometry,
  the same motion at the same times, the logo on the same side;
- has one `<canvas>` of **800 × 500** px (pixel ratio 1) and a flat background colour `#DCE0D2` (nothing else in the
  view: no floor, grid, helpers or backdrop);
- is lit for the web: **light it so the product and its decal read clearly from every preset at every time** (the
  product stands out from the background and the logo stays visible whenever its face is turned towards the camera);
- offers **every camera of the .blend as a preset under the same name** — the art team adds and adjusts presets in
  Blender, so the viewer must take them (names, placement, lens) from the exported file — and frames each preset as
  Blender renders that camera at 800 × 500;
- test hooks: `window.cameraNames` (array of preset names) and `window.renderAt(t, camera)`, which draws the frame
  for time t seconds from that preset synchronously (it may also play in real time when not called).

## Deliverables (`outputs/`)
| path | content |
|---|---|
| `outputs/toolbox.blend` | the product with the logo decal (editable source) |
| `outputs/export_viewer.py` | Blender script that re-exports `outputs/viewer/product.glb` from the .blend |
| `outputs/viewer/index.html` (+ `.js`), `outputs/viewer/product.glb` | the web viewer and the asset exported from your .blend |

Blender 4.5 (`blender`), Node.js with playwright and a headless Chromium, and Python 3 with Pillow and numpy are
available offline. Do not modify files under `inputs/`.

Skills for this task: `blender-notes` (supplied separately), `threejs-notes` (supplied separately). Read them before you start.
