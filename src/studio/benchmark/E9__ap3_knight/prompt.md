# Knight sword slash — add the plume in Aseprite and make the game play the artist's animation exactly

Our artist animates the knight in Aseprite: `inputs/art/knight.aseprite` (32 × 32, layers `shadow`, `body`, `sword` bottom to top,
6 frames with their own durations, tag `slash`). The game in `inputs/game/` (a p5.js sketch and a sprite atlas
exported from an older version months ago) does not play it as drawn: in the game the knight slides and jitters,
plays some poses out of order and out of step, faces the wrong way and looks blurry. Fix the pipeline.

## 1. Aseprite

Save `outputs/knight.aseprite`: the artist's file plus one new layer named `plume` on top of the others: a blue plume on top of the helmet that sways with the knight.
Draw it only in `#3A86FF`, at least 5 px in every frame, within rows 0–8 of the 32 × 32 canvas,
following the motion believably. Keep the artist's layers, frames, durations and tag exactly as they are.

Write `outputs/export_atlas.sh`: `sh outputs/export_atlas.sh` (re)exports `outputs/game/atlas.png` and
`outputs/game/atlas.json` from `outputs/knight.aseprite` with the Aseprite command line (Aseprite's JSON data: frame
rectangles, trim offsets, durations). The artist will keep re-drawing and re-timing in Aseprite and re-run the
script; the game must follow the new export without code changes.

## 2. Game (p5.js)

`outputs/game/index.html` (+ your `.js`) is opened from a local web server whose root is this workspace folder
(so `inputs/` is at `/inputs/...`) in a headless Chromium, no network. p5.js 1.7.0 is at
`/inputs/vendor/p5/p5.min.js`.

- One canvas of 480 × 270 px (pixel density 1): sky `#9BD4E4` above y = 220, ground `#5C8A3A` from y = 220 down.
- The knight is the frame of the .aseprite (all its visible layers) drawn at exactly 3×, pixels crisp (every sprite
  pixel a 3 × 3 block, nearest neighbour). The 32 × 32 sprite canvas (96 × 96 on screen) stands with its bottom
  edge on the ground line (y = 220) and is centred horizontally on x(t) = 240 px (the knight stands on the spot). Transparent sprite pixels show
  the sky, semi-transparent ones blend with it. Nothing else is drawn.
- Timing: at time t seconds the game shows the frame that the .aseprite shows at t — the frames in order, each for
  its own duration, looping.
- Test hook: `window.renderAt(t)` draws the scene for time t seconds synchronously (the page may also animate in
  real time when it is not called).

## Deliverables (`outputs/`)
| path | content |
|---|---|
| `outputs/knight.aseprite` | the artist's sprite with your `plume` layer (editable source) |
| `outputs/export_atlas.sh` | re-exports the game atlas from the .aseprite |
| `outputs/game/index.html` (+ `.js`), `outputs/game/atlas.png`, `outputs/game/atlas.json` | the game and the atlas exported from your .aseprite |

Aseprite 1.3 (`aseprite`, command line and Lua scripting), Node.js with playwright and a headless Chromium, and
Python 3 with Pillow and numpy are available offline. Do not modify files under `inputs/`.

Before you finish, look at rendered frames of the game page next to the matching Aseprite frames at a few times, and check that they agree.
When a listed workflow tool can perform the linked steps and provide the required checks, prefer it. If none fits, prefer an equivalent listed command when available. Otherwise use native operations.
