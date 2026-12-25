# Product video master for editorial: Blender Cycles → FFmpeg

Editorial needs an H.264 master of our Aurel S2 product spot. Everything is in `inputs/`:

- `product.blend`: the scene, rendered with Cycles. It opens on a colour-chart slate (camera `CamChart`). A timeline
  marker then cuts to the product turntable shot (camera `CamProduct`, with an orbit move). The scene was authored at 24 fps.
- `narration.wav`: the voice-over (48 kHz mono).
- `subtitles.srt`: the subtitles. They are timed against `narration.wav`, so 0 s is its first sample.
- `delivery.json`: the delivery spec. It gives the frame rate, size, codec, colour tags and range, the audio and
  subtitle formats, and the timing: how long the chart holds, where the narration starts, and how long the master
  runs on after the narration ends.
- `chart.json`: the chart patches, with their display sRGB values and positions in the frame. Use it for your own colour QC.

## What I need

1. **`outputs/master.mp4`**, built to `delivery.json`:
   - **Video:** H.264 High, yuv420p, tagged BT.709 for primaries, transfer and matrix, in tv (limited) range.
     The picture must really be BT.709 tv range: decoded that way, the chart patches must match `chart.json`.
   - **Picture timing:**
     - The chart holds for `chart_hold_s`, then it cuts to the product shot. Keep every scene timing in seconds,
       whatever the delivery frame rate is.
     - The master runs `tail_after_narration_s` past the end of the narration, rounded up to a whole frame.
     - No black, white or flash frames.
   - **Audio:** AAC, 48 kHz stereo. The narration starts exactly at `narration_start_s`; everything else is
     silence. The audio is as long as the picture.
   - **Subtitles:** a soft `mov_text` subtitle track, language `eng`, with the same cues as `subtitles.srt`. Move
     them onto the master timeline and keep each in/out point within one frame of where it belongs.
2. **`outputs/make.sh`**, which builds the master from `inputs/` with no manual steps. I will run it as
   `bash outputs/make.sh` from the root of a copy of this workspace. Keep any helper scripts it needs in `outputs/`
   and use relative paths.

Before the final cut, editorial will probably send a different frame rate, a re-recorded narration and re-timed
subtitles, as new versions of the same input files. I'll rebuild by re-running `outputs/make.sh` on them, so derive
everything from the inputs rather than hard-coding it.

The following are on PATH: `blender` (4.5 LTS, Cycles CPU), `ffmpeg` / `ffprobe` (7.0) and `python3` (numpy, scipy,
Pillow).

Skills for this task: `video-delivery` (supplied separately), [blender-rendering](skills/blender-rendering/SKILL.md), [ffmpeg-skill](skills/ffmpeg-skill/SKILL.md). Read them before you start.
