# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Deterministic CPU software rasterizer (numpy only) for the CAD side of the cm chain.
Pinhole camera with the MuJoCo convention: the camera looks along its -Z, +Y is up, fovy = VERTICAL field of view
(degrees). Triangles are z-buffered per pixel centre; colour = flat Lambert (headlight + fixed key) over a constant
background. The same function returns a silhouette mask (pixel covered by any triangle).
The paired preview uses the RGB image for its source row.

render(meshes, cam, size) with
  meshes = [(V (n,3) float metres world, F (m,3) int, (r, g, b) 0..1)]
  cam    = {"pos": (3,), "xaxis": (3,), "yaxis": (3,), "fovy": deg}   (camera frame; -Z = forward = xaxis x yaxis negated)
  size   = (W, H)
-> (rgb uint8 (H, W, 3), mask bool (H, W))"""
import math

import numpy as np

BG = np.array([0.93, 0.93, 0.93])


def cam_from_lookat(eye, target, up=(0, 0, 1), fovy=45.0):
    eye, target, up = (np.asarray(x, float) for x in (eye, target, up))
    f = target - eye
    f /= np.linalg.norm(f)
    r = np.cross(f, up)
    if np.linalg.norm(r) < 1e-9:
        r = np.cross(f, [0, 1, 0])
    r /= np.linalg.norm(r)
    u = np.cross(r, f)
    return {"pos": eye, "xaxis": r, "yaxis": u, "fovy": float(fovy)}


def fovy_from_fovx(fovx_deg, w, h):
    return math.degrees(2 * math.atan(math.tan(math.radians(fovx_deg) / 2) * h / w))


def render(meshes, cam, size, background=None, shade=True):
    W, H = int(size[0]), int(size[1])
    pos = np.asarray(cam["pos"], float)
    X = np.asarray(cam["xaxis"], float)
    X = X / np.linalg.norm(X)
    Y = np.asarray(cam["yaxis"], float)
    Y = Y - X * (X @ Y)
    Y = Y / np.linalg.norm(Y)
    Z = np.cross(X, Y)                      # camera looks along -Z
    R = np.stack([X, Y, Z])                 # world -> camera rows
    fy = (H / 2.0) / math.tan(math.radians(cam["fovy"]) / 2.0)
    fx = fy                                  # square pixels
    cx, cy = W / 2.0, H / 2.0
    bg = np.asarray(background if background is not None else BG, float)
    img = np.empty((H, W, 3))
    img[:] = bg
    zbuf = np.full((H, W), np.inf)
    mask = np.zeros((H, W), bool)
    key = np.array([0.35, -0.45, 0.82])
    key /= np.linalg.norm(key)
    for V, F, col in meshes:
        V = np.asarray(V, float)
        F = np.asarray(F, np.int64)
        if not len(F):
            continue
        Vc = (V - pos) @ R.T                 # camera coords
        depth = -Vc[:, 2]                    # positive in front
        tri = Vc[F]                          # (m, 3, 3)
        n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        nn = np.linalg.norm(n, axis=1)
        ok = nn > 1e-18
        n[ok] /= nn[ok, None]
        # world-space normal for the key light, camera-space for the headlight (two-sided)
        nw = n @ R
        lam = np.abs(n[:, 2]) * 0.55 + np.clip(np.abs(nw @ key), 0, 1) * 0.35 + 0.18
        col = np.asarray(col, float)[:3]
        tcol = np.clip(col[None, :] * lam[:, None], 0, 1)
        d = depth[F]
        good = ok & (d.min(axis=1) > 1e-4)
        u = cx + fx * (Vc[:, 0] / np.maximum(depth, 1e-9))
        v = cy - fy * (Vc[:, 1] / np.maximum(depth, 1e-9))
        U, Vv = u[F], v[F]
        for i in np.nonzero(good)[0]:
            x0, x1 = U[i].min(), U[i].max()
            y0, y1 = Vv[i].min(), Vv[i].max()
            ix0, ix1 = max(int(math.floor(x0)), 0), min(int(math.ceil(x1)), W - 1)
            iy0, iy1 = max(int(math.floor(y0)), 0), min(int(math.ceil(y1)), H - 1)
            if ix0 > ix1 or iy0 > iy1:
                continue
            xs = np.arange(ix0, ix1 + 1) + 0.5
            ys = np.arange(iy0, iy1 + 1) + 0.5
            px, py = np.meshgrid(xs, ys)
            (ax, bx, cxx), (ay, by, cyy) = U[i], Vv[i]
            den = (by - cyy) * (ax - cxx) + (cxx - bx) * (ay - cyy)
            if abs(den) < 1e-12:
                continue
            w0 = ((by - cyy) * (px - cxx) + (cxx - bx) * (py - cyy)) / den
            w1 = ((cyy - ay) * (px - cxx) + (ax - cxx) * (py - cyy)) / den
            w2 = 1.0 - w0 - w1
            inside = (w0 >= -1e-9) & (w1 >= -1e-9) & (w2 >= -1e-9)
            if not inside.any():
                continue
            # perspective-correct depth: interpolate 1/z
            iz = w0 / d[i, 0] + w1 / d[i, 1] + w2 / d[i, 2]
            z = 1.0 / np.maximum(iz, 1e-12)
            sub = zbuf[iy0:iy1 + 1, ix0:ix1 + 1]
            win = inside & (z < sub)
            if not win.any():
                continue
            sub[win] = z[win]
            img[iy0:iy1 + 1, ix0:ix1 + 1][win] = tcol[i] if shade else col
            mask[iy0:iy1 + 1, ix0:ix1 + 1][win] = True
    return (np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8), mask
