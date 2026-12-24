# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Only the colour and IFC measurements used by aec_look, from dom/aec/tasks/shared/aeccheck.py."""
import json
import os
import subprocess
from pathlib import Path

import numpy as np

COUNT_CLASSES = ["IfcBuildingStorey", "IfcWall", "IfcSlab", "IfcRoof", "IfcColumn", "IfcWindow", "IfcDoor", "IfcSpace",
                 "IfcOpeningElement"]


def hex_rgb(h):
    h = h.lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], float)


def lab(rgb):
    c = np.asarray(rgb, float) / 255.0
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    M = np.array([[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.0721750], [0.0193339, 0.1191920, 0.9503041]])
    xyz = c @ M.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 216 / 24389, np.cbrt(xyz), (24389 / 27 * xyz + 16) / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def delta_e(a, b):
    return np.linalg.norm(lab(a) - lab(b), axis=-1)


def capture(site, png, view, query=""):
    """A cold preview sends one request through the same browser as the live tool."""
    browser = Path(__file__).resolve().parents[1] / "tools/studio_browser.mjs"
    request = {"out": str(png), "size": view["image"], "query": query}
    try:
        p = subprocess.run([os.environ.get("STUDIO_NODE") or "node", str(browser), str(site)],
                           input=json.dumps(request) + "\n", capture_output=True, text=True, timeout=150)
        replies = [json.loads(line) for line in p.stdout.splitlines() if line.startswith("{")]
        if len(replies) < 2 or p.returncode:
            return {"error": f"no screenshot rc={p.returncode}: {p.stderr[-500:]}"}
        return replies[-1]
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return {"error": f"capture failed: {e}"}
