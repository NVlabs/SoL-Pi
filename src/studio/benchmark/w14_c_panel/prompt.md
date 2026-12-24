# Instrument front panel: OpenSCAD model, printed on two printers (OpenSCAD → OrcaSlicer)

We need a printed front panel for a bench instrument. It has mounting counterbores, holes for the controls and a
display window. We print on two kinds of printers: a Prusa MK4S and a Bambu Lab X1 Carbon. Each print job must come
out of the slicer with that printer's profiles, exactly as we were given them. Everything is in `inputs/`:

- `spec.json`: the panel.
  - It gives the frame (back face on the bed, front face up), the plate dimensions and radii, the counterbore depth
    and what each cut-out type means.
  - It also gives the printers and the deliverable names.
- `instrument.csv`: one row per cut-out (`id`, `type`, position `x`, `y` in the panel frame, and the sizes that apply
  to its type).
- `profiles/<printer>/machine.json`, `process.json`, `filament.json`: the slicer settings for each printer.
  - Read `profiles/PROVENANCE.md` first: where these files come from, their sha256, and what they are not.
  - Slice with them **unchanged**, using one printer's three files together.

## What I need

1. **`outputs/panel.scad`**: one parametric OpenSCAD model of the panel, following `spec.json`, with the cut-outs
   taken from `instrument.csv`.
2. **`outputs/stl/panel.stl`**: the panel in millimetres, in the spec's frame.
3. **`outputs/gcode/<printer>/panel.gcode`**: the panel sliced for every printer in the spec with OrcaSlicer, using
   `inputs/profiles/<printer>/`. On each printer I will check the printed result:
   - every hole and counterbore has its diameter at its place, and the counterbores have the specified depth;
   - the display window has its width and height at its place;
   - every cut-out is open all the way through.
4. **`outputs/make.sh`**: builds all of the above from `inputs/` with no manual steps. I will run it as
   `bash outputs/make.sh` from the root of a copy of this workspace. Keep any helper scripts it needs in `outputs/`
   and use relative paths.

The panel will change: other instruments get other cut-out lists, and the plate dimensions can change too. I'll re-run
`outputs/make.sh` when `spec.json` or `instrument.csv` changes, so read everything from the inputs and don't
hard-code anything.

The following are on PATH:
- `openscad` (OpenSCAD 2021.01, headless, with BOSL2);
- `orca-slicer` (the OrcaSlicer 2.5.3 command line; every call starts with an empty data directory, so pass the
  profile files);
- `gcodeqc` (reads G-code and STL back as geometry: `gcodeqc --help`);
- `python3` (3.12, with numpy, scipy, trimesh and Pillow).

Skills for this task: `print-slicing` (supplied separately), [openscad-bosl2](https://github.com/swh/openscad-skill/blob/5c626aa2c0f7a550a31147f781e74f19461371d3/openscad-bosl2/SKILL.md), [orca-slicer](https://github.com/santiagomoneta/3d-printing-skills/blob/99fea766b522d8b0a73a3d450e68016498729dd2/skills/orca-slicer/SKILL.md). Read them before you start.
