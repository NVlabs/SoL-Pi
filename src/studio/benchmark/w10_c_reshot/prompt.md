# Northwind brand film, revision v2: replace one shot in the delivered master (Blender Cycles → FFmpeg)

We delivered `master_v1.mp4` last week and it was approved. The client has now sent one revised shot, and the network
wants a different frame rate. Everything is in `inputs/`:

- `master_v1.mp4`: the approved master (24 fps, graded, finished, with the final audio mix).
- `shots.csv`: the shot list of v1, with each shot's start and end in seconds and the project file it was rendered
  from.
- `project/*.blend`: the Cycles project, authored at 24 fps. `shot03_v2.blend` is the revised version of shot 3.
- `grade.cube`: the grade applied to every v1 shot. It was applied in display RGB, before the conversion to YCbCr.
- `revision.json`: which shot to replace with which `.blend`, and the new delivery spec (frame rate, size, codec,
  colour, audio).

## What I need

1. **`outputs/master_v2.mp4`**, the revised master:
   - **Replaced shot:** the revision's shot comes from the revised `.blend`, rendered at the delivery frame rate
     with its timing kept in seconds. It gets the same grade as the rest, and occupies exactly that shot's slot from
     `shots.csv`.
   - **Everything else:** every other shot is approved as it appears in `master_v1`, including finishing that is
     not in the project files. Keep those pictures and only convert them to the new frame rate in real time.
     Do not re-render or re-grade them.
   - **Video:** H.264 High, yuv420p, tagged BT.709 for primaries, transfer and matrix, in tv range, at the delivery
     frame rate. Same total running time as v1.
   - **Audio:** the v1 mix with its timing untouched, so it stays in sync to within about a millisecond. AAC 48 kHz
     stereo.
2. **`outputs/make.sh`**, which builds v2 from `inputs/` with no manual steps. I will run it as `bash outputs/make.sh`
   from the root of a copy of this workspace. Keep any helper scripts it needs in `outputs/` and use relative paths.

Revisions keep coming. The next note may replace a different shot with a new `.blend` and change the delivery frame
rate again. I'll re-run `outputs/make.sh` on the updated `revision.json` and project, so derive everything from the
inputs.

The following are on PATH: `blender` (4.5 LTS, Cycles CPU), `ffmpeg` / `ffprobe` (7.0) and `python3` (numpy, scipy,
Pillow).

Skills for this task: `video-delivery` (supplied separately), [blender-rendering](skills/blender-rendering/SKILL.md), [ffmpeg-skill](skills/ffmpeg-skill/SKILL.md). Read them before you start.
