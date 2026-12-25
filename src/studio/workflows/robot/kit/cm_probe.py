# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Source side of the cm chain (CAD script): import the exporter, call its describe(), return the MODEL as plain JSON
(metres, radians). Used cold by kit-pair (`python3 cm_probe.py <exporter> <out.json>`) and, unchanged, inside the
studio's resident CAD kernel."""
import importlib.util
import json
import sys
import time
import traceback
from pathlib import Path

import numpy as np


def _plain(x):
    if isinstance(x, dict):
        return {str(k): _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    if isinstance(x, np.ndarray):
        return _plain(x.tolist())
    if isinstance(x, (np.floating,)):
        return float(x)
    if isinstance(x, (np.integer,)):
        return int(x)
    return x


def forget_workspace_modules(root):
    """Drop modules loaded from the workspace (exporter helpers, CAD script) so edits on disk are picked up."""
    root = str(Path(root).resolve())
    for k, m in list(sys.modules.items()):
        f = getattr(m, "__file__", None) or ""
        if f and str(Path(f).resolve()).startswith(root):
            del sys.modules[k]


def describe_json(exporter, root=None):
    t0 = time.time()
    exporter = Path(exporter).resolve()
    forget_workspace_modules(root or exporter.parent)
    try:
        spec = importlib.util.spec_from_file_location("kit_exporter_probe", exporter)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if not hasattr(mod, "describe"):
            return {"ok": False, "error": f"{exporter.name} has no describe() (the kit renders the source through it)"}
        M = mod.describe()
        keep = {k: M.get(k) for k in ("name", "parts", "joints", "sites", "camera")}
        for p in (keep.get("parts") or {}).values():
            for k in [k for k in p if k not in ("V", "F", "rgba", "density")]:
                p.pop(k)
        return {"ok": True, "model": _plain(keep), "secs": round(time.time() - t0, 2)}
    except BaseException:  # noqa
        return {"ok": False, "error": traceback.format_exc(limit=5)[-1500:]}


if __name__ == "__main__":
    r = describe_json(sys.argv[1], sys.argv[3] if len(sys.argv) > 3 else None)
    Path(sys.argv[2]).write_text(json.dumps(r))
