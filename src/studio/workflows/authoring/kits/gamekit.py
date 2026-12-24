#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""gamekit - native kit for 2D game builds: LibreSprite 1.3 sprites / LDtk levels -> Godot 4.7 (real engines).

  gamekit look [--ws .] [-o sheet.png] [--view all|game|frames]
                 ONE sheet: the Godot project's main scene rendered by Godot itself (X11, gl_compatibility, Mesa
                 llvmpipe), plus every SpriteFrames animation as Godot draws its frames next to the same tag's frames
                 exported by LibreSprite from inputs/*.ase, with each frame's duration in ms; and <= 10 fact lines:
                 project/main scene, per animation frame count / ms / loop / pixel match against the .ase, bodies
                 after settling (support, floor below, where sprite feet are drawn), TileMapLayers (z order, cells,
                 collision), render status, freshness against inputs/
  gamekit frames ANIM [--ws .] [-o frames.png]
                 one animation enlarged: game frame vs .ase frame side by side, ms, AtlasTexture region/margin,
                 identical or not (and how many pixels differ)
  gamekit ray X0 Y0 X1 Y1 [X0 Y0 X1 Y1 ...] [--ws .] [-o ray.png]
                 cast physics rays (world coordinates, pixels) in the settled main scene; prints hit point, normal
                 and collider; draws the rays on the rendered scene

The game project is outputs/game/ (or the first outputs/**/project.godot). gamekit works on a private copy in
outputs/.gamekit/ (your project is never modified), imports it with `godot --headless --import`, reads it back with a
headless Godot script and renders it with the real renderer. Images are written where -o says (default
outputs/.gamekit/); open them with your image viewer / Read tool. Nothing is estimated."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")
sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
PACK = HERE.parent
FONTS = PACK / "env/fonts"
GD = HERE / "godot"
OVERRIDE = "\n[threading]\n\nworker_pool/max_threads=4\n"   # kit copy only: keep Godot inside per-user thread limits


# ------------------------------------------------------------------------------------------------ engines
def _exe(name):
    return shutil.which(name) or str(PACK / "env/wrap" / name)


def _env(work):
    h = Path(work) / ".h"
    for d in ("", ".config", ".cache", ".local/share", "tmp"):
        (h / d).mkdir(parents=True, exist_ok=True)
    e = dict(os.environ)
    e.update(HOME=str(h), XDG_CONFIG_HOME=str(h / ".config"), XDG_CACHE_HOME=str(h / ".cache"),
             XDG_DATA_HOME=str(h / ".local/share"), TMPDIR=str(h / "tmp"))
    return e


def _run(cmd, work, timeout=600):
    try:
        q = subprocess.run(cmd, cwd=work, env=_env(work), capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL)
        return q.returncode, (q.stdout or "") + (q.stderr or "")
    except subprocess.TimeoutExpired:
        return "timeout", f"timeout after {timeout}s"
    except OSError as e:
        return "oserror", str(e)


def find_project(ws):
    ws = Path(ws)
    if (ws / "outputs/game/project.godot").is_file():
        return ws / "outputs/game"
    for p in sorted((ws / "outputs").rglob("project.godot")):
        if ".gamekit" not in p.parts and ".godot" not in p.parts:
            return p.parent
    return None


def _signature(proj):
    h = hashlib.sha256()
    for p in sorted(proj.rglob("*")):
        rel = p.relative_to(proj)
        if rel.parts and rel.parts[0] == ".godot":
            continue
        if p.is_file():
            st = p.stat()
            h.update(f"{rel}|{st.st_size}|{st.st_mtime_ns}\n".encode())
    return h.hexdigest()


