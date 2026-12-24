---
name: studio-film
description: Create or revise procedural Canvas or Three.js video with stereo music when SoLStudio w10-code is attached. Use the Blender W10 workflow for .blend projects.
---

# Studio film

Own the composition, lighting, motion, camera and score. Match the brief's timing and output specs. Studio supplies the browser, encoder, synchronization and delivery checks.

- Put positive integers `width`, `height`, `fps`, `frames`, `rate` in <code>inputs/timeline.json</code>. Use even dimensions and 44100 or 48000 Hz. Duration × rate must be integral. Add shared cues here.
- In <code>outputs/scene.mjs</code>, default-export a function of `(canvas, timeline)` returning a painter `(seconds, frameIndex) => ...`. Draw the requested frame by absolute time. Canvas dimensions are already set. For WebGL use `import * as THREE from "three"`. Generate assets in memory. Only the scene and Three.js modules are served.
- In <code>outputs/score.py</code>, define `score(t, timeline)`. Given a NumPy vector of sample times in seconds, return a finite array of shape `(len(t), 2)` with headroom below full scale.

Call `preview()` to review framing before scoring. Call `deliver()` to render and check <code>outputs/film/final.mp4</code>. Inspect the sheet and address any warnings. An audio-only change normally returns measurements alone.

For a level change, call `deliver(gain_db=-6)` directly to set an **absolute** −6 dB relative to the score. It persists the setting in <code>inputs/level.json</code>. For a relative edit use the last reported gain as the starting point. Use `deliver(fresh=true)` for an explicit clean rebuild.
