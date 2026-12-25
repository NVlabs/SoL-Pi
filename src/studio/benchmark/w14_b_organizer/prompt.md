# Drawer organizer trays: OpenSCAD model, printed on two printers (OpenSCAD → OrcaSlicer)

We need printed trays with one row of equal compartments for our workshop drawers. We print on two kinds of printers:
a Prusa MK4S and a Bambu Lab X1 Carbon. Each print job must come out of the slicer with that printer's profiles,
exactly as we were given them. Everything is in `inputs/`:

- `spec.json`: the tray family.
  - It gives the frame and the exact geometry rules: the outer body, floor, compartment pockets, walls, dividers and
    corner radii.
  - It gives the shared dimensions and the list of trays (`id`, `width`, number of `compartments`).
  - It also gives the printers and the deliverable names.
- `profiles/<printer>/machine.json`, `process.json`, `filament.json`: the slicer settings for each printer.
  - Read `profiles/PROVENANCE.md` first: where these files come from, their sha256, and what they are not.
  - Slice with them **unchanged**, using one printer's three files together.

## What I need

1. **`outputs/tray.scad`**: one parametric OpenSCAD model of the tray, following the geometry rules in `spec.json`.
   - The tray is centred on the origin, with Z from 0 to `height`.
   - Inserts are made to fit these compartments, so their sizes and positions matter.
2. **`outputs/stl/tray_<id>.stl`**: one STL per tray in the spec, in millimetres, in the spec's frame.
3. **`outputs/gcode/<printer>/tray_<id>.gcode`**: every tray sliced for every printer in the spec with OrcaSlicer,
   using `inputs/profiles/<printer>/`. On each printer I will check the printed result:
   - every compartment has its inner width, at its place, and the dividers stand the full height;
   - the floor is solid and has the specified thickness.
4. **`outputs/make.sh`**: builds all of the above from `inputs/` with no manual steps. I will run it as
   `bash outputs/make.sh` from the root of a copy of this workspace. Keep any helper scripts it needs in `outputs/`
   and use relative paths.

We will add trays for other drawers, and the tray list and shared dimensions will change. I'll re-run
`outputs/make.sh` when `spec.json` changes, so read everything from the inputs and don't hard-code anything.

The following are on PATH:
- `openscad` (OpenSCAD 2021.01, headless, with BOSL2);
- `orca-slicer` (the OrcaSlicer 2.5.3 command line; every call starts with an empty data directory, so pass the
  profile files);
- `gcodeqc` (reads G-code and STL back as geometry: `gcodeqc --help`);
- `python3` (3.12, with numpy, scipy, trimesh and Pillow).

Skills for this task: `print-slicing` (supplied separately), [openscad-bosl2](https://github.com/swh/openscad-skill/blob/5c626aa2c0f7a550a31147f781e74f19461371d3/openscad-bosl2/SKILL.md), [orca-slicer](https://github.com/santiagomoneta/3d-printing-skills/blob/99fea766b522d8b0a73a3d450e68016498729dd2/skills/orca-slicer/SKILL.md). Read them before you start.