def prepare(ws, work):
    """private copy of the project, imported once per content signature. -> (copy dir, import note or None)"""
    proj = find_project(ws)
    if proj is None:
        return None, "no Godot project (outputs/game/project.godot) yet"
    game = Path(work) / "game"
    sig = _signature(proj)
    sigf = Path(work) / "game.sig"
    if sigf.exists() and sigf.read_text() == sig and (game / ".godot").is_dir():
        return game, None
    if game.exists():
        shutil.rmtree(game)
    shutil.copytree(proj, game, symlinks=False, ignore=shutil.ignore_patterns(".godot"))
    ov = game / "override.cfg"
    ov.write_text((ov.read_text(errors="replace") if ov.exists() else "") + OVERRIDE)
    shutil.copy2(GD / "gk_probe.gd", game / "__gamekit_probe.gd")
    shutil.copy2(GD / "gk_shot.gd", game / "__gamekit_shot.gd")
    if sigf.exists():
        sigf.unlink()
    rc, out = _run([_exe("godot"), "--headless", "--path", str(game), "--import"], work, 900)
    if isinstance(rc, int) and rc < 0:   # killed by a signal (e.g. thread creation refused on a busy shared node): once more
        rc, out = _run([_exe("godot"), "--headless", "--path", str(game), "--import"], work, 900)
    (Path(work) / "import.log").write_text(out)
    errs = [l.strip()[:160] for l in out.splitlines() if "ERROR" in l][:3]
    if rc == 0:
        sigf.write_text(sig)
    return game, (f"import rc={rc}" + (f"; {errs}" if errs else "")) if rc != 0 or errs else None


def probe(game, work, rays=(), settle=120):
    out = Path(work) / "probe"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    rc, log = _run([_exe("godot"), "--headless", "--path", str(game), "--script", "res://__gamekit_probe.gd", "--",
                    str(out), str(settle), json.dumps([list(r) for r in rays])], work, 300)
    (Path(work) / "probe.log").write_text(log)
    P = json.loads((out / "probe.json").read_text()) if (out / "probe.json").exists() else {"stage": "none", "errors": []}
    if rc != 0 or P.get("stage") != "done":
        P["errors"] = P.get("errors", []) + [f"probe rc={rc} stage={P.get('stage')}"] + \
            [l.strip()[:160] for l in log.splitlines() if "ERROR" in l or "SCRIPT" in l][:3]
    return P


def shot(game, work, frames=60):
    """real render: Godot (not headless) on its private display. -> (png or None, meta or reason)"""
    png = Path(work) / "render.png"
    for p in (png, Path(str(png) + ".json")):
        if p.exists():
            p.unlink()
    rc, log = _run([_exe("godot"), "--path", str(game), "--rendering-method", "gl_compatibility",
                    "--rendering-driver", "opengl3", "--script", "res://__gamekit_shot.gd", "--", str(png), str(frames)],
                   work, 300)
    (Path(work) / "render.log").write_text(log)
    meta = Path(str(png) + ".json")
    if png.exists() and meta.exists():
        return png, json.loads(meta.read_text())
    why = [l.strip() for l in log.splitlines() if l.strip() and ("rror" in l or "annot" in l or "fail" in l.lower())]
    return None, f"rc={rc}: " + (why[0][:140] if why else "no image written")


# ------------------------------------------------------------------------------------------------ source frames
def source_frames(ws, work):
    """every inputs/**/*.ase|*.aseprite exported by LibreSprite (visible layers, untrimmed). -> {tag: [(file, i, ms, png)]}"""
    tags, notes = {}, []
    src = sorted(p for e in ("*.ase", "*.aseprite") for p in (Path(ws) / "inputs").rglob(e))
    d = Path(work) / "src"
    d.mkdir(parents=True, exist_ok=True)
    from PIL import Image
    for a in src[:4]:
        sheet, data = d / f"{a.stem}.png", d / f"{a.stem}.json"
        rc, log = _run([_exe("libresprite"), "-b", str(a), "--list-tags", "--format", "json-array",
                        "--sheet", str(sheet), "--data", str(data)], work, 300)
        if not (sheet.exists() and data.exists()):
            notes.append(f"{a.name}: LibreSprite export failed (rc={rc})")
            continue
        J = json.loads(data.read_text())
        S = Image.open(sheet).convert("RGBA")
        fr = []
        for i, f in enumerate(J["frames"]):
            r = f["frame"]
            q = d / f"{a.stem}__{i}.png"
            S.crop((r["x"], r["y"], r["x"] + r["w"], r["y"] + r["h"])).save(q)
            fr.append((a.name, i, f["duration"], q))
        for t in J["meta"].get("frameTags", []):
            tags.setdefault(t["name"], fr[t["from"]:t["to"] + 1])
            if t.get("direction", "forward") != "forward":
                notes.append(f"{a.name}: tag {t['name']} direction {t['direction']}")
        if not J["meta"].get("frameTags"):
            tags.setdefault(a.stem, fr)
    return tags, notes


