# Bench 2 bead tracking

The microfluidics group at a small teaching lab films fluorescent beads drifting through a channel on its Bench 2
microscope. Students currently click on beads frame by frame in an image viewer. The group wants a small, repeatable
pipeline that turns a frame sequence into bead tracks in physical units, an annotated overlay they can step through,
and a short displacement/speed summary. Nothing exists yet; build it from the files in `inputs/`.

## The group's material (`inputs/`)

- `frame_000.png` … `frame_029.png`: one run, 8-bit greyscale PNG, 400 × 300 pixels, in time order (the number in
  the file name is the frame index). Rows 284–299 (the bottom 16 rows) are the camera's burned-in text strip and
  are not part of the image.
- `calibration.json`: `pixel_size_um` (micrometres per pixel), `frame_interval_s` (seconds between consecutive
  frames), `first_frame_time_s`, and the image coordinate convention.

The frames also contain things that are not beads: hot pixels (single saturated pixels), faint debris and a large
bright clump of stuck material. The detection rule below separates them.

## The group's rules (follow them exactly; they are what the students do by hand)

1. **Coordinates.** Pixel (0, 0) is the top-left pixel; x increases to the right and y downwards; a pixel
   coordinate is the pixel's centre. Physical position: `x_um = x_px × pixel_size_um`, `y_um = y_px × pixel_size_um`.
   Time of frame *n*: `time_s = first_frame_time_s + n × frame_interval_s`.
2. **Detection, per frame.** Ignore rows y ≥ 284. Bead pixels are pixels with value ≥ 140. Group bead pixels into
   blobs of 8-connected pixels (pixels touching by an edge or a corner). A blob is a bead if it has between 8 and 60
   pixels (inclusive); other blobs are ignored. The bead's position is the intensity-weighted centroid of its blob,
   weighting each pixel by its pixel value.
3. **Linking, frame n to frame n+1.** Consider every pair of a track that has a bead in frame *n* and a bead
   detected in frame *n+1* whose distance is at most 6.0 pixels. Accept pairs in order of increasing distance (equal
   distances: lower track id first); each track and each bead is used at most once. A track that is not continued
   ends for good (a bead that leaves and comes back is a new track). Every bead not linked to a track starts a new
   track.
4. **Track ids.** `B01`, `B02`, … numbered in order of the track's first frame, then by the x and then the y of its
   first position.
5. **Per-track summary.** `first_frame`, `last_frame`, `n_points` (beads in the track), `duration_s` = (last − first
   frame) × frame interval, `net_displacement_um` = distance from the first to the last position,
   `path_length_um` = sum of the distances between consecutive positions, `mean_speed_um_s` = path length /
   duration (`null` for a one-point track).

## What the group needs

1. **Tracks** — a CSV file with the header `track_id,frame,time_s,x_px,y_px,x_um,y_um`, one row per bead position
   in a track, ordered by track id and then frame.
2. **Summary** — a JSON file:
   ```json
   {"calibration": {"pixel_size_um": 0.0, "frame_interval_s": 0.0, "first_frame_time_s": 0.0},
    "tracks": [{"track_id": "B01", "first_frame": 0, "last_frame": 0, "n_points": 0, "duration_s": 0.0,
                "net_displacement_um": 0.0, "path_length_um": 0.0, "mean_speed_um_s": 0.0}]}
   ```
3. **Overlay** — a folder with one PNG per input frame, with the same file name as the input frame and the same
   pixel size as the input frame (or an exact whole-number multiple of it, same multiple for every frame): the
   frame itself, with every bead tracked in that frame marked by a coloured circle centred on the bead and labelled
   with its track id, and each track drawn so far as a coloured line. The frames are greyscale, so use clearly
   coloured marks; mark nothing that is not a bead.
4. **Replay** — an animated GIF or MP4 of the overlay frames, one animation frame per input frame, in order.
5. **Report** — a printable PDF (A4 or US Letter) for the lab notebook: the run's calibration, a table of the
   tracks (track id, first and last frame, net displacement in µm, path length in µm, mean speed in µm/s, each to
   2 decimals) and a plot of the trajectories in micrometres.
6. **Editable pipeline.** The group will reuse this on every run. Keep editable sources and one documented rebuild
   command that regenerates every deliverable from the sources and the files in `inputs/` (do not keep hand-copied
   positions or numbers), so that new frames or a corrected calibration followed by a rebuild give new, consistent
   tracks, overlay, replay, summary and report.

Use original names and text only. No network access is available or needed at run time.

## Workspace and delivery convention (the same for every project of this kind)

- `inputs/` (read-only) holds the client's material. `vendor/` (read-only) holds generic third-party libraries
  you may use; see `vendor/README.md`.
- Put everything you make under `outputs/`.
- Write `outputs/deliverables.json` with at least:
  ```json
  {
    "build": "<one shell command, run from the workspace root, that regenerates all deliverables>",
    "tracks": "<path of the tracks CSV>",
    "summary": "<path of the summary JSON>",
    "overlay_dir": "<path of the overlay PNG folder>",
    "replay": "<path of the GIF or MP4>",
    "report": "<path of the report PDF>",
    "sources": ["<paths of the editable sources and data you maintain>"],
    "notes": "<anything the maintainer needs to know>"
  }
  ```
- Paths are relative to the workspace root.
- The build is re-run in a copy of the workspace that contains `inputs/`, `vendor/` and your sources.
- Write a short `outputs/README.md` for the maintainer.

External skill references — [lilypond-score-editor](https://github.com/ZongziForu/lilypond-score-editor/blob/5cf600147b1b934a42881abf906a7990edc485f0/SKILL.md) · [openscad-bosl2](https://github.com/swh/openscad-skill/blob/5c626aa2c0f7a550a31147f781e74f19461371d3/openscad-bosl2/SKILL.md) · [typst-author](https://github.com/apcamargo/typst-skills/blob/433372acabe4764020632317fe1ca914ce27a945/typst-author/SKILL.md).
