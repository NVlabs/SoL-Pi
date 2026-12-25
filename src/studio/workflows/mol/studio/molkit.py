# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""SoL-Studio mol kit: the PyMOL side (design truth + ray images of the stored views), the sheet and the fact lines.
Used by the resident studio (studio_mol.py: pymol_kernel.py + blender_server.py) and by the cold CLI mol_look.py, so
both give the same sheet and facts for the same files. The Blender side is molkit_bl.py.
No checker code: the studio's own comparisons (atom projection through the named cameras, colour areas)."""
import json
import re
from pathlib import Path

import numpy as np

SHOWN = 1 | 2 | 4 | 32 | 64 | 128      # PyMOL reps: sticks, spheres, surface, cartoon, ribbon, lines
W, H = 1600, 1200                       # projection size (4:3); sheet tiles are 400 x 300
TW, TH = 400, 300
R_VIEW = re.compile(r"^\s*view\s+(\w+)\s*,\s*store", re.M)
NOISE = re.compile(r"^(Fra:|Read blend|Blender quit|Saved:|Time:|Color management|Warning: region|\s*$|"
                   r"PyMOL>|Info:|Writing:|.*Remaining:|.*Sample \d|.*Denoising|.*Rendering|.*Synchroniz|.*Updating|"
                   r".*Loading render kernels|.*Building|.*Initializing|.*Waiting for render)")


def design_views(design_text):
    return R_VIEW.findall(design_text)


def pymol_truth(cmd, design, ray_dir=None):
    """Run the design (cwd = workspace) in a fresh PyMOL state -> atoms, colours, reps, views; ray each view (TW x TH)."""
    cmd.reinitialize()
    text = Path(design).read_text()
    cmd.do(f"@{design}")
    cmd.sync()
    L = []
    cmd.iterate("all", "L.append((chain, color, reps))", space={"L": L})
    xyz = cmd.get_coords("all")
    names = cmd.get_names("objects") or [""]
    T = {"n_atoms": len(L), "chain": [a[0] for a in L], "color": [a[1] for a in L], "reps": [int(a[2]) for a in L],
         "xyz": np.asarray(xyz if xyz is not None else np.zeros((0, 3)), float).round(3).tolist(),
         "color_rgb": {str(c): [float(x) for x in cmd.get_color_tuple(c)] for c in sorted(set(a[1] for a in L))},
         "color_name": {}, "fov": float(cmd.get("field_of_view")), "bg": cmd.get("bg_rgb"),
         "transparency": float(cmd.get("transparency", names[0])), "views": {}, "rays": {}}
    idx = {}
    for n, i in cmd.get_color_indices():
        idx.setdefault(int(i), n)
    T["color_name"] = {c: idx.get(int(c), c) for c in T["color_rgb"]}
    for v in design_views(text):
        cmd.view(v, "recall", animate=0)
        T["views"][v] = [float(x) for x in cmd.get_view()]
        if ray_dir:
            p = str(Path(ray_dir) / f"pymol_{v}.png")
            cmd.png(p, width=TW, height=TH, ray=1)
            T["rays"][v] = p
    return T


def pymol_px(T, v):
    """PyMOL view -> pixel positions of every atom at W x H (vertical field of view)."""
    vv = np.asarray(T["views"][v], float)
    R = vv[:9].reshape(3, 3).T
    pc = (np.asarray(T["xyz"]) - vv[12:15]) @ R.T + vv[9:12]
    f = np.tan(np.radians(T["fov"]) / 2) * -pc[:, 2]
    return np.c_[(pc[:, 0] / (f * W / H) + 1) / 2 * W, (1 - pc[:, 1] / f) / 2 * H]