def _same(pa, pb):
    import numpy as np
    from PIL import Image
    a = np.asarray(Image.open(pa).convert("RGBA")).astype(int)
    b = np.asarray(Image.open(pb).convert("RGBA")).astype(int)
    if a.shape != b.shape:
        return False, f"size {a.shape[1]}x{a.shape[0]} vs {b.shape[1]}x{b.shape[0]}"
    diff = (a[:, :, 3] != b[:, :, 3]) | (((a[:, :, :3] != b[:, :, :3]).any(axis=2)) & (a[:, :, 3] > 0))
    n = int(diff.sum())
    return n == 0, f"{n} px differ" if n else "identical"


def compare(P, tags):
    """per animation: game frames vs .ase tag frames. -> {anim: {...}}"""
    C = {}
    for path, anims in (P.get("sprite_frames") or {}).items():
        for name, A in anims.items():
            fr = A["frames"]
            src = tags.get(name)
            row = {"res": path, "loop": A["loop"], "speed": A["speed"], "ms": [f.get("ms") for f in fr],
                   "pngs": [f.get("png") for f in fr], "frames": fr, "src": src, "match": []}
            if src:
                for k in range(max(len(fr), len(src))):
                    if k < len(fr) and k < len(src) and fr[k].get("png"):
                        row["match"].append(_same(fr[k]["png"], src[k][3]))
                    else:
                        row["match"].append((False, "missing"))
            C[name] = row
    return C


# ------------------------------------------------------------------------------------------------ drawing
def _font(sz=12):
    from PIL import ImageFont
    try:
        return ImageFont.truetype(str(FONTS / "DejaVuSansMono.ttf"), sz)
    except OSError:
        return ImageFont.load_default()


def _strip(C, names, scale=3, width=1400):
    """rows: game frames over source frames, ms under each, red frame where they differ."""
    from PIL import Image, ImageDraw
    f12 = _font(12)
    blocks = []
    for n in names:
        R = C[n]
        rows = [("game  " + n + (" (loop)" if R["loop"] else " (once)"), [(p, m) for p, m in zip(R["pngs"], R["ms"])])]
        if R["src"]:
            rows.append(("ase   " + n, [(q, ms) for _, _, ms, q in R["src"]]))
        blocks.append((n, rows))
    cells = []
    H = 8
    for n, rows in blocks:
        for label, fr in rows:
            ims = []
            for p, m in fr:
                im = Image.open(p).convert("RGBA") if p and Path(p).exists() else Image.new("RGBA", (16, 16), (255, 0, 0, 255))
                ims.append((im.resize((im.width * scale, im.height * scale), Image.NEAREST), m))
            h = max([im.height for im, _ in ims] + [16]) + 34
            cells.append((n, label, ims, H))
            H += h
        H += 8
    S = Image.new("RGB", (width, H + 4), (236, 236, 236))
    d = ImageDraw.Draw(S)
    for n, label, ims, y in cells:
        d.text((8, y), label, fill=(0, 0, 0), font=f12)
        x = 8
        for k, (im, m) in enumerate(ims):
            if x + im.width > width - 8:
                d.text((x, y + 20), "...", fill=(0, 0, 0), font=f12)
                break
            bg = Image.new("RGBA", im.size, (200, 220, 255, 255))
            for yy in range(0, im.height, 2 * scale * 4):
                for xx in range(0, im.width, 2 * scale * 4):
                    bg.paste((180, 200, 240, 255), (xx, yy, xx + scale * 4, yy + scale * 4))
            bg.alpha_composite(im)
            S.paste(bg.convert("RGB"), (x, y + 16))
            ok = C[n]["match"][k][0] if k < len(C[n]["match"]) else None
            if ok is False and label.startswith("game"):
                d.rectangle((x - 2, y + 14, x + im.width + 1, y + 17 + im.height), outline=(220, 0, 0), width=2)
            d.text((x, y + 18 + im.height), f"{k}: {m:g}ms" if isinstance(m, (int, float)) else f"{k}: ?", fill=(0, 0, 0), font=f12)
            x += im.width + 10
    return S


