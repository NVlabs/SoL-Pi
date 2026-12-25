# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Chain kit core for the robot chains, shared by the command line (kit/kitcli.py: `kit-init`, `kit-export`, `kit-pair`, cold
engines per call) and the MCP server (harness/studio_f2.py: `chain_start`, auto-sync, `look`, resident source engine + resident
MuJoCo). Both import THIS module for the templates, the export, the source probe results -> sheet tiles, the MuJoCo
side, the fact lines and the sheet layout, so for the same files they return pixel-identical sheets and text-identical
facts.

Chains (picked by the source file's extension):
  cm  .py     CAD script (build123d / CadQuery) -> exporter run as `python3 <exporter>`             -> MJCF -> MuJoCo
  bm  .blend  Blender file                      -> exporter run as `blender -b <source> --python <exporter>` -> MJCF -> MuJoCo
Source row: cm = the CAD parts (tessellated by the exporter's describe()) drawn by kit/raster.py (numpy z-buffer,
flat shading, MuJoCo camera convention); bm = Blender Workbench render (material colours). Both posed by the joint
table describe() reads from the source. MuJoCo row: MuJoCo's own renderer from the scene's camera of the same name.
Facts (<= 10 lines): export, joints (axes / ranges vs source), actuators + reach, masses, bounding box, collision
clearance at the shown poses, FK difference, colours, meshes, camera. No task knowledge: everything comes from the
files, describe() and MuJoCo."""
import json
import math
import os
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
TPL = HERE / "templates"
CFG_NAME = ".chainkit.json"
MAX_SIDE, LABEL_H, GAP = 1600, 22, 6
SRC_BG = (236, 236, 236)
import sys  # noqa: E402
sys.path.insert(0, str(HERE))
import kinematics as KIN  # noqa: E402
import raster  # noqa: E402


def blender_bin():
    return os.environ.get("BLENDER", "blender")


def python_bin():
    return os.environ.get("KIT_PYTHON", "python3")


def chain_of(source):
    ext = Path(source).suffix.lower()
    if ext == ".py":
        return "cm"
    if ext == ".blend":
        return "bm"
    raise ValueError(f"source must be a CAD script (.py) or a .blend file: {source}")


def _abs(root, p):
    p = Path(p).expanduser()
    return (p if p.is_absolute() else Path(root) / p).resolve()


def _rel(root, p):
    try:
        return Path(p).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return str(p)


# ---------------------------------------------------------------------------------------------------- init
def init(root, source, exporter, scene=None, from_file=None):
    """Write the generic exporter + mjcf_writer.py (never overwrite), copy from_file -> source if missing, save the
    chain config. -> (lines, cfg)."""
    root = Path(root).resolve()
    chain = chain_of(source)
    src, exp = _abs(root, source), _abs(root, exporter)
    if exp.suffix != ".py":
        raise ValueError("the exporter must be a .py file")
    if src == exp:
        raise ValueError("source and exporter must be different files")
    scn = _abs(root, scene) if scene else exp.parent / "mjcf/scene.xml"
    if scn.suffix != ".xml":
        raise ValueError("--scene must be an .xml path, e.g. outputs/mjcf/scene.xml")
    lines = []
    if from_file and not src.exists():
        ff = _abs(root, from_file)
        if not ff.is_file():
            raise ValueError(f"--from-file {from_file} does not exist")
        src.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ff, src)   # content only: the copy is writable even if the input is read-only
        lines.append(f"copied {_rel(root, ff)} -> {_rel(root, src)}")
    exp.parent.mkdir(parents=True, exist_ok=True)
    out_rel = os.path.relpath(scn.parent, exp.parent)
    if exp.exists():
        lines.append(f"kept existing {_rel(root, exp)}")
    else:
        t = (TPL / f"{chain}_export_mjcf.py").read_text().replace("__OUT_REL__", Path(out_rel).as_posix())
        t = t.replace("__CAD_REL__", Path(os.path.relpath(src, exp.parent)).as_posix())
        exp.write_text(t)
        lines.append(f"wrote {_rel(root, exp)} (template: fill its EDIT block)")
    w = exp.parent / "mjcf_writer.py"
    if w.exists():
        lines.append(f"kept existing {_rel(root, w)}")
    else:
        shutil.copy2(TPL / "mjcf_writer.py", w)
        lines.append(f"wrote {_rel(root, w)} (generic MODEL -> MJCF writer the exporter imports)")
    cfg = {"chain": chain, "source": _rel(root, src), "exporter": _rel(root, exp), "scene": _rel(root, scn)}
    (root / CFG_NAME).write_text(json.dumps(cfg, indent=1))
    run = (f"python3 {cfg['exporter']}" if chain == "cm" else f"blender -b {cfg['source']} --python {cfg['exporter']}")
    lines.append(f"chain {chain}: {cfg['source']} -> {cfg['exporter']} (run as `{run}`) -> {cfg['scene']}")
    return lines, cfg


def load_cfg(root):
    p = Path(root) / CFG_NAME
    if not p.exists():
        raise FileNotFoundError(f"no {CFG_NAME} in {root}: run kit-init first")
    return json.loads(p.read_text())


def edit_hint(cfg):
    return (f"next: finish the source, fill the EDIT block in {cfg['exporter']} (describe() is also what the sheet's "
            "source row is drawn from), then look at the pair")


# ---------------------------------------------------------------------------------------------------- export
def _mtime(p):
    try:
        return os.stat(p).st_mtime
    except OSError:
        return None


def export(root, cfg, env=None):
    """Run the exporter once, exactly as the user would. -> dict ok / secs / scene_rewritten / err_tail."""
    root = Path(root).resolve()
    exp, src, scn = (_abs(root, cfg[k]) for k in ("exporter", "source", "scene"))
    if not exp.is_file():
        return {"ok": False, "secs": 0.0, "scene_rewritten": False, "err_tail": f"no exporter {cfg['exporter']}"}
    if cfg["chain"] == "cm":
        cmd = [python_bin(), str(exp)]
    else:
        if not src.is_file():
            return {"ok": False, "secs": 0.0, "scene_rewritten": False, "err_tail": f"no source {cfg['source']}"}
        cmd = [blender_bin(), "-b", str(src), "--python-exit-code", "1", "--python", str(exp)]
    before = _mtime(scn)
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=900, env=env, stdin=subprocess.DEVNULL)
        rc, out = p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired:
        rc, out = -9, "exporter timed out (900 s)"
    secs = round(time.time() - t0, 2)
    after = _mtime(scn)
    ok = rc == 0 and "Traceback (most recent call last)" not in out and after is not None
    tail = ""
    if not ok:
        ls = [l.replace(str(root) + "/", "") for l in out.strip().splitlines() if l.strip() and not set(l.strip()) <= set("^~ ")]
        tb = max((i for i, l in enumerate(ls) if l.startswith("Traceback")), default=None)
        ls = ls[-6:] if tb is None else [ls[tb]] + ls[max(tb + 1, len(ls) - 5):]
        while len("\n".join(ls)) > 700 and len(ls) > 1:
            ls = ls[1:]
        tail = "\n".join(ls)[-700:]
    if rc == 0 and after is None:
        tail = (tail + f"\nexporter finished but {cfg['scene']} does not exist").strip()
    return {"ok": ok, "rc": rc, "secs": secs, "scene_rewritten": after is not None and after != before, "err_tail": tail}


# ---------------------------------------------------------------------------------------------------- poses
def parse_q(s, joints=None):
    """'pan=0.5,tilt=-0.2;pan=1' -> [{...}, {...}] (radians; 'home' = all zero)."""
    out = []
    for blk in [b.strip() for b in str(s).split(";") if b.strip()]:
        if blk.lower() == "home":
            out.append({})
            continue
        q = {}
        for kv in blk.split(","):
            k, _, v = kv.partition("=")
            k = k.strip()
            if not _ or not k:
                raise ValueError(f"bad pose {blk!r}: use joint=radians,joint=radians")
            if joints is not None and k not in joints:
                raise ValueError(f"unknown joint {k!r}; joints: {sorted(joints)}")
            q[k] = float(v)
        out.append(q)
    if not 1 <= len(out) <= 4:
        raise ValueError("give 1-4 poses")
    return out


def norm_poses(qpos, joints=None):
    """MCP look(qpos=...) -> the parse_q list form: dict, list of dicts, or the parse_q string. None / "" / [] -> None
    (= the default poses). joints given -> unknown joint names are an error."""
    if qpos is None or qpos == "" or qpos == []:
        return None
    if isinstance(qpos, str):
        return parse_q(qpos, joints)
    if isinstance(qpos, dict):
        qpos = [qpos]
    if not isinstance(qpos, list):
        raise ValueError("qpos must be {joint: radians}, a list of those, or 'j1=0.5,j2=-0.2;home'")
    out = []
    for q in qpos:
        if isinstance(q, str):
            out += parse_q(q, joints)
            continue
        if not isinstance(q, dict):
            raise ValueError("each pose must be {joint: radians}")
        bad = [k for k in q if joints is not None and k not in joints]
        if bad:
            raise ValueError(f"unknown joint(s) {bad}; joints: {sorted(joints)}")
        out.append({str(k): float(v) for k, v in q.items()})
    if not 1 <= len(out) <= 4:
        raise ValueError("give 1-4 poses")
    return out


def pose_label(q):
    if not q:
        return "home"
    return " ".join(f"{k}={v:+.2f}" for k, v in sorted(q.items()))


# ---------------------------------------------------------------------------------------------------- source tiles
def cm_source_tiles(model, poses):
    cam = model.get("camera") or {}
    W, H = (int(x) for x in cam.get("size") or (640, 480))
    parts = model.get("parts") or {}
    tiles = []
    for q in poses:
        T = KIN.part_transforms(parts, model.get("joints") or {}, q)
        meshes = []
        for n, p in parts.items():
            V = np.asarray(p["V"], float)
            Tn = T[n]
            meshes.append((V @ Tn[:3, :3].T + Tn[:3, 3], np.asarray(p["F"], int), tuple(p.get("rgba", (0.7, 0.7, 0.7))[:3])))
        rgb, _ = raster.render(meshes, cam, (W, H))
        tiles.append((Image.fromarray(rgb), f"source | {cam.get('name')} | {pose_label(q)}"))
    return tiles


def bm_source_tiles(pngs, poses, cam_name):
    tiles = []
    for f, q in zip(pngs, poses):
        im = Image.open(f).convert("RGBA")
        bg = Image.new("RGBA", im.size, SRC_BG + (255,))
        tiles.append((Image.alpha_composite(bg, im).convert("RGB"), f"source | {cam_name} | {pose_label(q)}"))
    return tiles


def cm_probe_cold(root, cfg, td):
    out = Path(td) / "cm_probe.json"
    p = subprocess.run([python_bin(), str(HERE / "cm_probe.py"), str(_abs(root, cfg["exporter"])), str(out), str(root)],
                       cwd=root, capture_output=True, text=True, timeout=900, stdin=subprocess.DEVNULL)
    if not out.exists():
        return {"ok": False, "error": "CAD probe failed: " + (p.stdout + p.stderr)[-600:]}
    return json.loads(out.read_text())


def bm_probe_cold(root, cfg, poses, td, camera=None):
    job = {"exporter": str(_abs(root, cfg["exporter"])), "poses": poses, "out": str(Path(td) / "bm_probe.json"),
           "png_dir": str(td), "camera": camera}
    jf = Path(td) / "bm_job.json"
    jf.write_text(json.dumps(job))
    p = subprocess.run([blender_bin(), "-b", "--factory-startup", str(_abs(root, cfg["source"])), "--python", str(HERE / "bm_probe.py"),
                        "--", str(jf)], cwd=root, capture_output=True, text=True, timeout=900, stdin=subprocess.DEVNULL)
    if not Path(job["out"]).exists():
        return {"ok": False, "error": "Blender probe failed: " + (p.stdout + p.stderr)[-600:]}
    return json.loads(Path(job["out"]).read_text())


def bm_job(root, cfg, poses, td, camera=None):
    return {"exporter": str(_abs(root, cfg["exporter"])), "poses": poses, "png_dir": str(td), "camera": camera}


def check_camera(chain, model, camera):
    """cm: the CAD source has the one camera describe() returns; bm: any Blender camera (checked by the probe)."""
    if camera and chain == "cm" and model and camera != (model.get("camera") or {}).get("name"):
        raise ValueError(f"the CAD source has one camera, {(model.get('camera') or {}).get('name')!r} (from describe())")


def build_pair(chain, model, pr, poses, scene, ex, camera=None):
    """Probe result (+ poses) + scene -> (sheet PIL or None, fact lines, camera used). Shared by kit-pair and the studio."""
    if chain == "cm":
        stiles = cm_source_tiles(model, poses) if model else []
        cam = (model or {}).get("camera", {}).get("name") if model else None
    else:
        cam = pr.get("camera") if pr.get("ok") else camera
        stiles = bm_source_tiles(pr.get("pngs") or [], poses, cam) if model else []
    src_err = None if pr.get("ok") else pr.get("error")
    m, mj_err = mj_load(scene) if Path(scene).is_file() else (None, f"no scene {Path(scene).name}")
    mtiles = mj_tiles(m, poses, cam or camera, view_size(model)) if (m is not None or stiles) else []
    fl = facts(model, m, ex, poses, mj_err, src_err)
    return pair_sheet(stiles, mtiles), fl, cam


# ---------------------------------------------------------------------------------------------------- MuJoCo side
def mj_load(scene):
    import mujoco
    try:
        return mujoco.MjModel.from_xml_path(str(scene)), None
    except Exception as e:  # noqa
        return None, str(e).strip().splitlines()[0][:300] if str(e).strip() else repr(e)


def _name(m, objtype, i):
    import mujoco
    return mujoco.mj_id2name(m, objtype, i)


def _set_q(m, d, q):
    import mujoco
    d.qpos[:] = m.qpos0
    for jn, v in q.items():
        j = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, jn)
        if j >= 0:
            d.qpos[m.jnt_qposadr[j]] = v
    mujoco.mj_forward(m, d)


def mj_tiles(m, poses, cam_name, size):
    import mujoco
    W, H = (int(x) for x in size)
    tiles = []
    cid = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_CAMERA, cam_name) if (m is not None and cam_name) else -1
    if m is None or cid < 0:
        why = "scene does not load" if m is None else f"no camera named {cam_name!r} in the scene"
        for q in poses:
            im = Image.new("RGB", (W, H), (90, 90, 90))
            ImageDraw.Draw(im).text((12, 12), why, fill=(255, 255, 255), font=_font())
            tiles.append((im, f"mujoco | {cam_name} | {pose_label(q)}"))
        return tiles
    m.vis.global_.offwidth = max(m.vis.global_.offwidth, W)
    m.vis.global_.offheight = max(m.vis.global_.offheight, H)
    d = mujoco.MjData(m)
    r = mujoco.Renderer(m, height=H, width=W)
    try:
        for q in poses:
            _set_q(m, d, q)
            r.update_scene(d, camera=cid)
            tiles.append((Image.fromarray(r.render().copy()), f"mujoco | {cam_name} | {pose_label(q)}"))
    finally:
        r.close()
    return tiles


def _geom_split(m):
    import mujoco
    vis, col = {}, {}
    for g in range(m.ngeom):
        b = int(m.geom_bodyid[g])
        if b == 0:
            continue
        if int(m.geom_contype[g]) == 0 and int(m.geom_conaffinity[g]) == 0:
            if int(m.geom_type[g]) == int(mujoco.mjtGeom.mjGEOM_MESH) and int(m.geom_group[g]) <= 2 and m.geom_rgba[g][3] > 0:
                vis.setdefault(b, []).append(g)
        else:
            col.setdefault(b, []).append(g)
    return vis, col


def _geom_world_verts(m, d, g):
    mid = int(m.geom_dataid[g])
    a, n = int(m.mesh_vertadr[mid]), int(m.mesh_vertnum[mid])
    V = np.asarray(m.mesh_vert[a:a + n], float)
    return V @ d.geom_xmat[g].reshape(3, 3).T + d.geom_xpos[g]


def _clearance(m, d, col, distmax=0.05):
    """min signed distance between collision geoms of different bodies (mj_geomDistance, ignores contype masks)."""
    import mujoco
    best, pair = None, None
    items = [(b, g) for b, gs in col.items() for g in gs]
    fromto = np.zeros(6)
    for i in range(len(items)):
        for k in range(i + 1, len(items)):
            (b1, g1), (b2, g2) = items[i], items[k]
            if b1 == b2:
                continue
            dist = mujoco.mj_geomDistance(m, d, g1, g2, distmax, fromto)
            if best is None or dist < best:
                best, pair = dist, (b1, b2)
    return best, pair


def _hex(c):
    return "#" + "".join(f"{int(round(min(max(float(x), 0), 1) * 255)):02X}" for x in c[:3])


def _close(a, b, tol_abs, tol_rel=0.0):
    return abs(a - b) <= max(tol_abs, tol_rel * max(abs(a), abs(b)))


def facts(model, m, ex, poses, mj_err=None, src_err=None):
    """<= 10 fact lines comparing the source (describe() MODEL) and the MuJoCo scene."""
    import mujoco
    L = []
    if ex is None:
        L.append("export: not run")
    elif ex.get("ok"):
        L.append("export: ok, scene rewritten" if ex.get("scene_rewritten") else "export: ok, but the scene file was not rewritten")
    else:
        L.append("export: FAILED: " + (ex.get("err_tail") or "").replace("\n", " | ")[-400:])
    if src_err:
        L.append("source: " + src_err.replace("\n", " | ")[-400:])
    if m is None:
        L.append("mujoco: scene does not load: " + (mj_err or "?"))
        return L[:10]
    model = model or {}
    parts, joints = model.get("parts") or {}, model.get("joints") or {}
    d = mujoco.MjData(m)
    _set_q(m, d, {})
    # joints
    jl, jbad = [], 0
    names = [_name(m, mujoco.mjtObj.mjOBJ_JOINT, j) for j in range(m.njnt)]
    for j in range(m.njnt):
        n = names[j]
        ax = d.xaxis[j]
        lo, hi = m.jnt_range[j] if m.jnt_limited[j] else (float("-inf"), float("inf"))
        s = f"{n} axis ({ax[0]:+.2f},{ax[1]:+.2f},{ax[2]:+.2f}) range [{lo:.3f},{hi:.3f}]"
        sj = joints.get(n)
        if sj is not None:
            sa = np.asarray(sj["axis"], float) / np.linalg.norm(sj["axis"])
            ok = float(ax @ sa) > 0.9999 and _close(lo, sj["range"][0], 0.005) and _close(hi, sj["range"][1], 0.005) \
                and float(np.linalg.norm(d.xanchor[j] - np.asarray(sj["origin"], float))) < 0.001
            if not ok:
                jbad += 1
                s += f" MISMATCH source axis ({sa[0]:+.2f},{sa[1]:+.2f},{sa[2]:+.2f}) range [{sj['range'][0]:.3f},{sj['range'][1]:.3f}]"
        jl.append(s)
    miss = sorted(set(joints) - set(names))
    L.append(f"joints: {m.njnt} in MuJoCo, {len(joints)} in source" + (f" (missing {miss})" if miss else "") + "; " + "; ".join(jl)
             + ("" if jbad or miss or not joints else " (match source)"))
    # actuators + reach
    acts = []
    for a in range(m.nu):
        jid = int(m.actuator_trnid[a, 0])
        pos = (int(m.actuator_gaintype[a]) == int(mujoco.mjtGain.mjGAIN_FIXED) and int(m.actuator_biastype[a]) == int(mujoco.mjtBias.mjBIAS_AFFINE)
               and abs(m.actuator_biasprm[a, 1] + m.actuator_gainprm[a, 0]) < 1e-9 * max(1, m.actuator_gainprm[a, 0]))
        acts.append(f"{_name(m, mujoco.mjtObj.mjOBJ_ACTUATOR, a)}->{names[jid] if 0 <= jid < m.njnt else '?'} "
                    f"{'position kp ' + format(float(m.actuator_gainprm[a, 0]), 'g') if pos else 'non-position'}")
    reach = ""
    targets = [q for q in poses if q]
    if m.nu and targets:
        worst = 0.0
        dd = mujoco.MjData(m)
        for q in targets:
            mujoco.mj_resetData(m, dd)
            for a in range(m.nu):
                jid = int(m.actuator_trnid[a, 0])
                if 0 <= jid < m.njnt and names[jid] in q:
                    dd.ctrl[a] = q[names[jid]]
            for _ in range(int(round(2.0 / m.opt.timestep))):
                mujoco.mj_step(m, dd)
            for jn, v in q.items():
                j = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, jn)
                err = abs(dd.qpos[m.jnt_qposadr[j]] - v) if j >= 0 and np.all(np.isfinite(dd.qpos)) else 9.9
                worst = max(worst, float(err))
        reach = f"; commanding the shown poses from home, after 2 s worst joint error {worst:.4f} rad"
    L.append(f"actuators: nu={m.nu}" + (" (" + ", ".join(acts) + ")" if acts else "") + reach)
    # bodies: masses, bbox
    bid = {_name(m, mujoco.mjtObj.mjOBJ_BODY, b): b for b in range(1, m.nbody)}
    ml = []
    for n, p in parts.items():
        V, F = np.asarray(p["V"], float), np.asarray(p["F"], int)
        t = V[F] if len(F) else np.zeros((0, 3, 3))
        vol = abs(float(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6.0)) if len(F) else 0.0
        sm = vol * float(p.get("density", 0.0))
        b = bid.get(n)
        mm = float(m.body_mass[b]) if b is not None else None
        ml.append(f"{n} {mm:.4g}/{sm:.4g}" + ("" if _close(mm, sm, 1e-6, 0.02) else " MISMATCH") if mm is not None
                  else f"{n} -/{sm:.4g} (no body {n!r})")
    extra = sorted(set(bid) - set(parts))
    if extra:
        ml += [f"{n} {float(m.body_mass[bid[n]]):.4g}/-" for n in extra]
    L.append("mass kg (mujoco/source): " + ", ".join(ml) + (f" (no source part named {extra})" if extra and parts else ""))
    vis, col = _geom_split(m)
    VW = [_geom_world_verts(m, d, g) for gs in vis.values() for g in gs]
    SW = [np.asarray(p["V"], float) for p in parts.values() if len(p["V"])]
    def bb(arrs):
        if not arrs:
            return "none"
        A = np.vstack(arrs)
        return "[" + ",".join(f"{x:.3f}" for x in A.min(0)) + "]..[" + ",".join(f"{x:.3f}" for x in A.max(0)) + "]"
    L.append(f"bbox at home m (mujoco visual / source): {bb(VW)} / {bb(SW)}")
    # collision clearance at the shown poses
    cl = []
    for q in poses:
        _set_q(m, d, q)
        c, pr = _clearance(m, d, col)
        if c is None:
            cl.append(f"{pose_label(q)}: no collision geoms")
        else:
            pn = f"{_name(m, mujoco.mjtObj.mjOBJ_BODY, pr[0])}/{_name(m, mujoco.mjtObj.mjOBJ_BODY, pr[1])}"
            cl.append(f"{pose_label(q)}: " + (f"PENETRATION {-c * 1000:.1f} mm" if c < 0 else ("touching" if c == 0 else f"{c * 1000:.1f} mm")
                                              if c < 0.05 else "> 50 mm") + f" ({pn})")
    L.append("collision geoms, min clearance between parts: " + "; ".join(cl))
    # FK difference
    worst, at = 0.0, None
    _set_q(m, d, {})
    home = {n: (d.xpos[b].copy(), d.xmat[b].reshape(3, 3).copy()) for n, b in bid.items()}
    for q in poses:
        T = KIN.part_transforms(parts, joints, q)
        _set_q(m, d, q)
        for n, p in parts.items():
            b = bid.get(n)
            if b is None or not len(p["V"]):
                continue
            V = np.asarray(p["V"], float)[:: max(1, len(p["V"]) // 200)]
            S = V @ T[n][:3, :3].T + T[n][:3, 3]
            p0, R0 = home[n]
            Mq = ((V - p0) @ R0) @ d.xmat[b].reshape(3, 3).T + d.xpos[b]
            e = float(np.linalg.norm(S - Mq, axis=1).max())
            if e > worst:
                worst, at = e, f"{n} at {pose_label(q)}"
    L.append(f"FK source vs mujoco over the shown poses: max {worst * 1000:.2f} mm" + (f" ({at})" if worst > 1e-4 else "")
             if parts else "FK source vs mujoco: no source model to compare")
    _set_q(m, d, {})
    # colours, meshes, camera
    cs = []
    for n, p in parts.items():
        b = bid.get(n)
        src = _hex(p.get("rgba", (0.7, 0.7, 0.7)))
        if b is None or b not in vis:
            cs.append(f"{n} -/{src}")
            continue
        mj = _hex(m.geom_rgba[vis[b][0]])
        cs.append(f"{n} {mj}/{src}" + ("" if mj == src else " MISMATCH"))
    for n in extra:
        b = bid[n]
        cs.append(f"{n} {_hex(m.geom_rgba[vis[b][0]]) if b in vis else '-'}/-")
    L.append("colours (mujoco visual/source): " + ", ".join(cs))
    nvis = sum(len(v) for v in vis.values())
    ncol = sum(len(v) for v in col.values())
    novis = [n for n in parts if bid.get(n) not in vis]
    L.append(f"meshes: {m.nmesh} mesh assets; visual mesh geoms {nvis} on {len(vis)}/{len(parts)} parts"
             + (f" (none on {novis})" if novis else "") + f"; collision geoms {ncol}")
    cam = model.get("camera") or {}
    cid = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_CAMERA, cam.get("name") or "") if cam.get("name") else -1
    if cid < 0:
        cams = [_name(m, mujoco.mjtObj.mjOBJ_CAMERA, i) for i in range(m.ncam)]
        L.append(f"camera: no camera named {cam.get('name')!r} in MuJoCo (cameras {cams})")
    else:
        dp = float(np.linalg.norm(d.cam_xpos[cid] - np.asarray(cam["pos"], float)))
        R = d.cam_xmat[cid].reshape(3, 3)
        ang = math.degrees(math.acos(min(1.0, max(-1.0, float(R[:, 2] @ np.cross(cam["xaxis"], cam["yaxis"]) / np.linalg.norm(np.cross(cam["xaxis"], cam["yaxis"])))))))
        fy = float(m.cam_fovy[cid])
        ok = dp < 0.001 and ang < 0.1 and _close(fy, cam["fovy"], 0.05)
        L.append(f"camera {cam['name']}: fovy {fy:.2f} deg (source {cam['fovy']:.2f}), position off {dp * 1000:.1f} mm, view axis off {ang:.2f} deg"
                 + ("" if ok else " MISMATCH"))
    return L[:10]


# ---------------------------------------------------------------------------------------------------- sheet
def _font():
    try:
        return ImageFont.load_default(size=15)
    except Exception:  # noqa
        return ImageFont.load_default()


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


def pair_sheet(stiles, mtiles):
    """ONE image: source row above the MuJoCo row, one column per pose, both rows at one scale (<= 1600 px)."""
    rows = [r for r in (stiles, mtiles) if r]
    if not rows:
        return None
    size = (rows[0][0][0].width, rows[0][0][0].height)
    rows = [[(t if t.size == size else t.resize(size, Image.LANCZOS), l) for t, l in r] for r in rows]
    cols = max(len(r) for r in rows)
    w = cols * size[0] + (cols - 1) * GAP
    h = len(rows) * (size[1] + LABEL_H) + (len(rows) - 1) * GAP
    s = min(1.0, MAX_SIDE / max(w, h))
    if s < 1:
        ns = (max(1, round(size[0] * s)), max(1, round(size[1] * s)))
        rows = [[(t.resize(ns, Image.LANCZOS), l) for t, l in r] for r in rows]
    return compose(rows, cols)


def view_size(model):
    cam = (model or {}).get("camera") or {}
    return [int(x) for x in (cam.get("size") or (640, 480))]
