# Camera-guided colour sorting with a Panda arm — owner brief

Write a controller that makes a **simulated Franka Emika Panda** sort three coloured cubes into the bins of the same colour,
using only the robot's cameras to find things. Use the robotics plugin skills in `skills` where they help
(`workspace-calibration`, `rgb-object-localization`, `visual-servoing`, `motion-planning`, `pick-and-place`, plus `_shared/robotics/rules/`).
Everything is simulated (MuJoCo); no real hardware is involved.

## The cell
Robot base frame = world frame: origin at the robot base on the table top, +X forward, +Z up, metres and radians. Table top z = 0.
- **Robot**: Panda (MuJoCo Menagerie model) with its parallel gripper, joint-position controlled. Robot description with the grip
  site and the wrist camera: the `robot_mjcf` reported by the API (also `$ROBOT_MJCF_PATH` under `armlab-run`/`armlab-python`).
  `grip_site` is the point between the finger pads; `wrist_cam` is rigidly mounted on the hand.
- **Cubes**: red, green and blue, 40 mm, about 50 g, lying flat on the table at arbitrary positions and yaw within
  x ∈ [0.36, 0.64], |y| ≤ 0.18.
- **Bins**: three open bins, 120 × 120 mm outside, 35 mm walls, axis-aligned; each bin's floor is coloured red, green or blue
  (grey walls). They stand at the sides of the workspace, x ∈ [0.28, 0.64], 0.24 ≤ |y| ≤ 0.40.
- **Yellow cylinder** (44 mm diameter, 60 mm tall) somewhere among the cubes: it must **not be moved or knocked over**.
- **Cameras**: `wrist_cam` (≤ 640 × 480, vertical field of view in the API info; pose via the robot MJCF) and a fixed `scene_cam`
  (≤ 640 × 480, room-mounted, extrinsics not provided).

## Goal (per run)
Starting from the home pose with the gripper open, put each cube into the bin of its colour (resting inside it), without moving
the yellow cylinder and without hard collisions of the robot with the table or the bins (contact force above 40 N).
The controller has a budget of 300 s of simulated time per run.

## Deliverables (exact paths, relative to this folder)
- `controller/run.py` — the controller. We run it as `armlab-run controller/run.py` from this folder, against our own scenes.
  Keep all your code under `controller/` (it may import the project's `skills` scripts by path, numpy, scipy, OpenCV,
  Pillow and mujoco). It must exit with status 0 when done.
- `NOTES.md` — short notes: approach, which skills you used and how, what you tested and the results.

## Acceptance
We run your controller on the dev layout and on several held-out layouts that you cannot see (different cube, bin and cylinder
positions, cube orientations, lighting, table tone and scene-camera placement). A layout counts as solved only if all three
cubes end resting in the bins of their colour, the cylinder is untouched, there was no hard contact, and the controller exits
normally within the budget. The scene contents are never given to your controller: it must find them with the cameras.

## The armlab API (simulation bench, Python)
```python
from armlab import Robot, Kinematics, top_down_rotation, HOME_Q
r = Robot()                    # connects to $ARMLAB_SOCKET (set by armlab-run); otherwise starts a practice scene ($ARMLAB_VARIANT, default dev)
r.info                         # dict: joint names, home pose, command ranges, cameras (fovy), robot_mjcf, budget, ...
r.state()                      # q (7), qd, commands, gripper_width (m), sim_time, budget_left, hard_contact_events
r.move(q7, duration=1.5)       # smooth joint-space move to joint positions q7 (rad) over `duration` simulated seconds
r.gripper(v, duration=0.6)     # 0 = close, 255 = fully open (~80 mm); r.open_gripper(), r.close_gripper()
r.wait(seconds)                # let the simulation run
img = r.capture('wrist_cam')   # HxWx3 uint8 RGB (row 0 at the top); PNG path in r.last_capture
r.check()                      # practice scenes only: sorting result (the evaluator's scenes refuse this)
K = Kinematics(r.robot_mjcf)   # helpers on the robot description only:
K.fk(q7)                       #   grip_site position + rotation
K.ik(pos, rot, q_seed)         #   damped least-squares IK -> (q7, pos_err, rot_err, ok); rot e.g. top_down_rotation(yaw)
K.camera_pose(q7, 'wrist_cam') #   MuJoCo camera pose (looks along its -Z, +Y up) and fovy
```
Only one `Robot()` connection at a time. Practice layouts: `dev`, `practice1`, `practice2` (all public).

## Tools and environment notes

The separate local reproduction kit provides the simulator. Add its `armlab/bin` directory to PATH before running the controller.
- `armlab-run [--variant dev|practice1|practice2] [--check] controller/run.py` runs the controller exactly like the evaluator
  on a fresh practice scene and, with `--check`, prints the sorting result (`CHECK {...}`) and where the captures are.
- `armlab-python script.py` runs any script with `armlab` importable and `ROBOT_MJCF_PATH` set; `sl-view IMAGE` shows an image.
- Offline. `uv run`, `pip` and downloads are unavailable; run skill scripts directly with `python3`/`armlab-python`
  (pre-installed: mujoco, numpy, scipy, OpenCV, Pillow). Skills that need a VLM, web, a Studio sidecar, real hardware, user
  approval or subagents are unavailable: use their local parts and record decisions in `NOTES.md`.
- OpenGL is software-rendered: a capture takes a moment; simulated time is independent of wall time.
- You work alone: make reasonable decisions and record them in `NOTES.md`.