def _stack(parts, out):
    from PIL import Image, ImageDraw
    W = max(p.width for _, p in parts) + 16
    H = sum(p.height + 22 for _, p in parts) + 8
    S = Image.new("RGB", (W, H), (236, 236, 236))
    d = ImageDraw.Draw(S)
    y = 8
    for title, p in parts:
        d.text((8, y + 2), title, fill=(0, 0, 0), font=_font(12))
        S.paste(p, (8, y + 18))
        y += p.height + 22
    S.save(out)
    return out


def _note(text, w=640, h=60):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (w, h), "white")
    ImageDraw.Draw(im).text((10, 10), text, fill=(0, 0, 0), font=_font(12))
    return im


def _upscale(png, k=2):
    from PIL import Image
    im = Image.open(png).convert("RGB")
    return im.resize((im.width * k, im.height * k), Image.NEAREST)


# ------------------------------------------------------------------------------------------------ facts
def _ms(v):
    return "[" + ", ".join("?" if m is None else f"{m:g}" for m in v) + "]"


def anim_line(n, R):
    s = f"{n}: game {len(R['ms'])} frames {_ms(R['ms'])} ms, " + ("loop" if R["loop"] else "once")
    if R["src"] is None:
        return s + "; no .ase tag of this name in inputs/"
    src_ms = [ms for _, _, ms, _ in R["src"]]
    same = sum(1 for ok, _ in R["match"] if ok)
    s += f" | {R['src'][0][0]} tag {len(src_ms)} frames {_ms(src_ms)} ms | pixels identical {same}/{len(R['match'])}"
    bad = [f"{k}:{why}" for k, (ok, why) in enumerate(R["match"]) if not ok]
    return s + (f" (differ: {', '.join(bad[:3])})" if bad else "")


def body_lines(P):
    L = []
    for b in (P.get("bodies") or [])[:2]:
        s = f"body {b['path']}: start {b['start']} -> after settling {b['end']} velocity {b['velocity']}; " + \
            ("supported" if b["supported_2px"] else "NOT supported (falls)")
        if b.get("below"):
            s += f"; floor below at y={b['below']['y']:g} ({b['below']['collider'] or '?'})"
        else:
            s += "; nothing solid below"
        feet = b.get("feet_y") or {}
        if feet:
            s += "; sprite feet drawn at y " + ", ".join(
                f"{a}={min(v for v in ys if v is not None):g}..{max(v for v in ys if v is not None):g}"
                for a, ys in list(feet.items())[:4] if any(v is not None for v in ys))
        L.append(s)
    return L


def tile_line(P):
    T = P.get("tilemap_layers") or []
    if not T:
        return None
    return f"TileMapLayers (draw order): " + "; ".join(
        f"{t['path']} z={t['z']} cells={t['cells']}" + (" collision" if t["collision"] and t["physics_layers"] else "")
        for t in sorted(T, key=lambda t: (t["z"], t["order"]))[:6])


