# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Joint-table forward kinematics shared by the chain kit (kit process) and kit/bm_probe.py (inside Blender).
Joint table = MODEL["joints"] of mjcf_writer.py: origin / axis in world coordinates at the home pose (metres), hinge."""
import math

import numpy as np


def rot(axis, ang):
    a = np.asarray(axis, float)
    a = a / np.linalg.norm(a)
    K = np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]], [-a[1], a[0], 0]])
    return np.eye(3) + math.sin(ang) * K + (1 - math.cos(ang)) * K @ K


def about(origin, axis, ang):
    """4x4: rotation by ang about the line through origin along axis."""
    T = np.eye(4)
    R = rot(axis, ang)
    o = np.asarray(origin, float)
    T[:3, :3] = R
    T[:3, 3] = o - R @ o
    return T


def part_transforms(parts, joints, q):
    """{part: 4x4 home -> posed world transform} for joint values q {joint: rad} (missing joints = 0)."""
    by_child = {j["child"]: n for n, j in joints.items()}
    out = {}

    def tf(p, seen=()):
        if p in out:
            return out[p]
        jn = by_child.get(p)
        if jn is None or p in seen:
            out[p] = np.eye(4)
            return out[p]
        j = joints[jn]
        T = tf(j["parent"], seen + (p,)) @ about(j["origin"], j["axis"], float(q.get(jn, 0.0)))
        out[p] = T
        return T
    for p in parts:
        tf(p)
    return out


def default_poses(joints):
    """home, every joint at 25 % and at 75 % of its range (the same three for every look without qpos)."""
    lo = {n: j["range"][0] for n, j in joints.items()}
    hi = {n: j["range"][1] for n, j in joints.items()}
    if not joints:
        return [{}]
    return [{}, {n: lo[n] + 0.25 * (hi[n] - lo[n]) for n in sorted(joints)}, {n: lo[n] + 0.75 * (hi[n] - lo[n]) for n in sorted(joints)}]
