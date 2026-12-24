# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Chain kit core, shared by the command line (kit/kitcli.py: `kit-init`, `kit-export`, `kit-pair`, cold engines per call) and
the MCP server (harness/studio_f1.py: `chain_start`, auto-sync, `look`, resident Blender + Chromium). Both import THIS module
for the templates, the export + probe, the fact lines and the side-by-side sheet layout, so for the same files they
return pixel-identical sheets and text-identical facts.

Chains (picked by the source file's extension):
  bt  .blend    -> exporter .py run as `blender -b <source> --python <exporter>` -> .glb  -> Three.js page
  ap  .aseprite -> exporter .sh run as `sh <exporter>`                         -> .png + .json atlas -> p5 page
Facts (<= 10 lines) = what a user checks across the hand-off: export status, object / frame counts, size, motion
timing / durations, cameras (incl. the page's window.cameraNames), textures / layers visible on each side at the shown
times, page errors. No task knowledge: everything is read from the files and the renders.
env: BLENDER, ASEPRITE (engine binaries; default on PATH)."""
import colorsys
import json
import math
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
TPL = HERE / "templates"
CFG_NAME = ".chainkit.json"
MAX_SIDE, LABEL_H, GAP = 1600, 22, 6
SKIP_DIRS = {".claude", "node_modules", "__pycache__", ".git", "outputs"}


def blender_bin():
    return os.environ.get("BLENDER", "blender")


def aseprite_bin():
    return os.environ.get("ASEPRITE", "aseprite")


def chain_of(source):
    ext = Path(source).suffix.lower()
    if ext == ".blend":
        return "bt"
    if ext in (".aseprite", ".ase"):
        return "ap"
    raise ValueError(f"source must be a .blend or .aseprite file: {source}")


def _abs(root, p):
    p = Path(p).expanduser()
    return (p if p.is_absolute() else Path(root) / p).resolve()


def _rel(root, p):
    try:
        return Path(p).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return str(p)


def _relpath(p, start):
    return Path(os.path.relpath(p, start)).as_posix()


def fmt_t(t):
    return f"t={t:.2f} s" if abs(t - round(t, 2)) < 1e-9 else f"t={t:g} s"


# ---------------------------------------------------------------------------------------------------- init (templates)
def find_vendor(root, rel_file):
    """URL path (served root = workspace) of a vendored library file, e.g. three/build/three.module.js."""
    root = Path(root).resolve()
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in SKIP_DIRS and not d.startswith("."))
        cand = Path(dp) / rel_file
        if cand.is_file():
            return "/" + _rel(root, cand)
    return None


def init(root, source, exporter, target, asset=None, from_file=None):
    """Write the generic exporter and page template (never overwrites), copy from_file -> source if the source does
    not exist, record the chain in <root>/.chainkit.json. -> (lines, cfg)."""
    root = Path(root).resolve()
    chain = chain_of(source)
    S, E, T = _abs(root, source), _abs(root, exporter), _abs(root, target)
    want = {"bt": (".py", ".glb"), "ap": (".sh", ".png")}[chain]
    if E.suffix.lower() != want[0]:
        raise ValueError(f"exporter for a {S.suffix} source must be a {want[0]} script: {exporter}")
    if T.suffix.lower() not in (".html", ".htm"):
        raise ValueError(f"target must be the page's .html file: {target}")
    A = _abs(root, asset) if asset else T.parent / (S.stem + want[1])
    if A.suffix.lower() != want[1]:
        raise ValueError(f"asset for this chain must be a {want[1]} file: {asset}")
    lines = []
    if not S.exists():
        if from_file:
            F = _abs(root, from_file)
            if not F.is_file():
                raise ValueError(f"from_file not found: {from_file}")
            S.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(F, S)
            lines.append(f"copied {_rel(root, F)} -> {_rel(root, S)}")
        else:
            lines.append(f"source {_rel(root, S)} does not exist yet (create it before exporting)")
    elif from_file:
        lines.append(f"kept existing {_rel(root, S)} (from_file not copied)")
    subs = {}
    if chain == "bt":
        subs["__ASSET_REL__"] = _relpath(A, S.parent)
        tpl = [(TPL / "bt/export_viewer.py", E, dict(subs))]
        three = find_vendor(root, "three/build/three.module.js")
        url = three[: -len("/build/three.module.js")] if three else "/vendor/three"
        if not three:
            lines.append("no vendored three/build/three.module.js found under the workspace: fix the import map in the page")
        page = {"__THREE_URL__": url, "__ASSET_REL__": "./" + _relpath(A, T.parent)}
        tpl += [(TPL / "bt/viewer/index.html", T, page), (TPL / "bt/viewer/viewer.js", T.parent / "viewer.js", page)]
    else:
        J = A.with_suffix(".json")
        tpl = [(TPL / "ap/export_atlas.sh", E, {"__SOURCE_REL__": _relpath(S, E.parent), "__PNG_REL__": _relpath(A, E.parent),
                                                "__JSON_REL__": _relpath(J, E.parent)})]
        p5 = find_vendor(root, "p5/p5.min.js") or find_vendor(root, "p5.min.js")
        if not p5:
            lines.append("no vendored p5.min.js found under the workspace: fix the script tag in the page")
        page = {"__P5_URL__": p5 or "/vendor/p5/p5.min.js", "__PNG_REL__": _relpath(A, T.parent), "__JSON_REL__": _relpath(J, T.parent)}
        tpl += [(TPL / "ap/game/index.html", T, page), (TPL / "ap/game/sketch.js", T.parent / "sketch.js", page)]
    for src, dst, sub in tpl:
        if dst.exists():
            lines.append(f"kept existing {_rel(root, dst)}")
            continue
        txt = src.read_text()
        for k, v in sub.items():
            txt = txt.replace(k, v)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(txt)
        if dst.suffix == ".sh":
            dst.chmod(0o755)
        lines.append(f"wrote {_rel(root, dst)} (template)")
    cfg = {"chain": chain, "source": _rel(root, S), "exporter": _rel(root, E), "target": _rel(root, T), "asset": _rel(root, A)}
    (root / CFG_NAME).write_text(json.dumps(cfg, indent=1))
    lines.insert(0, f"chain {chain}: {cfg['source']} -> {cfg['exporter']} -> {cfg['asset']} -> {cfg['target']}")
    return lines, cfg


def load_cfg(root):
    p = Path(root) / CFG_NAME
    if not p.is_file():
        raise FileNotFoundError(f"no {CFG_NAME} in {root}: run kit-init first")
    return json.loads(p.read_text())


def edit_block_hint(cfg):
    return ("page template: set the EDIT block in " +
            (f"{Path(cfg['target']).parent.as_posix()}/viewer.js (canvas size, background, loop/hold, lights)" if cfg["chain"] == "bt"
             else f"{Path(cfg['target']).parent.as_posix()}/sketch.js (canvas size, scale, background, sprite anchor)"))


# ---------------------------------------------------------------------------------------------------- export + probe
def _mtime(p):
    try:
        return os.stat(p).st_mtime_ns
    except OSError:
        return None


def export(root, cfg, env=None):
    """Run the chain's exporter exactly as a user would and probe both ends. -> dict (facts input + log fields)."""
    root = Path(root).resolve()
    S, E, A = _abs(root, cfg["source"]), _abs(root, cfg["exporter"]), _abs(root, cfg["asset"])
    env = dict(env or os.environ)
    t0 = time.time()
    ex = {"chain": cfg["chain"], "ok": False, "err_tail": None, "probe": None, "asset_info": None, "asset_rewritten": False}
    if not S.is_file() or not E.is_file():
        ex["err_tail"] = f"missing {'source ' + cfg['source'] if not S.is_file() else 'exporter ' + cfg['exporter']}"
        ex["secs"] = round(time.time() - t0, 2)
        ex["cmd_text"] = ""
        return ex
    J = A.with_suffix(".json")
    before = (_mtime(A), _mtime(J))
    with tempfile.TemporaryDirectory(prefix="kit_exp_", dir=env.get("TMPDIR")) as td:
        if cfg["chain"] == "bt":
            ex["cmd_text"] = f"blender -b {cfg['source']} --python {cfg['exporter']}"
            pj = Path(td) / "probe.json"
            env["KIT_PROBE_OUT"] = str(pj)
            try:
                p = subprocess.run([blender_bin(), "-b", str(S), "--python-exit-code", "1", "--python", str(HERE / "probe_blend.py"),
                                    "--python", str(E)], cwd=root, capture_output=True, text=True, timeout=300, env=env,
                                   stdin=subprocess.DEVNULL)
                out, rc = p.stdout + p.stderr, p.returncode
            except subprocess.TimeoutExpired:
                out, rc = "export timed out after 300 s", -9
            ex["probe"] = json.loads(pj.read_text()) if pj.is_file() else None
            ok = rc == 0 and "Traceback" not in out
        else:
            ex["cmd_text"] = f"sh {cfg['exporter']}"
            try:
                ex["probe"] = aseprite_probe(S, Path(td))
            except Exception as e:  # noqa
                ex["probe"] = None
                ex["probe_error"] = str(e)[:300]
            try:
                p = subprocess.run(["sh", str(E)], cwd=root, capture_output=True, text=True, timeout=300, env=env,
                                   stdin=subprocess.DEVNULL)
                out, rc = p.stdout + p.stderr, p.returncode
            except subprocess.TimeoutExpired:
                out, rc = "export timed out after 300 s", -9
            ok = rc == 0
    ex["secs"] = round(time.time() - t0, 2)
    after = (_mtime(A), _mtime(J))
    ex["asset_rewritten"] = after[0] is not None and after[0] != before[0]
    if not ok:
        tail = [l for l in out.splitlines() if l.strip()][-6:]
        ex["err_tail"] = " | ".join(tail)[-500:]
    ex["ok"] = ok
    try:
        if cfg["chain"] == "bt" and A.is_file():
            pr = ex["probe"] or {}
            n = (pr.get("frame_end", 0) - pr.get("frame_start", 0)) if pr else 0
            ex["asset_info"] = glb_info(A, pr.get("fps") or 24.0, max(n, 0))
            ex["asset_kb"] = A.stat().st_size / 1024
        elif cfg["chain"] == "ap" and A.is_file() and J.is_file():
            ex["asset_info"] = atlas_info(A, J)
            ex["asset_kb"] = A.stat().st_size / 1024
    except Exception as e:  # noqa
        ex["asset_error"] = f"{type(e).__name__}: {e}"[:300]
    return ex


# ---------------------------------------------------------------------------------------------------- glTF reading
COMP = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
NORM = {5120: 127.0, 5121: 255.0, 5122: 32767.0, 5123: 65535.0}


def read_glb(path):
    b = Path(path).read_bytes()
    if b[:4] != b"glTF":
        raise ValueError("not a binary glTF (.glb)")
    n = int.from_bytes(b[12:16], "little")
    g = json.loads(b[20:20 + n])
    rest = b[20 + n:]
    binc = rest[8:8 + int.from_bytes(rest[0:4], "little")] if len(rest) >= 8 else b""
    return g, binc


def accessor(g, binc, i):
    a = g["accessors"][i]
    bv = g["bufferViews"][a["bufferView"]]
    dt = np.dtype(COMP[a["componentType"]])
    nc = NCOMP[a["type"]]
    off = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
    stride = bv.get("byteStride") or dt.itemsize * nc
    raw = np.frombuffer(binc, np.uint8, count=stride * (a["count"] - 1) + dt.itemsize * nc, offset=off)
    arr = np.lib.stride_tricks.as_strided(raw, shape=(a["count"], nc * dt.itemsize), strides=(stride, 1)).copy()
    arr = arr.view(dt).reshape(a["count"], nc).astype(np.float64)
    if a.get("normalized") and a["componentType"] in NORM:
        arr = np.maximum(arr / NORM[a["componentType"]], -1.0)
    return arr


def quat_mat(q):
    x, y, z, w = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def trs_mat(t, r, s):
    m = np.eye(4)
    m[:3, :3] = quat_mat(r) * np.asarray(s)[None, :]
    m[:3, 3] = t
    return m


def _sample(times, vals, interp, t, path):
    if interp == "CUBICSPLINE":
        vals = vals.reshape(len(times), 3, -1)[:, 1, :]
    if t <= times[0]:
        return vals[0]
    if t >= times[-1]:
        return vals[-1]
    i = int(np.searchsorted(times, t, side="right") - 1)
    if interp == "STEP":
        return vals[i]
    u = (t - times[i]) / max(times[i + 1] - times[i], 1e-12)
    a, b = vals[i], vals[i + 1]
    if path == "rotation":
        if np.dot(a, b) < 0:
            b = -b
        q = a * (1 - u) + b * u
        return q / (np.linalg.norm(q) or 1.0)
    return a * (1 - u) + b * u


def glb_info(path, fps, n_frames):
    """Mesh / camera nodes, embedded images per mesh node, animation clip length, and per frame time k / fps
    (k = 0..n_frames): world AABB of all mesh nodes (Blender axes, metres) and each node's motion window."""
    g, binc = read_glb(path)
    nodes = g.get("nodes", [])
    names = [n.get("name", f"node{i}") for i, n in enumerate(nodes)]
    rest = []
    for n in nodes:
        if "matrix" in n:
            rest.append(("M", np.array(n["matrix"], float).reshape(4, 4).T))
        else:
            rest.append(("TRS", [np.array(n.get("translation", [0, 0, 0]), float), np.array(n.get("rotation", [0, 0, 0, 1]), float),
                                 np.array(n.get("scale", [1, 1, 1]), float)]))
    chans, clip = [], 0.0
    for an in g.get("animations", []):
        for c in an.get("channels", []):
            tgt = c.get("target", {})
            if "node" not in tgt or tgt.get("path") not in ("translation", "rotation", "scale"):
                continue
            s = an["samplers"][c["sampler"]]
            tm = accessor(g, binc, s["input"])[:, 0]
            vals = accessor(g, binc, s["output"])
            chans.append((tgt["node"], tgt["path"], tm, vals, s.get("interpolation", "LINEAR")))
            clip = max(clip, float(tm[-1]) if len(tm) else 0.0)
    scenes = g.get("scenes") or [{"nodes": [i for i in range(len(nodes)) if not any(i in m.get("children", []) for m in nodes)]}]
    roots = scenes[g.get("scene", 0)].get("nodes", [])
    mesh_nodes = [i for i, n in enumerate(nodes) if "mesh" in n]
    cam_nodes = [i for i, n in enumerate(nodes) if "camera" in n]
    boxes = {}
    for i in mesh_nodes:
        lo, hi = None, None
        for pr in g["meshes"][nodes[i]["mesh"]].get("primitives", []):
            acc = g["accessors"][pr["attributes"]["POSITION"]]
            if "min" in acc and "max" in acc:
                a, b = np.array(acc["min"], float), np.array(acc["max"], float)
                lo = a if lo is None else np.minimum(lo, a)
                hi = b if hi is None else np.maximum(hi, b)
        if lo is not None:
            boxes[i] = np.array([[x, y, z, 1.0] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])

    def world(t):
        loc = {}
        for i, (kind, v) in enumerate(rest):
            loc[i] = v if kind == "M" else [x.copy() for x in v]
        for ni, path, tm, vals, interp in chans:
            if rest[ni][0] == "TRS":
                loc[ni][("translation", "rotation", "scale").index(path)] = _sample(tm, vals, interp, t, path)
        W = {}

        def walk(i, parent):
            m = loc[i] if rest[i][0] == "M" else trs_mat(*loc[i])
            W[i] = parent @ m
            for c in nodes[i].get("children", []):
                walk(c, W[i])
        for r in roots:
            walk(r, np.eye(4))
        return W

    bbox, prev, first, last = {}, {}, {}, {}
    track = mesh_nodes + cam_nodes
    for k in range(n_frames + 1):
        W = world(k / fps)
        pts = [(W[i] @ boxes[i].T).T[:, :3] for i in mesh_nodes if i in boxes and i in W]
        if pts:
            p = np.concatenate(pts)
            p = np.stack([p[:, 0], -p[:, 2], p[:, 1]], 1)   # glTF +Y up -> Blender +Z up
            bbox[str(k)] = [p.min(0).round(5).tolist(), p.max(0).round(5).tolist()]
        for i in track:
            if i not in W:
                continue
            key = tuple(np.round(W[i][:3], 5).ravel())
            if i in prev and prev[i] != key:
                first.setdefault(i, k - 1)
                last[i] = k
            prev[i] = key
    textured = {}
    for i in mesh_nodes:
        imgs = set()
        for pr in g["meshes"][nodes[i]["mesh"]].get("primitives", []):
            if "material" in pr:
                m = g["materials"][pr["material"]]
                ti = (m.get("pbrMetallicRoughness", {}).get("baseColorTexture") or {}).get("index")
                if ti is not None:
                    src = g["textures"][ti].get("source")
                    if src is not None:
                        imgs.add(g["images"][src].get("name") or f"image{src}")
        if imgs:
            textured[names[i]] = sorted(imgs)
    return {"mesh": sorted(names[i] for i in mesh_nodes), "cameras": sorted(names[i] for i in cam_nodes),
            "animations": len(g.get("animations", [])), "clip": round(clip, 4), "bbox": bbox,
            "motion": {names[i]: [first[i] / fps, last[i] / fps] for i in first}, "textured": textured,
            "images": len(g.get("images", []))}


# ---------------------------------------------------------------------------------------------------- Aseprite reading
def aseprite_frames(src, td, layer=None):
    """Composite frames (all visible layers, untrimmed) via the Aseprite CLI. -> (frames RGBA uint8, meta json)."""
    td = Path(td)
    tag = "c" if layer is None else "l"
    cmd = [aseprite_bin(), "-b"] + (["--layer", layer] if layer else []) + [str(src), "--sheet", str(td / f"{tag}.png"),
                                                                             "--data", str(td / f"{tag}.json"), "--format", "json-array",
                                                                             "--sheet-type", "horizontal", "--list-tags", "--list-layers"]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    if not (td / f"{tag}.json").is_file():
        raise RuntimeError("Aseprite could not export the file: " + (p.stdout + p.stderr)[-400:])
    meta = json.loads((td / f"{tag}.json").read_text())
    sheet = np.asarray(Image.open(td / f"{tag}.png").convert("RGBA"))
    frames = []
    for f in meta["frames"]:
        r = f["frame"]
        frames.append(sheet[r["y"]:r["y"] + r["h"], r["x"]:r["x"] + r["w"]].copy())
    return frames, meta


def aseprite_probe(src, td):
    frames, meta = aseprite_frames(src, td)
    durs = [f["duration"] for f in meta["frames"]]
    layers = [l["name"] for l in meta["meta"].get("layers", []) if not l.get("group")]
    sl = Path(td) / "split"
    sl.mkdir(exist_ok=True)
    subprocess.run([aseprite_bin(), "-b", "--split-layers", str(src), "--save-as", str(sl / "L_{layer}_{frame}.png")],
                   capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    per = {}
    for name in layers:
        fs = []
        for i in range(len(frames)):
            p = sl / f"L_{name}_{i}.png"
            fs.append(np.asarray(Image.open(p).convert("RGBA")) if p.is_file() else None)
        per[name] = fs
    # colours each layer owns (opaque, used by no other layer in any frame)
    cols = {}
    for name, fs in per.items():
        s = set()
        for im in fs:
            if im is not None:
                s |= {tuple(c) for c in im[im[..., 3] == 255][:, :3].tolist()}
        cols[name] = s
    own = {n: sorted(c - set().union(*[cols[m] for m in cols if m != n])) for n, c in cols.items()}
    return {"size": [int(frames[0].shape[1]), int(frames[0].shape[0])] if frames else None, "n_frames": len(frames),
            "durations": durs, "tags": [(t["name"], t["from"], t["to"], t.get("direction")) for t in meta["meta"].get("frameTags", [])],
            "layers": layers, "exported_layers": [n for n in layers if any(x is not None for x in per[n])],
            "own_colours": {n: [list(c) for c in v[:6]] for n, v in own.items()}, "_frames": frames}


def atlas_info(png, js):
    d = json.loads(Path(js).read_text())
    fr = d.get("frames", [])
    items = fr if isinstance(fr, list) else list(fr.values())
    return {"n_frames": len(items), "durations": [f.get("duration") for f in items],
            "source_sizes": sorted({(f.get("sourceSize", {}).get("w"), f.get("sourceSize", {}).get("h")) for f in items}),
            "tags": [t.get("name") for t in d.get("meta", {}).get("frameTags", [])],
            "trimmed": any(f.get("trimmed") for f in items)}


def frame_at(durs, t):
    cyc = sum(durs) or 1
    ms = (t * 1000.0) % cyc
    acc = 0
    for i, d in enumerate(durs):
        if ms < acc + d:
            return i
        acc += d
    return len(durs) - 1


# ---------------------------------------------------------------------------------------------------- default view
def default_view(cfg, ex):
    pr = (ex or {}).get("probe") or {}
    if cfg["chain"] == "bt":
        cams = pr.get("cameras") or []
        cam = pr.get("scene_camera") if pr.get("scene_camera") in cams else (cams[0] if cams else None)
        d = (pr.get("frame_end", 1) - pr.get("frame_start", 1)) / (pr.get("fps") or 24.0)
        times = sorted({round(d * k / 3, 2) for k in range(4)}) if d > 0 else [0.0]
        return {"camera": cam, "times": times, "size": pr.get("render_size") or [800, 500], "crop": None, "scale": None,
                "background": None}
    durs = pr.get("durations") or [100]
    acc, times = 0, []
    for d in durs[:8]:
        times.append(round((acc + d / 2) / 1000.0, 3))
        acc += d
    return {"camera": None, "times": times, "size": None, "crop": None, "scale": 4, "background": None}


def merge_view(base, **kw):
    v = dict(base)
    for k, x in kw.items():
        if x is not None:
            v[k] = x
    return v


def check_times(times, cap=8):
    if isinstance(times, str):
        try:
            times = [float(x) for x in times.replace(" ", "").split(",") if x != ""]
        except ValueError:
            times = None
    if not isinstance(times, list) or not times or len(times) > cap or not all(isinstance(t, (int, float)) for t in times):
        raise ValueError(f"times must be 1-{cap} numbers (seconds), e.g. 0,0.5,1.25")
    return [float(t) for t in times]


# ---------------------------------------------------------------------------------------------------- tiles + sheet
def ase_tiles(frames, durs, times, scale, background):
    """Source tiles for ap: the frame shown at each time, enlarged `scale` x nearest over `background` (default a light
    checkerboard) -- the `aseprite` look."""
    out = []
    for t in times:
        k = frame_at(durs, t)
        im = Image.fromarray(frames[k], "RGBA")
        big = im.resize((im.width * scale, im.height * scale), Image.NEAREST)
        if background:
            bg = Image.new("RGBA", big.size, background)
        else:
            bg = Image.new("RGBA", big.size, (236, 236, 236, 255))
            dr = ImageDraw.Draw(bg)
            for y in range(0, big.height, 8):
                for x in range(0, big.width, 8):
                    if (x // 8 + y // 8) % 2:
                        dr.rectangle([x, y, x + 7, y + 7], fill=(205, 205, 205, 255))
        bg.alpha_composite(big)
        out.append((bg.convert("RGB"), f"source {fmt_t(t)} | frame {k + 1}"))
    return out


def crop_tile(im, crop):
    x, y, w, h = (int(v) for v in crop)
    im = im.crop((x, y, x + w, y + h))
    k = max(1, math.ceil(240 / max(w, h)))
    if k > 1:
        im = im.resize((im.width * k, im.height * k), Image.NEAREST)
    return im, k


def _font():
    try:
        return ImageFont.load_default(size=15)
    except Exception:  # noqa
        return ImageFont.load_default()


def grid_dims(n):
    cols = n if n <= 4 else (3 if n in (5, 6, 9) else 4)
    return cols, math.ceil(n / cols)


def sheet_scale(tiles):
    cols, rows = grid_dims(len(tiles))
    fw, fh = max(i.width for i in tiles), max(i.height for i in tiles)
    w, h = cols * fw + (cols - 1) * GAP, rows * (fh + LABEL_H) + (rows - 1) * GAP
    return min(1.0, MAX_SIDE / max(w, h))


def scaled(tiles, s, nearest=False):
    if s >= 1:
        return tiles
    return [i.resize((max(1, round(i.width * s)), max(1, round(i.height * s))), Image.NEAREST if nearest else Image.LANCZOS)
            for i in tiles]


def compose(rows_of_tiles, cols):
    fw = max(i.width for r in rows_of_tiles for i, _ in r)
    hs = [max(i.height for i, _ in r) for r in rows_of_tiles]
    W = cols * fw + (cols - 1) * GAP
    H = sum(h + LABEL_H for h in hs) + GAP * (len(hs) - 1)
    sheet = Image.new("RGB", (W, H), (255, 255, 255))
    dr, font = ImageDraw.Draw(sheet), _font()
    y = 0
    for r, h in zip(rows_of_tiles, hs):
        for k, (im, lab) in enumerate(r):
            x = k * (fw + GAP)
            dr.rectangle([x, y, x + fw - 1, y + LABEL_H - 1], fill=(30, 30, 30))
            dr.text((x + 6, y + 3), lab, fill=(255, 255, 255), font=font)
            sheet.paste(im, (x, y + LABEL_H))
        y += h + LABEL_H + GAP
    return sheet


def _fit(img, wh):
    if img.size == tuple(wh):
        return img
    w, h = wh
    r = min(w / img.width, h / img.height)
    im = img.resize((max(1, round(img.width * r)), max(1, round(img.height * r))), Image.LANCZOS)
    if im.size == (w, h):
        return im
    c = Image.new("RGB", (w, h), (0, 0, 0))
    c.paste(im, ((w - im.width) // 2, (h - im.height) // 2))
    return c


def pair_sheet(chain, stiles, ttiles, crop=None):
    """ONE image: per block of <= 4 times, the source row above the target row (pair layout). bt: target
    tiles fitted to the source tile size (aspect kept), both rows at one scale. ap: each row at its own scale
    (sprite frames nearest neighbour; a cropped target nearest neighbour)."""
    if chain == "bt" and stiles and ttiles:
        ttiles = [(_fit(i, stiles[0][0].size), l) for i, l in ttiles]
        s = sheet_scale([i for i, _ in stiles])
        ss = st = s
    else:
        ss = sheet_scale([i for i, _ in stiles]) if stiles else 1.0
        st = sheet_scale([i for i, _ in ttiles]) if ttiles else 1.0
    src = list(zip(scaled([i for i, _ in stiles], ss, chain == "ap"), [l for _, l in stiles]))
    tgt = list(zip(scaled([i for i, _ in ttiles], st, chain == "ap" and bool(crop)), [l for _, l in ttiles]))
    n = max(len(src), len(tgt))
    cols, nb = grid_dims(n)
    rows = []
    for b in range(nb):
        for r in (src, tgt):
            if r[b * cols:(b + 1) * cols]:
                rows.append(r[b * cols:(b + 1) * cols])
    return compose(rows, cols)


def target_tiles(frames, times, camera, crop):
    """frames = [(t, PIL)] from a page look -> labelled target tiles (crop applied)."""
    out = []
    for t, im in frames:
        lab = f"target {fmt_t(t)}" + (f" | {camera}" if camera else "")
        if crop:
            im, k = crop_tile(im, crop)
            if k > 1:
                lab += f" | crop x{k}"
        out.append((im, lab))
    return out


# ---------------------------------------------------------------------------------------------------- facts
def _hue_count(im, hue, tol=20.0):
    a = np.asarray(im.convert("RGB"), np.float32) / 255.0
    mx, mn = a.max(-1), a.min(-1)
    d = mx - mn
    s = np.where(mx > 0, d / np.maximum(mx, 1e-6), 0)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    h = np.zeros_like(mx)
    m = d > 1e-6
    rr = m & (mx == r)
    gg = m & (mx == g) & ~rr
    bb = m & ~rr & ~gg
    h[rr] = (60 * ((g - b)[rr] / d[rr])) % 360
    h[gg] = 60 * ((b - r)[gg] / d[gg]) + 120
    h[bb] = 60 * ((r - g)[bb] / d[bb]) + 240
    dh = np.abs((h - hue + 180) % 360 - 180)
    return int(((dh <= tol) & (s >= 0.3) & (mx >= 0.15) & m).sum())


def _colour_count(im, colours, tol=6):
    a = np.asarray(im.convert("RGB"), np.int16)
    n = 0
    for c in colours:
        n += int((np.abs(a - np.array(c, np.int16)).max(-1) <= tol).sum())
    return n


def _dims(bb):
    lo, hi = np.array(bb[0]), np.array(bb[1])
    return hi - lo, (hi + lo) / 2


def _close(a, b, tol_abs=0.002, tol_rel=0.01):
    return bool(np.all(np.abs(np.asarray(a) - np.asarray(b)) <= np.maximum(tol_abs, tol_rel * np.abs(np.asarray(a)))))


def facts(cfg, ex, page, sfull, tfull, view, export_only=False):
    """<= 10 fact lines. sfull / tfull = full-resolution source / target images at view['times'] (before the sheet's
    downscale; target uncropped); page = {"ok", "canvas", "camera_names", "errors"} from the page look.
    export_only (kit-export): only the export / file lines (nothing that needs a look)."""
    L = []
    asset = cfg["asset"] + (" + " + str(Path(cfg["asset"]).with_suffix(".json").as_posix()) if cfg["chain"] == "ap" else "")
    if ex is None:
        L.append("export: not run")
    elif ex.get("ok") and ex.get("asset_info"):
        L.append(f"export ok: {ex['cmd_text']} -> {asset} ({ex.get('asset_kb', 0):.1f} KB)")
    elif ex.get("ok"):
        L.append(f"export ran ({ex['cmd_text']}) but {asset} is missing or unreadable" + (f": {ex['asset_error']}" if ex.get("asset_error") else ""))
    else:
        L.append(f"export FAILED: {ex.get('cmd_text', '')}: {ex.get('err_tail')}")
    pr, ai = (ex or {}).get("probe") or {}, (ex or {}).get("asset_info") or {}
    times = view["times"]
    if cfg["chain"] == "bt":
        if pr and ai:
            mb, mg = set(pr["mesh"]), set(ai["mesh"])
            L.append(f"objects: .blend {len(mb)} mesh objects | GLB {len(mg)} mesh nodes" +
                     (" (match)" if mb == mg else f" MISMATCH: missing in GLB {sorted(mb - mg)}; extra in GLB {sorted(mg - mb)}"))
        cb, cg = pr.get("cameras"), ai.get("cameras")
        cp = page.get("camera_names") if page else None
        line = f"cameras: .blend {cb if cb is not None else '?'} | GLB {cg if cg is not None else '?'}" + ("" if export_only else f" | page cameraNames {cp if cp is not None else '?'}")
        miss = sorted(set(cb or []) - set(cp or [])) if cb is not None and cp is not None and not export_only else []
        missg = sorted(set(cb or []) - set(cg or [])) if cb is not None and cg is not None else []
        L.append(line + (f" MISMATCH: missing in GLB {missg}" if missg else "") + (f" MISMATCH: missing on the page {miss}" if miss else "")
                 + (" (match)" if not miss and not missg and cb is not None and cg is not None and (cp is not None or export_only) else ""))
        if pr.get("bbox") and ai.get("bbox"):
            parts = []
            nb = pr["frame_end"] - pr["frame_start"]
            for k, lab in ((0, "t=0"), (nb, f"t={nb / pr['fps']:.2f} (end)")):
                bb, bg = pr["bbox"].get(str(pr["frame_start"] + k)), ai["bbox"].get(str(k))
                if bb and bg:
                    db, cb_ = _dims(bb)
                    dg, cg_ = _dims(bg)
                    ok = _close(db, dg) and _close(cb_, cg_, 0.005, 0.0)
                    parts.append(f"{lab}: .blend {'x'.join(f'{v:.3f}' for v in db)} | GLB {'x'.join(f'{v:.3f}' for v in dg)}"
                                 + ("" if ok else " MISMATCH" + ("" if _close(db, dg) else " size") + ("" if _close(cb_, cg_, 0.005, 0.0) else " position")))
            L.append("size W x D x H m (Blender axes) " + "; ".join(parts))
        if pr:
            clip_b = (pr["frame_end"] - pr["frame_start"]) / pr["fps"]
            mv = []
            names = sorted(set(pr.get("motion", {})) | set(ai.get("motion", {})))
            tol = 1.01 / pr["fps"]
            for n in names:
                a, b = pr.get("motion", {}).get(n), ai.get("motion", {}).get(n)
                fa = f"{a[0]:.2f}-{a[1]:.2f}" if a else "static"
                fb = f"{b[0]:.2f}-{b[1]:.2f}" if b else "static"
                bad = (a is None) != (b is None) or (a and b and (abs(a[0] - b[0]) > tol or abs(a[1] - b[1]) > tol))
                mv.append(f"{n} {fa} | {fb}" + (" MISMATCH" if bad else ""))
            L.append(f"motion (s, .blend | GLB): clip {clip_b:.2f} | " + (f"{ai.get('clip', 0):.2f} ({ai.get('animations', 0)} animation{'s' if ai.get('animations', 0) != 1 else ''})" if ai else "?")
                     + ("; " + "; ".join(mv[:6]) + (f"; +{len(mv) - 6} more" if len(mv) > 6 else "") if mv else "; nothing moves"))
        for tx in (pr.get("textures") or [])[:2]:
            on_glb = sorted(n for n in tx["objects"] if ai.get("textured", {}).get(n))
            head = f"texture {tx['file']} on {', '.join(tx['objects'])}: GLB textured {on_glb or 'none'}"
            if tx.get("hue") is not None and sfull and tfull and not export_only:
                cs = [_hue_count(i, tx["hue"]) for i in sfull]
                ct = [_hue_count(i, tx["hue"]) for i in tfull]
                head += (f"; {tx['colour']} px at the shown times: source {'/'.join(map(str, cs))} | target {'/'.join(map(str, ct))}")
            L.append(head)
    else:
        if pr and ai:
            same = pr["durations"] == ai["durations"]
            L.append(f"frames: .aseprite {pr['n_frames']} (durations {'/'.join(map(str, pr['durations']))} ms, cycle {sum(pr['durations'])} ms)"
                     f" | atlas {ai['n_frames']} (durations {'/'.join(map(str, ai['durations']))})" + (" (match)" if same and pr['n_frames'] == ai['n_frames'] else " MISMATCH"))
            tg = [t[0] for t in pr["tags"]]
            L.append(f"tags: .aseprite {[f'{t[0]} {t[1] + 1}-{t[2] + 1} {t[3]}' for t in pr['tags']]} | atlas {ai['tags']}" +
                     (" (match)" if tg == ai["tags"] else " MISMATCH"))
            ss = [list(s) for s in ai["source_sizes"]]
            L.append(f"size: sprite {pr['size'][0]}x{pr['size'][1]} | atlas sourceSize {', '.join(f'{a}x{b}' for a, b in ss)}" +
                     (" (match)" if ss == [pr["size"]] else " MISMATCH") + ("; atlas frames trimmed" if ai["trimmed"] else ""))
        if pr and not export_only:
            ks = [frame_at(pr["durations"], t) for t in times]
            L.append("shown: " + ", ".join(f"{fmt_t(t)} -> frame {k + 1}" for t, k in zip(times, ks)))
            L.append(f"layers (bottom -> top): {', '.join(pr['layers'])}" +
                     ("" if pr["exported_layers"] == pr["layers"] else f"; not exported (hidden?): {sorted(set(pr['layers']) - set(pr['exported_layers']))}"))
            for name in [n for n in reversed(pr["layers"]) if n in pr["exported_layers"]][:3]:
                cols = pr["own_colours"].get(name) or []
                if not cols:
                    L.append(f"layer {name}: no colour of its own (semi-transparent or shared): not traced")
                    continue
                hexs = ",".join("#%02X%02X%02X" % tuple(c) for c in cols[:2])
                src_yes = []
                for k in ks:
                    fr = pr["_frames"][k]
                    a = fr[fr[..., 3] == 255][:, :3]
                    src_yes.append("yes" if any((a == np.array(c)).all(-1).any() for c in cols) else "no")
                tgt_yes = ["yes" if _colour_count(im, cols) >= 4 else "no" for im in (tfull or [])]
                L.append(f"layer {name} ({hexs}) at the shown times: source {' '.join(src_yes)} | target {' '.join(tgt_yes) or '?'}")
    if export_only:
        pass
    elif page is None:
        L.append("page: not looked at")
    elif not page.get("ok"):
        L.append(f"page FAILED: {'; '.join(page.get('errors') or [])[:400]}")
    else:
        cv = page.get("canvas")
        errs = page.get("errors") or []
        L.append(f"page: renderAt ok, canvas {cv[0]}x{cv[1]}" if cv else "page: renderAt ok")
        L[-1] += f", {len(errs)} errors" + (f": {'; '.join(errs[:2])[:300]}" if errs else "")
    return L[:10]


def page_info(reply_ok, canvas, names, errors, console):
    errs = list(dict.fromkeys(list(errors or []) + [c for c in (console or []) if c.startswith("error")]))
    return {"ok": bool(reply_ok), "canvas": canvas, "camera_names": names, "errors": errs}