def freshness(ws, proj):
    ins = [p for p in (Path(ws) / "inputs").rglob("*") if p.is_file()]
    outs = [p for p in proj.rglob("*") if p.is_file() and ".godot" not in p.relative_to(proj).parts] if proj else []
    if not ins or not outs:
        return None
    newest_in = max(p.stat().st_mtime for p in ins)
    stale = [str(p.relative_to(proj)) for p in outs if p.stat().st_mtime < newest_in and p.suffix in (".png", ".json", ".tres", ".res", ".tscn")]
    return f"inputs: {len(ins)} files; " + ("project files newer than all inputs" if not stale else f"older than an input: {sorted(stale)[:3]}")


# ------------------------------------------------------------------------------------------------ verbs
def _work(ws):
    w = Path(ws) / "outputs/.gamekit"
    w.mkdir(parents=True, exist_ok=True)
    return w


def look(ws, png, view="all"):
    ws = Path(ws).resolve()
    work = _work(ws)
    game, note = prepare(ws, work)
    if game is None:
        _stack([("gamekit", _note(note))], png)
        return str(png), [note]
    P = probe(game, work)
    tags, snotes = source_frames(ws, work)
    C = compare(P, tags)
    F = [f"project {find_project(ws).relative_to(ws)}: main scene {P.get('main_scene')!r}, viewport {P.get('viewport')}, "
         f"{len(P.get('nodes') or [])} nodes; Godot {P.get('godot', '?')}"]
    if note:
        F.append(note)
    F += [f"probe error: {e}" for e in (P.get("errors") or [])[:2]]
    if not C:
        F.append("no AnimatedSprite2D with SpriteFrames in the main scene")
    for n in list(C)[:4]:
        F.append(anim_line(n, C[n]))
    only_src = [t for t in tags if t not in C]
    if only_src and C:
        F.append(f".ase tags without an animation in the game: {only_src[:5]}")
    F += body_lines(P)
    t = tile_line(P)
    if t:
        F.append(t)
    F += snotes[:1]
    parts = []
    render = None
    if view in ("all", "game"):
        img, meta = shot(game, work)
        if img:
            render = f"render: Godot {meta['godot']} {meta['display']} gl_compatibility on {meta['adapter']}; {meta['size'][0]}x{meta['size'][1]}"
            parts.append(("main scene as rendered by Godot (x2)", _upscale(img, 2)))
        else:
            render = f"render: Godot window unavailable ({meta}); sheet shows frames only"
            parts.append(("render unavailable", _note(render[:110])))
    if view in ("all", "frames") and C:
        parts.append(("animations: Godot frames (top) vs LibreSprite export of the .ase tag (below); red = pixels differ",
                      _strip(C, list(C)[:4])))
    fr = freshness(ws, find_project(ws))
    tail = [x for x in (render, fr) if x]
    if len(F) + len(tail) > 10:
        F = F[:10 - len(tail)]
    F += tail
    _stack(parts or [("gamekit", _note("nothing to show"))], png)
    return str(png), F


def frames(ws, anim, png):
    ws = Path(ws).resolve()
    work = _work(ws)
    game, note = prepare(ws, work)
    if game is None:
        return None, [note]
    P = probe(game, work)
    tags, _ = source_frames(ws, work)
    C = compare(P, tags)
    if anim not in C:
        return None, [f"no animation {anim!r}; game has {list(C)}; .ase tags {list(tags)}"]
    R = C[anim]
    L = [anim_line(anim, R)]
    for k, f in enumerate(R["frames"][:16]):
        src = R["src"][k] if R["src"] and k < len(R["src"]) else None
        s = f"  {k}: {f.get('class', '?')} {f.get('size')}"
        if "region" in f:
            s += f" region {f['region']} margin {f['margin']}"
        s += f"; {f.get('ms', '?')} ms" + (f" (ase {src[2]} ms)" if src else "")
        if k < len(R["match"]):
            s += f"; {R['match'][k][1]}"
        L.append(s)
    if R["src"] and len(R["src"]) > len(R["frames"]):
        L.append(f"  .ase has {len(R['src']) - len(R['frames'])} more frame(s) in this tag")
    _stack([(f"{anim}: Godot frames (top) vs .ase (below), x6", _strip(C, [anim], scale=6, width=1800))], png)
    return str(png), L


