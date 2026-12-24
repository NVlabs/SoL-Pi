# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Chain kit command line: the same templates, export + probe, fact lines and side-by-side sheet as the fused
Studio, but COLD and only when called: every `kit-pair` starts a fresh Blender / Aseprite and a fresh headless
Chromium; nothing stays resident between calls.

  kit-init   --source S --exporter E --target T [--asset A] [--from-file F]
             writes the generic exporter + page template (never overwrites), copies F -> S if S does not exist,
             records the chain in $KIT_ROOT/.chainkit.json
  kit-export runs the exporter once (as a user would) and prints the export / asset fact lines
  kit-pair   [--camera NAME] [--t 0,1.5] [--size WxH] [--crop x,y,w,h] [--scale N] [--background #RRGGBB] [--out P.png]
             exports, renders the source and the page at that camera and those times, writes ONE PNG (source row
             above target row) and prints its path and <= 10 fact lines

env: KIT_ROOT (workspace = the page server's root; default cwd), KIT_LOG (jsonl call log, set by the runner),
     BLENDER, ASEPRITE, NODE, PW_MODULE, CORPUS_CHROMIUM."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import chainkit as CK  # noqa: E402

NODE = os.environ.get("NODE", "node")


def root_dir():
    return Path(os.environ.get("KIT_ROOT") or os.getcwd()).resolve()


def log(rec):
    if os.environ.get("KIT_LOG"):
        with open(os.environ["KIT_LOG"], "a") as f:
            f.write(json.dumps(rec) + "\n")


def export_log(ex):
    return {k: ex.get(k) for k in ("ok", "secs", "asset_rewritten", "err_tail")} if ex else None


def cold_blender(src, camera, times, size, td):
    pngs = [str(td / f"bl_{i}.png") for i in range(len(times))]
    job = {"shots": [{"t": t, "png": p} for t, p in zip(times, pngs)], "camera": camera, "res": size, "result": str(td / "bl.json")}
    p = subprocess.run([CK.blender_bin(), "-b", "--factory-startup", str(src), "--python", str(HERE / "render_blender.py"),
                        "--", json.dumps(job)], capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
    if not (td / "bl.json").exists():
        return [], "Blender could not open/render the source: " + (p.stdout + p.stderr)[-500:]
    r = json.loads((td / "bl.json").read_text())
    if not r.get("ok"):
        return [], r.get("error")
    cam = r.get("camera") or camera
    return [(Image.open(p).convert("RGB"), f"source {CK.fmt_t(t)} | {cam}") for t, p in zip(times, pngs)], None


def cold_page(root, page, camera, times, size, td):
    spec = {"root": str(root), "page": page, "times": times, "camera": camera, "size": size or [960, 600],
            "out_dir": str(td), "timeout_s": 20}
    env = {k: v for k, v in os.environ.items() if k != "NODE_OPTIONS"}
    p = subprocess.run([NODE, str(HERE / "render_web.cjs"), json.dumps(spec)], capture_output=True, text=True, timeout=180,
                       env=env, stdin=subprocess.DEVNULL)
    try:
        r = json.loads(p.stdout.strip().splitlines()[-1])
    except Exception:  # noqa
        r = {"ok": False, "errors": ["browser failed: " + (p.stdout + p.stderr)[-400:]], "frames": []}
    frames = [(f["t"], Image.open(f["png"]).convert("RGB")) for f in r.get("frames") or []] if r.get("ok") else []
    return r, frames


def cmd_init(a):
    root = root_dir()
    t0 = time.time()
    try:
        lines, cfg = CK.init(root, a.source, a.exporter, a.target, a.asset, a.from_file)
    except ValueError as e:
        log({"cmd": "kit-init", "ok": False, "error": str(e)[:200], "secs": round(time.time() - t0, 2)})
        print(f"kit-init: {e}", file=sys.stderr)
        return 2
    lines.append(CK.edit_block_hint(cfg))
    print("\n".join(lines))
    log({"cmd": "kit-init", "ok": True, "cfg": cfg, "secs": round(time.time() - t0, 2)})
    return 0


def cmd_export(a):
    root = root_dir()
    t0 = time.time()
    try:
        cfg = CK.load_cfg(root)
    except FileNotFoundError as e:
        print(f"kit-export: {e}", file=sys.stderr)
        log({"cmd": "kit-export", "ok": False, "error": str(e)[:200]})
        return 2
    ex = CK.export(root, cfg)
    lines = CK.facts(cfg, ex, None, None, None, {"times": []}, export_only=True)
    print("\n".join(lines))
    log({"cmd": "kit-export", "ok": bool(ex.get("ok")), "export": export_log(ex), "secs": round(time.time() - t0, 2)})
    return 0 if ex.get("ok") else 1


def parse_wh(s, name):
    if s is None:
        return None
    try:
        v = [int(x) for x in s.lower().replace(" ", "").split("x")]
        assert len(v) == 2 and all(16 <= x <= 4096 for x in v)
        return v
    except Exception:  # noqa
        raise SystemExit(f"kit-pair: {name} must look like 800x500")


def cmd_pair(a):
    root = root_dir()
    t0 = time.time()
    try:
        cfg = CK.load_cfg(root)
    except FileNotFoundError as e:
        print(f"kit-pair: {e}", file=sys.stderr)
        log({"cmd": "kit-pair", "ok": False, "error": str(e)[:200]})
        return 2
    try:
        times = CK.check_times(a.t) if a.t is not None else None
        crop = None
        if a.crop:
            crop = [int(float(x)) for x in a.crop.split(",")]
            if len(crop) != 4 or crop[2] <= 0 or crop[3] <= 0:
                raise ValueError("--crop must be x,y,w,h in canvas pixels")
        scale = int(a.scale) if a.scale is not None else None
        if scale is not None and not 1 <= scale <= 16:
            raise ValueError("--scale must be 1-16")
    except ValueError as e:
        print(f"kit-pair: {e}", file=sys.stderr)
        return 2
    size = parse_wh(a.size, "--size")
    ex = CK.export(root, cfg)
    view = CK.merge_view(CK.default_view(cfg, ex), camera=a.camera, times=times, size=size, crop=crop, scale=scale,
                         background=a.background)
    src = CK._abs(root, cfg["source"])
    out = Path(a.out).expanduser().resolve() if a.out else Path(tempfile.mkstemp(prefix="kit_pair_", suffix=".png")[1])
    out.unlink(missing_ok=True)
    errs = []
    with tempfile.TemporaryDirectory(prefix="kit_pair_") as td:
        td = Path(td)
        (td / "s").mkdir()
        (td / "w").mkdir()
        if cfg["chain"] == "bt":
            with ThreadPoolExecutor(2) as pool:   # both engines start cold, in parallel
                fs = pool.submit(cold_blender, src, view["camera"], view["times"], view["size"], td / "s") if src.is_file() else None
                fw = pool.submit(cold_page, root, cfg["target"], view["camera"], view["times"], view["size"], td / "w")
                stiles, serr = fs.result() if fs else ([], f"no source file {cfg['source']}")
                r, frames = fw.result()
        else:
            try:
                fr, meta = CK.aseprite_frames(src, td / "s")
                stiles, serr = CK.ase_tiles(fr, [f["duration"] for f in meta["frames"]], view["times"], view["scale"], view["background"]), None
            except Exception as e:  # noqa
                stiles, serr = [], str(e)[:400]
            r, frames = cold_page(root, cfg["target"], None, view["times"], view["size"], td / "w")
        if serr:
            errs.append("source: " + serr)
        page = CK.page_info(r.get("ok"), r.get("canvas"), r.get("camera_names"), r.get("errors"), r.get("console"))
        ttiles = CK.target_tiles(frames, view["times"], view["camera"], view["crop"])
        fl = CK.facts(cfg, ex, page, [i for i, _ in stiles], [i for _, i in frames], view)
        if stiles or ttiles:
            CK.pair_sheet(cfg["chain"], stiles, ttiles, view["crop"]).save(out)
    head = (f"wrote {out} (source row above target row; " + (f"camera {view['camera']}; " if view["camera"] else "") +
            f"times {view['times']})") if out.exists() else "no image written"
    print("\n".join([head] + [f"error: {e}" for e in errs] + fl))
    log({"cmd": "kit-pair", "ok": out.exists(), "out": str(out), "view": {k: view[k] for k in ("camera", "times", "size", "crop")},
         "export": export_log(ex), "n_images": int(out.exists()), "facts_mismatch": sum("MISMATCH" in l for l in fl),
         "secs": round(time.time() - t0, 2)})
    return 0 if out.exists() else 1


def main():
    prog = Path(sys.argv[0]).name
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    ap = argparse.ArgumentParser(prog=f"kit-{cmd}")
    if cmd == "init":
        ap.description = "Write the generic exporter and the page template for a source -> web chain (never overwrites)."
        ap.add_argument("--source", required=True, help="source file, e.g. outputs/<name>.blend or outputs/<name>.aseprite")
        ap.add_argument("--exporter", required=True, help="export script path (.py for .blend, .sh for .aseprite)")
        ap.add_argument("--target", required=True, help="the page, e.g. outputs/<dir>/index.html")
        ap.add_argument("--asset", help="exported file (.glb for .blend; .png atlas + same-name .json for .aseprite); "
                                        "default <page dir>/<source name>.glb|.png")
        ap.add_argument("--from-file", dest="from_file", help="copy this file to --source if the source does not exist yet")
        return cmd_init(ap.parse_args(sys.argv[2:]))
    if cmd == "export":
        ap.description = "Run the chain's exporter once and print the export / asset facts."
        ap.parse_args(sys.argv[2:])
        return cmd_export(None)
    if cmd == "pair":
        ap.description = "Export, render the source and the page at one camera and times, write ONE side-by-side PNG + facts."
        ap.add_argument("--camera", help="camera / preset name (Blender camera and window.cameraNames entry)")
        ap.add_argument("--t", help="comma-separated times in seconds (1-8)")
        ap.add_argument("--size", help="WxH render size (default: the .blend's render size)")
        ap.add_argument("--crop", help="x,y,w,h canvas region of the page to show (enlarged, nearest neighbour)")
        ap.add_argument("--scale", help="sprite frames enlarged N x (Aseprite source, default 4)")
        ap.add_argument("--background", help="#RRGGBB behind the sprite frames (default a light checkerboard)")
        ap.add_argument("--out", help="output PNG (default: a new file in $TMPDIR)")
        return cmd_pair(ap.parse_args(sys.argv[2:]))
    print(f"usage: kit-init | kit-export | kit-pair  (got {prog} {cmd!r})", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
