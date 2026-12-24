# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Chain kit command line: the same templates, export, fact lines and side-by-side sheet as the fused Studio,
but COLD and only when called: every `kit-pair` runs the exporter, a fresh source engine (python3 for a CAD
script, Blender for a .blend) and a fresh MuJoCo; nothing stays resident between calls.

  kit-init   --source S --exporter E [--scene outputs/mjcf/scene.xml] [--from-file F]
             writes the generic exporter template + mjcf_writer.py (never overwrites), copies F -> S if S does not
             exist, records the chain in $KIT_ROOT/.chainkit.json
  kit-export runs the exporter once (as a user would) and prints the export fact line
  kit-pair   [--q "j1=0.5,j2=-0.2;home"] [--camera NAME] [--out P.png]
             exports, renders the source and the MuJoCo scene from the same named camera at the given joint
             configurations (default: home, 25 % and 75 % of every range), writes ONE PNG (source row above MuJoCo row)
             and prints its path and <= 10 fact lines

env: KIT_ROOT (workspace; default cwd), KIT_LOG (jsonl call log, set by the runner), BLENDER, KIT_PYTHON."""
import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import robokit as RK  # noqa: E402


def root_dir():
    return Path(os.environ.get("KIT_ROOT") or os.getcwd()).resolve()


def log(rec):
    if os.environ.get("KIT_LOG"):
        with open(os.environ["KIT_LOG"], "a") as f:
            f.write(json.dumps(rec) + "\n")


def export_log(ex):
    return {k: ex.get(k) for k in ("ok", "secs", "scene_rewritten", "err_tail")} if ex else None


def cmd_init(a):
    root = root_dir()
    t0 = time.time()
    try:
        lines, cfg = RK.init(root, a.source, a.exporter, a.scene, a.from_file)
    except ValueError as e:
        log({"cmd": "kit-init", "ok": False, "error": str(e)[:200], "secs": round(time.time() - t0, 2)})
        print(f"kit-init: {e}", file=sys.stderr)
        return 2
    lines.append(RK.edit_hint(cfg))
    print("\n".join(lines))
    log({"cmd": "kit-init", "ok": True, "cfg": cfg, "secs": round(time.time() - t0, 2)})
    return 0


def cmd_export(a):
    root = root_dir()
    t0 = time.time()
    try:
        cfg = RK.load_cfg(root)
    except FileNotFoundError as e:
        print(f"kit-export: {e}", file=sys.stderr)
        log({"cmd": "kit-export", "ok": False, "error": str(e)[:200]})
        return 2
    ex = RK.export(root, cfg)
    print(RK.facts(None, None, ex, [], mj_err="not loaded by kit-export")[0])
    log({"cmd": "kit-export", "ok": bool(ex.get("ok")), "export": export_log(ex), "secs": round(time.time() - t0, 2)})
    return 0 if ex.get("ok") else 1


def pair(root, cfg, q_arg, camera=None):
    """Shared by kit-pair and the parity test: -> (sheet PIL or None, fact lines, info dict)."""
    ex = RK.export(root, cfg)
    with tempfile.TemporaryDirectory(prefix="kit_pair_") as td:
        if cfg["chain"] == "cm":
            pr = RK.cm_probe_cold(root, cfg, td)
            model = pr.get("model") if pr.get("ok") else None
            RK.check_camera("cm", model, camera)
            joints = (model.get("joints") or {}) if model else None
            poses = RK.parse_q(q_arg, joints) if q_arg else RK.KIN.default_poses(joints or {})
        else:
            poses0 = RK.parse_q(q_arg) if q_arg else None
            pr = RK.bm_probe_cold(root, cfg, poses0, td, camera)
            model = pr.get("model") if pr.get("ok") else None
            poses = pr.get("poses") or poses0 or [{}]
            if poses0 is not None and model:
                RK.parse_q(q_arg, model.get("joints") or {})   # unknown joint names -> error
        sheet, fl, cam = RK.build_pair(cfg["chain"], model, pr, poses, RK._abs(root, cfg["scene"]), ex, camera)
    return sheet, fl, {"export": ex, "poses": poses, "camera": cam}


def cmd_pair(a):
    root = root_dir()
    t0 = time.time()
    try:
        cfg = RK.load_cfg(root)
    except FileNotFoundError as e:
        print(f"kit-pair: {e}", file=sys.stderr)
        log({"cmd": "kit-pair", "ok": False, "error": str(e)[:200]})
        return 2
    try:
        if a.q:
            RK.parse_q(a.q)
    except ValueError as e:
        print(f"kit-pair: {e}", file=sys.stderr)
        return 2
    out = Path(a.out).expanduser().resolve() if a.out else Path(tempfile.mkstemp(prefix="kit_pair_", suffix=".png")[1])
    out.unlink(missing_ok=True)
    try:
        sheet, fl, info = pair(root, cfg, a.q, a.camera)
    except ValueError as e:
        print(f"kit-pair: {e}", file=sys.stderr)
        return 2
    if sheet is not None:
        sheet.save(out)
    head = (f"wrote {out} (source row above MuJoCo row; camera {info['camera']}; poses "
            + " | ".join(RK.pose_label(q) for q in info["poses"]) + ")") if out.exists() else "no image written"
    print("\n".join([head] + fl))
    log({"cmd": "kit-pair", "ok": out.exists(), "out": str(out), "poses": info["poses"], "export": export_log(info["export"]),
         "n_images": int(out.exists()), "facts_mismatch": sum(("MISMATCH" in l) or ("PENETRATION" in l) for l in fl),
         "secs": round(time.time() - t0, 2)})
    return 0 if out.exists() else 1


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    ap = argparse.ArgumentParser(prog=f"kit-{cmd}")
    if cmd == "init":
        ap.description = "Write the generic exporter template + mjcf_writer.py for a source -> MuJoCo chain (never overwrites)."
        ap.add_argument("--source", required=True, help="source: a CAD script (.py) or a .blend, e.g. outputs/cad/model.py")
        ap.add_argument("--exporter", required=True, help="exporter script, e.g. outputs/export_mjcf.py")
        ap.add_argument("--scene", help="MJCF scene the exporter writes (default <exporter dir>/mjcf/scene.xml)")
        ap.add_argument("--from-file", dest="from_file", help="copy this file to --source if the source does not exist yet")
        return cmd_init(ap.parse_args(sys.argv[2:]))
    if cmd == "export":
        ap.description = "Run the chain's exporter once and print the export fact."
        ap.parse_args(sys.argv[2:])
        return cmd_export(None)
    if cmd == "pair":
        ap.description = "Export, render source and MuJoCo from the same named camera at 1-4 joint configurations, write ONE PNG + facts."
        ap.add_argument("--q", help='poses: "joint=rad,joint=rad;home;..." (1-4; default home, 25 %% and 75 %% of each range)')
        ap.add_argument("--camera", help="camera name (default: the source's camera; a .blend may name another Blender camera "
                                          "that the scene also has)")
        ap.add_argument("--out", help="output PNG (default: a new file in $TMPDIR)")
        return cmd_pair(ap.parse_args(sys.argv[2:]))
    print(f"usage: kit-init | kit-export | kit-pair  (got {cmd!r})", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
