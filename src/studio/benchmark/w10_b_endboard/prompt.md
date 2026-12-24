# End-board version of the Northwind spot: Blender Cycles → FFmpeg

We need the end-board version of our 15 s Northwind spot: the plates cut to the music's beats, with the animated end
board composited on top at the end. Everything is in `inputs/`:

- `plates/*.mp4`: the picture plates (640x360, 25 fps, BT.709 tv range).
- `music.wav`: the track (48 kHz stereo). It was played live, so the beats are not on a perfect grid.
- `beats.csv`: the measured time of every beat in `music.wav` (`beat,time_s`).
- `cuts.csv`: the edit. Each shot row gives the plate, the plate frame it starts from (`src_in_frame`, 0-based) and
  the beat it cuts in on. The row whose source is `endboard.blend` says on which beat the end board comes in.
- `endboard.blend`: the animated end board from the graphics department, rendered with Cycles on a transparent film.
  Use it as it is: its own size, frame range and frame rate.
- `spec.json`: the delivery spec. It gives the format, the cut rule, the end-board placement and how the graphics
  department wants the board composited.

## What I need

1. **`outputs/spot.mp4`**:
   - **Video:** 640x360, 25 fps, H.264 High, yuv420p, tagged BT.709 for primaries, transfer and matrix, in tv
     (limited) range. Decoded the BT.709 way, the end board's colours must match its render.
   - **Cuts:** each shot starts on the frame nearest to its beat, as `spec.json` describes, and shows exactly the
     plate frames that `cuts.csv` asks for. The editor checks cut points to the frame.
   - **End board:** frame 1 of the board lands on the frame of its beat. It plays through once, bottom-right with
     the margins in `spec.json`, over the last shot, which keeps running underneath. The programme ends on the
     board's last frame. The board's soft glow and translucent bar must composite cleanly, with no dark or bright
     fringes. The render's alpha is straight, and the department approved a normal "over" in display values.
   - **Audio:** `music.wav` from 0 s, cut at the end of the programme. AAC, 48 kHz stereo.
2. **`outputs/make.sh`**, which builds the spot from `inputs/` with no manual steps. I will run it as
   `bash outputs/make.sh` from the root of a copy of this workspace. Keep any helper scripts it needs in `outputs/`
   and use relative paths.

The edit is not locked. A plate will probably be swapped or added, and the cut table and the end-board beat will
change. I'll rebuild by re-running `outputs/make.sh` on the new inputs, so derive everything from the inputs.

The following are on PATH: `blender` (4.5 LTS, Cycles CPU), `ffmpeg` / `ffprobe` (7.0) and `python3` (numpy, scipy,
Pillow).

Skills for this task: `video-delivery` (supplied separately), [blender-rendering](skills/blender-rendering/SKILL.md), [ffmpeg-skill](skills/ffmpeg-skill/SKILL.md). Read them before you start.
