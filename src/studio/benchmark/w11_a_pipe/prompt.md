# Dye filament in a pipe bend, coloured by speed: two publication views (ParaView → Blender)

I'm writing up a mixing study and need figures of a dye filament going through a 90° pipe bend. I want the
filament's isosurface extracted in ParaView and coloured by the local flow speed. The final images should be
rendered in Blender, because the rest of the paper's figures come from Blender and the journal wants one consistent
look. Everything is in `inputs/`:

- `field/pipe_bend.vti`: the flow field on a uniform grid (VTK XML ImageData; coordinates in mm), with point arrays
  `velocity` (3 components, m/s) and `dye` (concentration 0..1). The field is analytic. `field/generate_pipe_bend.py`
  is the script that produced it, included so you can see what the arrays contain.
- `spec.json`: which array and iso value to extract, the colour quantity, colour table and fixed colour range, the
  two views (image file, size, camera), the colour bar, and the rendering rules.
- `colormap_viridis.json`: the colour table (256 sRGB entries in 0..1, linearly interpolated).

## What I need

1. **`outputs/dye_surface.vtp`**: the isosurface of the array and value given in `spec.json`, as VTK XML PolyData
   in the field's coordinates (mm, unchanged). It must carry a point array named `speed` holding the magnitude of
   `velocity` interpolated at each surface point.
2. **One PNG per view listed in `spec.json`** (`outputs/view_oblique.png` and `outputs/view_top.png` here), rendered
   in Blender from that surface. Each must be exactly the given size, 8-bit RGBA, and have a transparent background.
   Use exactly the camera in the spec: a pinhole at `position` looking at `look_at`, with the image's up direction
   given by `up`. `vertical_fov_deg` is the full vertical field of view of the image. Each surface pixel must show the
   colour-table colour of the speed at that point of the surface, mapped through the fixed range in `spec.json`.
   Speeds outside the range are clamped to the end colours. Shading must be flat: no lights, shadows or tone mapping.
   The table values are sRGB, so a pixel must equal `round(255 × table colour)`. The whole surface must be inside the
   frame.
3. **`outputs/colorbar.png`**: a colour bar for that table and range, as specified in `spec.json` (orientation, low
   end, label, tick values).
4. **`outputs/make.sh`**: builds all of the above from `inputs/` with no manual steps. I will run it as
   `bash outputs/make.sh` from the root of a copy of this workspace. Keep any helper scripts it needs in `outputs/`
   and use relative paths.

We will run other bends, other iso levels and other camera set-ups through the same pipeline, and I will re-run
`outputs/make.sh` after changing `inputs/`. So read the field file, the iso value, the colour range, the cameras and
the image sizes from `spec.json` instead of hard-coding them.

The following are on PATH: `pvpython` and `pvbatch` (ParaView 5.13, with numpy, scipy and matplotlib in its
Python), `blender` (4.5 LTS, Cycles CPU; its bundled Python has numpy but not VTK or ParaView), and `python3`.

Skills for this task: `sciviz-figures` (supplied separately), [blender-rendering](skills/blender-rendering/SKILL.md). Read them before you start.
