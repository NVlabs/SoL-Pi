---
name: video-studio
description: The `studio` MCP server for Blender -> FFmpeg deliveries. It runs your whole build on the host, waits for the render and encode, and returns decoded QC (contact sheet + facts) of the delivered video in one call. It re-runs the build automatically when inputs or scripts change.
---

# Studio (Blender Cycles -> FFmpeg)

The `studio` MCP server is attached to this workspace. It runs on the host and blocks until the chain has finished,
so you never need to poll or sleep while a render runs.

- `chain_start(build="outputs/make.sh")`
  1. Links your build script and runs it once as `bash outputs/make.sh` from the workspace root. Your script does
     the Cycles render and the FFmpeg encode, however you chain them.
  2. Waits for the build to finish.
  3. Returns QC of the newest video in `outputs/`: one contact sheet image plus fact lines.

  The facts cover the codec, profile and pix_fmt, the colour tags and range, the counted frames and their duration,
  the audio and the cue table read back from the file. They also give the cuts and flash frames, the chart Delta E
  (when <code>inputs/chart.json</code> exists) and the audio offset/drift against <code>inputs/narration.wav</code>, <code>inputs/music.wav</code>
  or <code>inputs/master_v1.mp4</code>.

  The studio never writes your script; write <code>outputs/make.sh</code> first.
- `look(media=None, times=None)`
  - Returns the same QC now.
  - If anything under `inputs/` or a script under `outputs/` changed since the last build (whichever tool changed
    it), the linked build runs again first.
  - `times="1.96,2.0,7.5"` puts those moments on the sheet.
- `blender(code, blend=None)`
  - Runs bpy code in background Blender on a `.blend` from the workspace and returns what it printed.
  - Use it to inspect cameras, markers, F-curves, fps and colour management, or to render a test frame.
  - If the call changed a chain file, the build and QC follow automatically.

The QC is the same `vidqc.py` measurement as in the video-delivery skill, so the numbers match what you get by running
`vidqc.py` yourself. The full build log of every studio build is kept in `outputs/_studio/`.