def occ(px, cell=16):
    ok = (px[:, 0] >= 0) & (px[:, 0] < W) & (px[:, 1] >= 0) & (px[:, 1] < H)
    g = np.zeros((H // cell + 1, W // cell + 1), bool)
    q = (px[ok] // cell).astype(int)
    g[q[:, 1], q[:, 0]] = True
    return g


def colour_areas(img, pal):
    """Share of the image (TW x TH, RGB 0..1) nearest to each design colour by chroma (white / grey / dark excluded)."""
    a = np.asarray(img, float)
    mx, mn = a.max(-1), a.min(-1)
    c = a / (mx[..., None] + 1e-6)
    pc = pal / (pal.max(1, keepdims=True) + 1e-6)
    k = ((c[..., None, :] - pc) ** 2).sum(-1).argmin(-1)
    ok = (mx > 0.12) & (mx - mn > 0.10) & (mn <= 0.88)
    return [float(((k == i) & ok).mean()) for i in range(len(pal))]


def _tile(path):
    from PIL import Image
    if path and Path(path).is_file():
        return Image.open(path).convert("RGB").resize((TW, TH))
    return None


def build(T, P, ws, sync, previews=None):
    """-> (sheet PIL image or None, fact lines <= 10). T = pymol_truth, P = molkit_bl.probe (or None), sync = last
    make.sh result {ok, rc, secs, tail, regenerated}; previews = {view: png} when outputs/<view>.png is missing."""
    from PIL import Image, ImageDraw
    previews = previews or {}
    ws = Path(ws)
    views = list(T["views"])
    lines = []
    if sync:
        if not sync.get("ok") and sync.get("rc") is None:
            lines.append("make.sh: " + " | ".join(sync.get("tail") or []))
        elif sync.get("ok"):
            lines.append(f"make.sh: ok in {sync['secs']} s" + (f"; regenerated {', '.join(sync['regenerated'])}" if sync.get("regenerated") else
                                                               "; no output file changed"))
        else:
            lines.append(f"make.sh: FAILED (rc {sync.get('rc')}, {sync.get('secs')} s): " + " | ".join(sync.get("tail") or [])[-500:])
    shown = np.asarray(T["reps"], int) & SHOWN > 0
    xyz = np.asarray(T["xyz"])
    if P is None:
        lines.append("figure.blend: none yet")
    elif not P.get("ok"):
        lines.append("figure.blend: probe failed: " + str(P.get("error"))[-300:])
    else:
        tb = np.r_[xyz.min(0), xyz.max(0)] if len(xyz) else None
        dev = float(np.abs(np.asarray(P["bbox_A"]) - tb).max()) if P.get("bbox_A") and tb is not None else None
        same = P["n_atoms"] == T["n_atoms"]
        lines.append(f"atoms: Molecular Nodes {P['n_atoms']} in {len(P['mol_objects'])} object(s) / design {T['n_atoms']} "
                     f"({int(shown.sum())} shown){'' if same else ' MISMATCH'}; bbox offset "
                     + (f"{dev:.2f} A" if dev is not None else "n/a"))
        r = P["render"]
        lines.append(f"render: {r['engine']} {r.get('device', '')} {r['res'][0]}x{r['res'][1]} {r['res'][2]}% samples "
                     f"{r.get('samples')} fast_gi {r.get('fast_gi')} ao_node {r['ao_node']} view {r['view_transform']} "
                     f"world {r.get('world_rgb')}")
    lines.append(f"design: fov {T['fov']:.1f}, transparency {T['transparency']:.2f}, bg {T['bg']}, views {', '.join(views)}")
    keys = sorted({c for c, s in zip(T["color"], shown) if s})
    pal = np.array([T["color_rgb"][str(k)] for k in keys]) if keys else np.zeros((0, 3))
    rows = []
    chains = np.asarray(T["chain"])
    for v in views:
        mine = ws / "outputs" / f"{v}.png"
        right = _tile(mine) or _tile(previews.get(v))
        rows.append((v, _tile(T["rays"].get(v)), right, "outputs" if mine.is_file() else ("preview" if right else "none")))
        cam = (P or {}).get("cams", {}).get(v) if P and P.get("ok") else None
        if P and P.get("ok") and cam is None:
            lines.append(f"{v}: no camera named {v!r} (cameras: {', '.join(P.get('cameras', [])) or 'none'})")
            continue
        if cam is None:
            continue
        a, b = np.asarray(cam["px"]), pymol_px(T, v)
        ga, gb = occ(a[shown]), occ(b[shown])
        iou = float((ga & gb).sum() / max((ga | gb).sum(), 1))
        cerr = [float(np.linalg.norm(a[shown & (chains == c)].mean(0) - b[shown & (chains == c)].mean(0)))
                for c in sorted(set(chains[shown])) if (shown & (chains == c)).sum() >= 30]
        s = (f"{v}: camera lens {cam['lens']:.1f} {cam['sensor_fit']}, {cam['behind']} atoms behind; atom footprint overlap "
             f"with PyMOL {iou:.2f}, chain centres off by up to {max(cerr) if cerr else 0:.1f} px (of {W}x{H})")
        if right is not None and len(pal):
            ra = colour_areas(np.asarray(rows[-1][1], float) / 255, pal) if rows[-1][1] is not None else None
            ba = colour_areas(np.asarray(right, float) / 255, pal)
            if ra:
                s += "; colour area % pymol/blender " + " ".join(f"{T['color_name'].get(str(k), k)} {100 * x:.1f}/{100 * y:.1f}"
                                                                for k, x, y in zip(keys, ra, ba))
        lines.append(s)
    lines = lines[:10]
    if not rows:
        return None, lines
    sheet = Image.new("RGB", (2 * TW, (TH + 16) * len(rows)), "white")
    d = ImageDraw.Draw(sheet)
    for i, (v, left, right, src) in enumerate(rows):
        y = i * (TH + 16)
        d.text((4, y + 2), f"PyMOL design: {v}", fill=(0, 0, 0))
        d.text((TW + 4, y + 2), f"Blender camera {v} ({src})", fill=(0, 0, 0))
        for x, im in ((0, left), (TW, right)):
            if im is not None:
                sheet.paste(im, (x, y + 16))
            else:
                d.rectangle([x + 1, y + 17, x + TW - 2, y + TH + 14], outline=(200, 0, 0))
    return sheet, lines


def strip_log(text, n=8):
    """Last n lines of an engine log without progress noise."""
    keep = [l for l in (text or "").splitlines() if not NOISE.match(l)]
    return [l[:200] for l in keep[-n:]]


def dumps(T):
    return json.dumps(T)
