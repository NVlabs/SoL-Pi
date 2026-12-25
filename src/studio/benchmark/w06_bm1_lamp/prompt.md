# Desk lamp: Blender -> MuJoCo

I modelled a three-hinge desk lamp in Blender (`inputs/lamp.blend`) and I want to simulate it in MuJoCo. The model is
not quite finished, and I need an exporter I can re-run whenever I change the .blend.

How the file is set up: every part is a mesh object (`base`, `arm_lower`, `arm_upper`, `head`) with a custom property
`density` in kg/m^3. Each hinge is an Empty named `J_shoulder`, `J_elbow` or `J_head`; it turns about the Empty's own
local Z axis, its custom properties `lo` / `hi` are the limits in degrees, and the part it moves is parented under it.
The Empty `S_light` (parented to the head) marks the bulb, with the light shining along its +Z. The Empty `Target` is
a spot on the desk, and `Cam_Desk` is the camera I look through. The scene is in metres, Z up.

1. **Finish the model** and save it as `outputs/lamp.blend`. Do not move anything that is already placed.
   - `arm_upper` is still a placeholder cube. Make it a 10 mm x 14 mm bar that runs from the elbow pivot to the head
     pivot and sticks out 12 mm past each pivot. It sits beside the lower arm on the +x side (x from 10 mm to 20 mm)
     and is 14 mm wide across the arm.
   - `J_head` is not attached yet: the head has to move with the upper arm.
   - The head has no material: make it red, `#D7261E`.
2. **Exporter.** Write `outputs/export_mjcf.py`. I will run it from the workspace root as
   `blender -b outputs/lamp.blend --python outputs/export_mjcf.py`; it regenerates everything under `outputs/mjcf/`:
   the part meshes as OBJ files (in metres) and the scene `outputs/mjcf/scene.xml`.
3. **The MuJoCo model** (`outputs/mjcf/scene.xml`) must have:
   - one body per part, named like the part (`base` fixed to the world), and one hinge joint per Empty, named like the
     Empty, with the Empty's position, axis and limits (in radians);
   - each part as a visible mesh in its Blender colour (the material's Base Color);
   - each body's mass, centre of mass and inertia taken from the mesh (its volume x `density`);
   - collision geometry that follows the parts (the shoulder fork on the base is concave). No two parts' collision
     geometry may touch at the home pose or anywhere over the joint ranges;
   - one position actuator per joint, named like the joint, with `ctrlrange` equal to the joint range, able to move
     the joint to any commanded angle and hold it there (within 0.05 rad, settled within 2 s);
   - a site `light` at `S_light` whose z axis is the beam direction;
   - a floor, a light, and a camera named `Cam_Desk` that shows the lamp exactly as the Blender camera does;
   - a keyframe `aim` (with `ctrl` equal to its `qpos`) in which the beam points at `Target`, within 2 cm, and the
     actuators hold that pose.
4. I will keep editing the .blend (scaling parts, re-orienting joint Empties, switching the scene units to
   millimetres) and re-running your exporter. Everything in 3 except the `aim` keyframe must still hold for the edited
   file, with no hand edits.

`blender` (4.5) is on PATH; `python3` has mujoco, numpy, trimesh, scipy and coacd.

Skills for this task: `blender-notes` (supplied separately), `mujoco-notes` (supplied separately). Read them before you start.