def ray(ws, rays, png):
    ws = Path(ws).resolve()
    work = _work(ws)
    game, note = prepare(ws, work)
    if game is None:
        return None, [note]
    P = probe(game, work, rays=rays)
    L = [f"probe error: {e}" for e in (P.get("errors") or [])[:2]]
    for r in P.get("rays") or []:
        L.append(f"ray {r['from']} -> {r['to']}: " + (f"hit at {r['point']} normal {r['normal']} collider {r['collider'] or '?'}"
                                                     if r["hit"] else "no hit"))
    from PIL import Image, ImageDraw
    img, meta = shot(game, work)
    if img:
        im = Image.open(img).convert("RGB")
        ct = meta["canvas_transform"]
        title = "rays drawn on the scene rendered by Godot (x2)"
    else:
        vw, vh = P.get("viewport") or [320, 180]
        im = Image.new("RGB", (int(vw), int(vh)), "white")
        ct = P.get("canvas_transform") or [1, 0, 0, 1, 0, 0]
        title = f"render unavailable ({str(meta)[:80]}); rays on a blank canvas"
        L.append(f"render: unavailable ({str(meta)[:100]})")
    k = 2
    im = im.resize((im.width * k, im.height * k), Image.NEAREST)
    d = ImageDraw.Draw(im)

    def scr(x, y):
        return (k * (ct[0] * x + ct[2] * y + ct[4]), k * (ct[1] * x + ct[3] * y + ct[5]))
    for r in P.get("rays") or []:
        d.line([scr(*r["from"]), scr(*r["to"])], fill=(255, 0, 255), width=2)
        if r["hit"]:
            x, y = scr(*r["point"])
            d.ellipse((x - 5, y - 5, x + 5, y + 5), outline=(255, 0, 0), width=2)
    _stack([(title, im)], png)
    return str(png), L


TEMPLATE = """#!/bin/bash
# starter build (written by Studio chain_start because none existed). Edit freely: it only exports the sprites and
# re-imports the Godot project; building SpriteFrames / scenes from the exported data is up to you.
set -euo pipefail
cd "$(dirname "$0")/.."
G=outputs/game
mkdir -p "$G/art"
for a in inputs/*.ase inputs/*.aseprite; do
  [ -e "$a" ] || continue
  n=$(basename "${a%.*}")
  libresprite -b "$a" --list-tags --format json-array --sheet "$G/art/$n.png" --data "$G/art/$n.json"
done
if [ -f "$G/project.godot" ]; then
  godot --headless --path "$G" --import
fi
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("look"); a.add_argument("--ws", default="."); a.add_argument("-o"); a.add_argument("--view", default="all")  # noqa: E702
    a = sp.add_parser("frames"); a.add_argument("anim"); a.add_argument("--ws", default="."); a.add_argument("-o")  # noqa: E702
    a = sp.add_parser("ray"); a.add_argument("coords", nargs="+", type=float); a.add_argument("--ws", default="."); a.add_argument("-o")  # noqa: E702,E501
    a = ap.parse_args()
    t0 = time.time()
    o = Path(a.o or Path(a.ws) / f"outputs/.gamekit/{a.cmd}.png")
    o.parent.mkdir(parents=True, exist_ok=True)
    if a.cmd == "look":
        png, F = look(a.ws, o, a.view)
        print(f"sheet: {png}")
    elif a.cmd == "frames":
        png, F = frames(a.ws, a.anim, o)
        if png:
            print(f"image: {png}")
    else:
        if len(a.coords) % 4:
            sys.exit("ray needs groups of 4 numbers: X0 Y0 X1 Y1")
        png, F = ray(a.ws, [a.coords[i:i + 4] for i in range(0, len(a.coords), 4)], o)
        if png:
            print(f"image: {png}")
    print("\n".join(F))
    print(f"({time.time() - t0:.1f}s)", file=sys.stderr)


if __name__ == "__main__":
    main()
