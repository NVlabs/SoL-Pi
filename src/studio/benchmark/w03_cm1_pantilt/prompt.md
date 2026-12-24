# Pan-tilt camera mount: build123d CAD -> MuJoCo

I'm designing a small two-axis pan-tilt mount for a camera in build123d and I want to simulate it in MuJoCo. My CAD
script is half done: `inputs/pan_tilt_start.py` (units are mm; its header explains the conventions it uses). Please
finish the model and build me an exporter that turns the CAD into a MuJoCo model I can keep regenerating.

1. **CAD.** Finish the script as `outputs/cad/pan_tilt.py` (start from my file):
   - the yoke (part `pan`) still needs its two cheeks: a U bracket. The plate is there; add a cheek `yoke_t` thick at
     each outer x edge of the plate, `yoke_h` tall measured from the plate bottom and the full `yoke_depth` deep, each
     with an `axle_d` hole on the tilt axis;
   - the camera (part `tilt`) is missing: a `cam_w` x `cam_d` x `cam_h` box centred on the tilt axis, plus the lens,
     a `lens_d` cylinder `lens_l` long sticking out of the box's front (+y) face, on the tilt axis line.

   Keep `UNIT`, `PARAMS`, `JOINTS`, `DENSITY`, `COLORS`, `SITES`, `VIEW` and `make_parts()` (names and meaning), and
   derive every dimension from `PARAMS`.
2. **Exporter.** Write `outputs/export_mjcf.py`. I will run it from the workspace root as
   `python3 outputs/export_mjcf.py`; it reads the CAD script and regenerates everything under `outputs/mjcf/`: the
   part meshes (in metres) and the scene `outputs/mjcf/scene.xml`.
3. **The MuJoCo model** (`outputs/mjcf/scene.xml`) must have:
   - bodies `base` (fixed to the world), `pan` and `tilt`, and hinge joints `pan` and `tilt` with the origins, axes and
     ranges from `JOINTS`, in radians (`<compiler angle="radian"/>`);
   - each part as a visible mesh in its colour from `COLORS`, with mesh files written in metres;
   - each body's mass, centre of mass and inertia taken from the CAD solid (volume x `DENSITY`);
   - collision geometry that follows the parts. The yoke is concave and the camera sits inside it with clearance:
     no two parts' collision geometry may touch at the home pose or anywhere over the joint ranges, neighbouring parts
     included;
   - one position actuator per joint, named like the joint, with `ctrlrange` equal to the joint range, able to move
     the joint to any commanded angle and hold it there (within 0.05 rad, settled within 2 s);
   - a site `lens` at `SITES["lens"]`;
   - a floor, a light, and a camera named `VIEW["name"]` that shows the mount exactly as `VIEW` frames it (note that
     `VIEW` gives the horizontal field of view).
4. When I later change values in `PARAMS` and re-run your exporter, all of the above must still hold for the new
   design, with no hand edits.

This machine's `python3` has build123d, mujoco, numpy, trimesh, scipy and coacd.

Skills for this task: `build123d-notes` (supplied separately), `mujoco-notes` (supplied separately). Read them before you start.
