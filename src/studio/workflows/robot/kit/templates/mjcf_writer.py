# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""mjcf_writer.py -- generic robot model -> MuJoCo MJCF writer (chain kit template; numpy only, so it also runs inside
Blender's Python). Your exporter builds a MODEL dict and calls write_scene(MODEL, out_dir). Everything in MODEL is in
METRES, RADIANS, world coordinates at the home pose (all joints 0), Z up:

MODEL = {
  "name": "robot",
  "parts":  {name: {"V": (N,3) vertices, "F": (M,3) triangles, "rgba": (r,g,b,a) 0-1, "density": kg/m^3,
                    "collision": "auto" | "hull" | "islands" | "coacd" | "none"}},   # collision optional (default auto)
  "joints": {name: {"parent": part, "child": part, "origin": (x,y,z), "axis": (x,y,z), "range": (lo, hi) rad}},
  "sites":  {name: {"part": part, "pos": (x,y,z), "zaxis": (x,y,z) or None}},
  "camera": {"name": str, "pos": (x,y,z), "xaxis": camera right, "yaxis": camera up, "fovy": VERTICAL fov in DEGREES,
             "size": (W, H) pixels},
  "keyframes": {name: {joint: angle rad}},                                          # optional; ctrl = qpos
  "actuator": {"kp": .., "kv": .., "forcerange": None or (lo, hi)},                 # optional, per joint override:
  "actuators": {joint: {"kp": .., "kv": .., "forcerange": ..}},                     # optional
  "joint_damping": 0.3, "armature": 0.002, "timestep": 0.002,                       # optional
}
Writes out_dir/scene.xml and out_dir/meshes/*.obj (mesh files in metres, relative to their body frame):
  body per part (root = the part that is never a joint child, fixed to the world), body frame at the joint origin
  (identity orientation), hinge joint with axis / range, visual mesh geom (contype 0, group 2, carries the density;
  mesh inertia="exact" so mass / centre of mass / inertia come from the closed mesh volume x density), collision geoms
  (group 3, density 0): "hull" = one convex hull, "islands" = one hull per connected piece, "coacd" = convex
  decomposition (CoACD, run through python3 if this Python lacks it), "auto" = islands, and CoACD for an island whose
  volume is < 92 % of its hull; one position actuator per joint (named like the joint, ctrlrange = joint range);
  floor plane, a light, the named camera, sites, keyframes.
CLI (used by write_scene when CoACD/scipy are missing here): python3 mjcf_writer.py --decompose in.npz out.npz"""
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile

import numpy as np

HULL_FILL = 0.92


def _f(v):
    return " ".join(f"{float(x):.6g}" for x in v)


def signed_volume(V, F):
    t = V[F]
    return float(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6.0)


def weld(V, F, tol=1e-7):
    """Merge vertices closer than tol (CAD tessellations often repeat a vertex per face)."""
    _, first, inv = np.unique(np.round(np.asarray(V, float) / tol).astype(np.int64), axis=0, return_index=True, return_inverse=True)
    return np.asarray(V, float)[first], inv.reshape(-1)[np.asarray(F, int)]


def islands(V, F):
    """Connected pieces of a triangle mesh -> [(V_i, F_i)] (vertices welded first)."""
    V, F = weld(V, F)
    par = list(range(len(V)))

    def find(a):
        while par[a] != a:
            par[a] = par[par[a]]
            a = par[a]
        return a
    for a, b, c in F:
        for x, y in ((a, b), (b, c)):
            rx, ry = find(int(x)), find(int(y))
            if rx != ry:
                par[rx] = ry
    groups = {}
    for i in range(len(V)):
        groups.setdefault(find(i), []).append(i)
    out = []
    for g in groups.values():
        if len(g) < 4:
            continue
        idx = np.array(g)
        remap = -np.ones(len(V), int)
        remap[idx] = np.arange(len(idx))
        Fi = remap[F[np.all(np.isin(F, idx), axis=1)]]
        out.append((V[idx], Fi))
    return out


def _hull(P):
    from scipy.spatial import ConvexHull
    from scipy.spatial import QhullError
    try:
        return ConvexHull(P)
    except QhullError:
        return None     # flat / degenerate piece: no volume to collide with


def _decompose_here(V, F, mode):
    """-> list of convex vertex arrays. Needs scipy (+ coacd for coacd/auto)."""
    if mode == "hull":
        h = _hull(V)
        return [V[h.vertices]] if h is not None else []
    out = []
    for Vi, Fi in islands(V, F):
        hull = _hull(Vi)
        if hull is None:
            continue
        if mode == "islands" or abs(signed_volume(Vi, Fi)) >= HULL_FILL * hull.volume:
            out.append(Vi[hull.vertices])
            continue
        import coacd
        coacd.set_log_level("error")
        for pv, pf in coacd.run_coacd(coacd.Mesh(np.asarray(Vi, float), np.asarray(Fi, int)), threshold=0.03, seed=0):
            pv = np.asarray(pv, float)
            h = _hull(pv)
            if h is not None:
                out.append(pv[h.vertices])
    return out


def decompose(V, F, mode):
    if mode in ("none", None):
        return []
    try:
        import scipy.spatial  # noqa: F401
        if mode in ("coacd", "auto"):
            import coacd  # noqa: F401
        return _decompose_here(V, F, mode)
    except ImportError:
        pass
    with tempfile.TemporaryDirectory() as td:   # e.g. inside Blender: let the system python3 do it
        np.savez(os.path.join(td, "in.npz"), V=V, F=F, mode=np.array(mode))
        p = subprocess.run([shutil.which("python3") or "python3", os.path.abspath(__file__), "--decompose", os.path.join(td, "in.npz"),
                            os.path.join(td, "out.npz")], capture_output=True, text=True, timeout=600)
        if p.returncode != 0:
            raise RuntimeError("collision decomposition failed: " + (p.stdout + p.stderr)[-800:])
        z = np.load(os.path.join(td, "out.npz"))
        return [z[k] for k in sorted(z.files, key=lambda s: int(s[1:]))]


def write_obj(path, V, F=None):
    with open(path, "w") as fh:
        fh.write("".join(f"v {x:.9g} {y:.9g} {z:.9g}\n" for x, y, z in V))
        if F is not None:
            fh.write("".join(f"f {a + 1} {b + 1} {c + 1}\n" for a, b, c in F))


def write_scene(M, out_dir):
    parts, joints = M["parts"], M.get("joints", {})
    child = {j["child"]: n for n, j in joints.items()}
    roots = [p for p in parts if p not in child]
    if len(roots) != 1:
        raise ValueError(f"expected exactly one root part (a part that no joint moves), got {roots}: every other part must be "
                         "the child of one joint")
    root = roots[0]
    origin = {root: np.zeros(3)}
    for p in parts:
        if p in child:
            origin[p] = np.asarray(joints[child[p]]["origin"], float)
    kids = {}
    for n, j in joints.items():
        kids.setdefault(j["parent"], []).append(n)
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(os.path.join(out_dir, "meshes"))
    assets, geoms = [], {}
    for name, p in parts.items():
        V, F = np.asarray(p["V"], float), np.asarray(p["F"], int)
        o = origin[name]
        write_obj(os.path.join(out_dir, "meshes", f"{name}.obj"), V - o, F)
        assets.append(f'    <mesh name="{name}" file="meshes/{name}.obj" inertia="exact"/>')
        rgba = list(p.get("rgba", (0.7, 0.7, 0.7, 1.0)))[:4] + [1.0] * (4 - len(list(p.get("rgba", ()))[:4]))
        g = [f'<geom name="{name}_visual" type="mesh" mesh="{name}" rgba="{_f(rgba)}" density="{float(p["density"]):.6g}" '
             f'contype="0" conaffinity="0" group="2"/>']
        for k, H in enumerate(decompose(V, F, p.get("collision", "auto"))):
            write_obj(os.path.join(out_dir, "meshes", f"{name}_col{k}.obj"), np.asarray(H) - o)
            assets.append(f'    <mesh name="{name}_col{k}" file="meshes/{name}_col{k}.obj"/>')
            g.append(f'<geom name="{name}_col{k}" type="mesh" mesh="{name}_col{k}" density="0" group="3" rgba="0.85 0.3 0.3 0.35"/>')
        geoms[name] = g
    sites = {}
    for sn, s in (M.get("sites") or {}).items():
        z = s.get("zaxis")
        sites.setdefault(s["part"], []).append(f'<site name="{sn}" pos="{_f(np.asarray(s["pos"], float) - origin[s["part"]])}"'
                                               + (f' zaxis="{_f(z)}"' if z is not None else "") + ' size="0.005"/>')
    order = []
    dmp, arm = M.get("joint_damping", 0.3), M.get("armature", 0.002)

    def body(n, parent, ind):
        pad = " " * ind
        jn = child.get(n)
        lines = [f'{pad}<body name="{n}" pos="{_f(origin[n] - origin[parent])}">']
        if jn is not None:
            j = joints[jn]
            ax = np.asarray(j["axis"], float)
            ax = ax / np.linalg.norm(ax)
            order.append(jn)
            lines.append(f'{pad}  <joint name="{jn}" type="hinge" pos="0 0 0" axis="{_f(ax)}" range="{j["range"][0]:.6f} {j["range"][1]:.6f}" '
                         f'damping="{dmp}" armature="{arm}"/>')
        lines += [pad + "  " + g for g in geoms[n] + sites.get(n, [])]
        for k in sorted(kids.get(n, [])):
            lines += body(joints[k]["child"], n, ind + 2)
        lines.append(f"{pad}</body>")
        return lines
    tree = [f'    <body name="{root}" pos="0 0 0">'] + ["      " + g for g in geoms[root] + sites.get(root, [])]
    for k in sorted(kids.get(root, [])):
        tree += body(joints[k]["child"], root, 6)
    tree.append("    </body>")
    A, per = M.get("actuator") or {}, M.get("actuators") or {}
    acts = []
    for jn in order:
        a = {"kp": 20.0, "kv": 1.0, "forcerange": None, **A, **per.get(jn, {})}
        lo, hi = joints[jn]["range"]
        fr = f' forcerange="{a["forcerange"][0]:g} {a["forcerange"][1]:g}"' if a.get("forcerange") else ""
        acts.append(f'    <position name="{jn}" joint="{jn}" kp="{a["kp"]:g}" kv="{a["kv"]:g}" ctrlrange="{lo:.6f} {hi:.6f}"{fr}/>')
    cam = M["camera"]
    W, H = (int(x) for x in cam.get("size", (640, 480)))
    keys = []
    for kn, q in (M.get("keyframes") or {}).items():
        v = " ".join(f"{float(q.get(jn, 0.0)):.6f}" for jn in order)
        keys.append(f'    <key name="{kn}" qpos="{v}" ctrl="{v}"/>')
    xml = [f'<mujoco model="{M.get("name", "robot")}">', '  <compiler angle="radian" meshdir="."/>',
           f'  <option timestep="{M.get("timestep", 0.002)}" integrator="implicitfast"/>',
           f'  <visual><global offwidth="{max(W, 640)}" offheight="{max(H, 480)}"/><headlight ambient="0.35 0.35 0.35"/></visual>',
           "  <asset>",
           '    <texture name="grid" type="2d" builtin="checker" rgb1="0.82 0.82 0.82" rgb2="0.74 0.74 0.74" width="256" height="256"/>',
           '    <material name="floor" texture="grid" texrepeat="8 8"/>'] + assets + ["  </asset>", "  <worldbody>",
           '    <geom name="floor" type="plane" size="2 2 0.05" material="floor"/>',
           '    <light name="key" pos="0.5 -0.6 1.5" dir="-0.3 0.4 -1" diffuse="0.8 0.8 0.8"/>',
           f'    <camera name="{cam["name"]}" pos="{_f(cam["pos"])}" xyaxes="{_f(cam["xaxis"])} {_f(cam["yaxis"])}" fovy="{float(cam["fovy"]):.6f}"/>'] + \
        tree + ["  </worldbody>", "  <actuator>"] + acts + ["  </actuator>"] + (["  <keyframe>"] + keys + ["  </keyframe>"] if keys else []) + ["</mujoco>"]
    path = os.path.join(out_dir, "scene.xml")
    with open(path, "w") as fh:
        fh.write("\n".join(xml) + "\n")
    return path


def camera_lookat(name, eye, target, up=(0, 0, 1), fovy_deg=None, fovx_deg=None, size=(640, 480)):
    """Camera dict from eye / target / up. Give fovy_deg (vertical) or fovx_deg (horizontal, converted with size)."""
    eye, target, up = (np.asarray(v, float) for v in (eye, target, up))
    fwd = (target - eye) / np.linalg.norm(target - eye)
    right = np.cross(fwd, up)
    right /= np.linalg.norm(right)
    upv = np.cross(right, fwd)
    W, H = size
    if fovy_deg is None:
        fovy_deg = math.degrees(2 * math.atan(math.tan(math.radians(fovx_deg) / 2) * H / W))
    return {"name": name, "pos": eye.tolist(), "xaxis": right.tolist(), "yaxis": upv.tolist(), "fovy": float(fovy_deg), "size": [W, H]}


if __name__ == "__main__" and len(sys.argv) == 4 and sys.argv[1] == "--decompose":
    z = np.load(sys.argv[2])
    hs = _decompose_here(np.asarray(z["V"], float), np.asarray(z["F"], int), str(z["mode"]))
    np.savez(sys.argv[3], **{f"h{i}": h for i, h in enumerate(hs)})
    print(json.dumps({"n": len(hs)}))
