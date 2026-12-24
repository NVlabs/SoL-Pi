# Heater bracket, early vs late: two temperature panels on one fixed colour scale (ParaView → Blender)

For a design review I need a before/after comparison of how heat spreads through an aluminium bracket clamped to a
heater. I want two panels of the part at two moments of the heating run, side by side in the slides. Both panels must
use one fixed colour scale and the identical camera, so that the same colour means the same temperature in both and
the panels can be flipped back and forth. Sample the field in ParaView and render the panels in Blender, so they match
our other Blender renders. Everything is in `inputs/`:

- `field/heating.pvd`: the heating run as a ParaView time series. Each step is a uniform grid (VTK XML ImageData,
  coordinates in mm, time in s) with point array `T`, the temperature in **kelvin**. The field is analytic;
  `field/generate_heating.py` is the script that produced it and the bracket mesh.
- `geometry/bracket.vtp`: the bracket's surface mesh (mm), in the same coordinates as the field.
- `spec.json`: the two panel times, the colour quantity and units, the colour table and the fixed colour range, the
  camera and image size, the colour bar, and the rendering rules.
- `colormap_inferno.json`: the colour table (256 sRGB entries in 0..1, linearly interpolated).

## What I need

1. **One `.vtp` per surface listed in `spec.json`** (`outputs/surface_early.vtp` and `outputs/surface_late.vtp`
   here). Each is the bracket mesh, unchanged, as VTK XML PolyData. It must carry a point array `temperature_C`: the
   temperature at that surface's time from `spec.json`, interpolated at each point and converted to °C as `spec.json`
   says.
2. **One PNG per view listed in `spec.json`** (`outputs/panel_early.png`, `outputs/panel_late.png`), rendered in
   Blender from the matching surface.
   - Each is exactly the given size, 8-bit RGBA, with a transparent background.
   - Both use exactly the one camera in the spec: a pinhole at `position` looking at `look_at`, with the image's up
     direction given by `up`. `vertical_fov_deg` is the full vertical field of view of the image.
   - Each part pixel shows the colour-table colour of the temperature at that point, mapped through the fixed range
     in `spec.json`. Temperatures outside the range are clamped to the end colours.
   - Shading is flat: no lights, shadows or tone mapping. The table values are sRGB, so a pixel must equal
     `round(255 × table colour)`.
   - The whole part must be inside the frame.
3. **`outputs/colorbar.png`**: the colour bar for that table and range, as specified in `spec.json`.
4. **`outputs/make.sh`**: builds all of the above from `inputs/` with no manual steps. I will run it as
   `bash outputs/make.sh` from the root of a copy of this workspace. Keep any helper scripts it needs in `outputs/`
   and use relative paths.

We will compare other runs and other moments, and other review decks use other scales and viewpoints. I will re-run
`outputs/make.sh` after changing `inputs/`. So read the time series, the panel times, the colour range, the camera
and the image size from `spec.json` instead of hard-coding them.

The following are on PATH: `pvpython` and `pvbatch` (ParaView 5.13, with numpy, scipy and matplotlib in its
Python), `blender` (4.5 LTS, Cycles CPU; its bundled Python has numpy but not VTK or ParaView), and `python3`.

Skills for this task: `sciviz-figures` (supplied separately), [blender-rendering](skills/blender-rendering/SKILL.md). Read them before you start.
