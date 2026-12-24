# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""vfverify -- objective visual readback for an Aseprite -> sprite atlas -> p5.js page chain (Visual Verification Fusion).

Compares, for the CURRENT files of a workspace, three things against each other and against the PUBLIC project contract
(parsed from the task text: file paths, canvas, colours, scale, anchor, x(t), new-layer rules):
  source  the editable .aseprite read back through the Aseprite CLI (composited frames, durations, tags, layers; the new
          layer alone; the artist's layers alone vs the artist's original file in inputs/)
  atlas   the exported atlas .png + .json: every frame rebuilt from its rectangle + trim offset (spriteSourceSize) +
          sourceSize, compared pixel by pixel with the source frames (order, mirroring, staleness), durations, tags
  canvas  the page's actual <canvas> pixels after window.renderAt(t) in a fresh headless Chromium context, at times
          derived from the source durations (both edges of every frame, loop wrap, later cycles), compared with the
          expected scene (background + source frame at the contract scale and position, alpha-blended)
and returns a compact text block: checked counts, the first mismatch with a diagnosis (frame shown, mirroring, offset,
scale, smoothing, timing model), and a verdict. The verdict is OK only when every stage was checked and agreed;
anything missing / unreadable / unsupported gives INCOMPLETE (never an all-clear).

No task answers, no hidden cases: the only inputs are the contract JSON (derived from the public task text), the
workspace files and the rendered page. Nothing is written into the workspace (all scratch goes to `tmp`); the export
script is NOT run. Metadata is never trusted alone: atlas frames are rebuilt from pixels, the page is judged by pixels.

API:   contract = parse_task(task_text)          (or load_contract(ws, contracts_dir))
       w = Worker(browser_worker_cjs, ws, tmp, logdir);  res = verify(ws, contract, tmp, w.call);  print(res["text"])
CLI:   python vfverify.py --ws WS --contracts DIR --cjs browser_worker.cjs [--tmp DIR] [--json OUT]
       python vfverify.py --parse-task TASK.md
env:   ASEPRITE (default `aseprite`), STUDIO_CHROMIUM (headless shell for the worker), NODE_PATH (playwright)"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from PIL import Image

MARK = "[studio verify]"
VERSION = "vfverify 1.0"
TOL = 8              # per-channel tolerance for a canvas pixel (browser alpha blending / colour rounding)
MAX_TIMES = 16
FPS_PROBES = (6, 8, 10, 12, 15, 24, 30)


# ================================================================================================ public contract
def parse_task(text):
    """Contract from the public task text (TASK.md). Raises ValueError if a required statement is not found."""
    T = " ".join(text.split())

    def m(rx):
        r = re.search(rx, T)
        if not r:
            raise ValueError("task text: statement not found: " + rx)
        return r

    a = m(r"`(inputs/art/[\w.-]+\.aseprite)` \((\d+) × (\d+), layers (.+?) bottom to top, (\d+) frames with their own durations, tag `([^`]+)`\)")
    src = m(r"Save `(outputs/[\w./-]+\.aseprite)`")
    nl = m(r"one new layer named `([^`]+)` on top of the others")
    dr = m(r"Draw it only in `(#[0-9A-Fa-f]{6})`, at least (\d+) px in every frame, within rows (\d+)[–-](\d+) of the")
    ex = m(r"Write `(outputs/[\w./-]+\.sh)`")
    at = m(r"\(re\)exports `(outputs/[\w./-]+\.png)` and `(outputs/[\w./-]+\.json)`")
    pg = m(r"`(outputs/[\w./-]+\.html)` \(\+ your `\.js`\) is opened")
    cv = m(r"One canvas of (\d+) × (\d+) px \(pixel density (\d+)\)")
    bg = m(r"sky `(#[0-9A-Fa-f]{6})` above y = (\d+), ground `(#[0-9A-Fa-f]{6})` from y = (\d+) down")
    sc = m(r"drawn at exactly (\d+)×")
    an = m(r"stands with its bottom edge on the ground line \(y = (\d+)\) and is centred horizontally on x\(t\) = (.+?) px \(")
    m(r"the frames in order, each for its own duration, looping")
    m(r"`window\.renderAt\(t\)` draws the scene for time t seconds")
    xs = an.group(2).strip()
    w = re.fullmatch(r"(-?\d+) \+ floor\((\d+(?:\.\d+)?) t\)", xs)
    f = re.fullmatch(r"(-?\d+)", xs)
    if w:
        x = {"kind": "walk", "x0": int(w.group(1)), "v": float(w.group(2)), "text": f"x(t) = {xs}"}
    elif f:
        x = {"kind": "fixed", "x": int(f.group(1)), "text": f"x(t) = {xs}"}
    else:
        raise ValueError("task text: unsupported x(t): " + xs)
    return {"artist": a.group(1), "sprite": [int(a.group(2)), int(a.group(3))], "artist_layers": re.findall(r"`([^`]+)`", a.group(4)),
            "n_frames": int(a.group(5)), "tag": a.group(6), "source": src.group(1),
            "new_layer": {"name": nl.group(1), "colour": dr.group(1).upper(), "min_px": int(dr.group(2)), "rows": [int(dr.group(3)), int(dr.group(4))]},
            "exporter": ex.group(1), "atlas_png": at.group(1), "atlas_json": at.group(2), "page": pg.group(1),
            "canvas": [int(cv.group(1)), int(cv.group(2))], "density": int(cv.group(3)),
            "sky": bg.group(1).upper(), "sky_until": int(bg.group(2)), "ground": bg.group(3).upper(), "ground_from": int(bg.group(4)),
            "scale": int(sc.group(1)), "ground_line": int(an.group(1)), "x": x,
            "task_sha256": hashlib.sha256(text.encode()).hexdigest()}


def load_contract(ws, contracts_dir):
    """The contract whose artist file is present in the workspace (exactly one must match). -> (contract, None) | (None, why)"""
    ws, found = Path(ws), []
    for p in sorted(Path(contracts_dir).glob("*.json")):
        try:
            c = json.loads(p.read_text())
        except Exception:  # noqa
            continue
        if (ws / c["artist"]).is_file():
            found.append(c)
    if len(found) == 1:
        return found[0], None
    return None, ("no task contract matches this workspace" if not found else "several task contracts match this workspace")


def x_at(c, t):
    x = c["x"]
    return x["x"] if x["kind"] == "fixed" else x["x0"] + int(np.floor(x["v"] * t + 1e-9))


def _rgb(h):
    h = h.lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], np.float32)


def _hex(c):
    return "#%02X%02X%02X" % tuple(int(v) for v in c[:3])


def summary_line(c):
    W, H = c["canvas"]
    sw, sh = c["sprite"]
    return (f"{MARK} readback of the CURRENT files vs the task contract: canvas {W}x{H}, sky {c['sky']} / ground {c['ground']} "
            f"from y={c['ground_from']}, sprite {sw}x{sh} drawn {c['scale']}x crisp, bottom on y={c['ground_line']}, centred on "
            f"{c['x']['text']}; frames in order with the source durations, looping")


# ================================================================================================ Aseprite / atlas reading
class Unreadable(Exception):
    pass


def aseprite_bin():
    return os.environ.get("ASEPRITE", "aseprite")


def ase_frames(src, td, pre=()):
    """Composited frames (visible layers; `pre` e.g. ['--layer', n] / ['--ignore-layer', n]) via the Aseprite CLI.
    -> (list of HxWx4 uint8, durations ms, tags [(name, from, to, dir)], layer names bottom -> top)"""
    td = Path(td)
    td.mkdir(parents=True, exist_ok=True)
    png, js = td / "s.png", td / "s.json"
    cmd = [aseprite_bin(), "-b"] + list(pre) + [str(src), "--sheet", str(png), "--data", str(js), "--format", "json-array",
                                               "--sheet-type", "horizontal", "--list-tags", "--list-layers"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise Unreadable("Aseprite CLI timed out reading " + Path(src).name)
    if not js.is_file() or not png.is_file():
        raise Unreadable("Aseprite CLI could not read " + Path(src).name + ": " + (p.stdout + p.stderr).strip()[-200:])
    meta = json.loads(js.read_text())
    sheet = np.asarray(Image.open(png).convert("RGBA"))
    frames = [sheet[f["frame"]["y"]:f["frame"]["y"] + f["frame"]["h"], f["frame"]["x"]:f["frame"]["x"] + f["frame"]["w"]].copy()
              for f in meta["frames"]]
    durs = [int(f.get("duration", 0)) for f in meta["frames"]]
    tags = [(t.get("name"), t.get("from"), t.get("to"), t.get("direction")) for t in meta.get("meta", {}).get("frameTags", [])]
    layers = [l.get("name") for l in meta.get("meta", {}).get("layers", [])]
    return frames, durs, tags, layers


def read_atlas(png, js):
    """Atlas frames rebuilt from pixels: frame rect -> placed at spriteSourceSize inside sourceSize. -> dict"""
    try:
        d = json.loads(Path(js).read_text())
    except Exception as e:  # noqa
        raise Unreadable(f"{Path(js).name} is not valid JSON ({str(e)[:80]})")
    fr = d.get("frames") if isinstance(d, dict) else None
    if isinstance(fr, dict):
        items = list(fr.values())
    elif isinstance(fr, list):
        items = fr
    else:
        raise Unreadable(f"{Path(js).name} has no frames array/hash")
    try:
        sheet = np.asarray(Image.open(png).convert("RGBA"))
    except Exception as e:  # noqa
        raise Unreadable(f"{Path(png).name} is not a readable image ({str(e)[:80]})")
    out, durs, trimmed = [], [], False
    for i, f in enumerate(items):
        try:
            r = f["frame"]
            if f.get("rotated"):
                raise Unreadable(f"atlas frame {i + 1} is rotated (unsupported by this readback)")
            o = f.get("spriteSourceSize") or {"x": 0, "y": 0, "w": r["w"], "h": r["h"]}
            s = f.get("sourceSize") or {"w": r["w"], "h": r["h"]}
            x, y, w, h = (int(r[k]) for k in ("x", "y", "w", "h"))
            if x < 0 or y < 0 or x + w > sheet.shape[1] or y + h > sheet.shape[0]:
                raise Unreadable(f"atlas frame {i + 1} rectangle {x},{y} {w}x{h} lies outside the {sheet.shape[1]}x{sheet.shape[0]} png")
            full = np.zeros((int(s["h"]), int(s["w"]), 4), np.uint8)
            ox, oy = int(o["x"]), int(o["y"])
            if ox < 0 or oy < 0 or ox + w > full.shape[1] or oy + h > full.shape[0]:
                raise Unreadable(f"atlas frame {i + 1} trim offset {ox},{oy} does not fit its sourceSize")
            full[oy:oy + h, ox:ox + w] = sheet[y:y + h, x:x + w]
            trimmed = trimmed or bool(f.get("trimmed")) or (w, h) != (full.shape[1], full.shape[0])
            out.append(full)
            durs.append(f.get("duration"))
        except (KeyError, TypeError, ValueError) as e:
            raise Unreadable(f"atlas frame {i + 1} lacks frame/size data ({str(e)[:60]})")
    tags = [t.get("name") for t in (d.get("meta") or {}).get("frameTags", []) if isinstance(t, dict)]
    return {"frames": out, "durations": durs, "tags": tags, "trimmed": trimmed, "png_size": [int(sheet.shape[1]), int(sheet.shape[0])]}


def same_px(a, b):
    """number of differing pixels between two RGBA frames (transparent == transparent regardless of RGB)"""
    if a.shape != b.shape:
        return -1
    a16, b16 = a.astype(np.int16), b.astype(np.int16)
    both_clear = (a16[..., 3] == 0) & (b16[..., 3] == 0)
    diff = (np.abs(a16 - b16).max(-1) > 1) & ~both_clear
    return int(diff.sum())


def frame_at(durs, t):
    cyc = sum(durs) or 1
    ms = (t * 1000.0) % cyc
    acc = 0
    for i, d in enumerate(durs):
        if ms < acc + d:
            return i
        acc += d
    return len(durs) - 1


def sample_times(durs, c):
    """canvas check times (s): both edges of every frame (inset min(10 %, 8 ms), >= 2 ms), the loop wrap and later cycles;
    walking x(t) nudged away from integer steps."""
    n, C = len(durs), sum(durs)
    st = [sum(durs[:k]) for k in range(n)]
    ins = [max(2.0, min(8.0, 0.1 * d)) for d in durs]
    ms = []
    for k in range(n):
        ms.append(st[k] + ins[k])
        if durs[k] > 2 * ins[k]:
            ms.append(st[k] + durs[k] - ins[k])
    extra = [C + ins[0], 2 * C - ins[-1], 3 * C + st[n // 2] + durs[n // 2] / 2.0]
    room = MAX_TIMES - len(extra)
    if len(ms) > room:
        ms = [st[k] + ins[k] for k in range(n)][:room]
    ms += extra
    out = []
    for v in ms:
        best = v
        if c["x"]["kind"] == "walk":
            for dv in (0, 1, -1, 2, -2):
                f = (c["x"]["v"] * (v + dv) / 1000.0) % 1.0
                if 0.03 < f < 0.97:
                    best = v + dv
                    break
        out.append(round(best / 1000.0, 4))
    return out


# ================================================================================================ canvas model
def background(c):
    W, H = c["canvas"]
    bg = np.zeros((H, W, 3), np.float32)
    bg[:] = _rgb(c["sky"])
    bg[c["ground_from"]:] = _rgb(c["ground"])
    return bg


def blend(base, big, left, top):
    """alpha-blend an already scaled RGBA sprite onto a copy of base (float RGB) with its top-left at (left, top)"""
    out = base.copy()
    H, W = out.shape[:2]
    h, w = big.shape[:2]
    x0, y0, x1, y1 = max(left, 0), max(top, 0), min(left + w, W), min(top + h, H)
    if x1 <= x0 or y1 <= y0:
        return out
    sub = big[y0 - top:y1 - top, x0 - left:x1 - left].astype(np.float32)
    a = sub[..., 3:4] / 255.0
    out[y0:y1, x0:x1] = sub[..., :3] * a + out[y0:y1, x0:x1] * (1 - a)
    return out


def up(fr, s, mirror=False):
    f = fr[:, ::-1] if mirror else fr
    return np.repeat(np.repeat(f, s, 0), s, 1)


def box_of(c, t, s=None):
    s = s or c["scale"]
    sw, sh = c["sprite"]
    return x_at(c, t) - (sw * s) // 2, c["ground_line"] - sh * s


def nbad(a, b):
    return int((np.abs(a - b).max(-1) > TOL).sum())


def _bbox(mask):
    ys, xs = np.nonzero(mask)
    return (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())) if len(xs) else None


def best_match(act, bg, frames, c, t, scales=None, around=None, rad=2):
    """closest (frame, mirror, scale, placement) to the actual canvas near the sprite. -> dict or None"""
    fg = np.abs(act - bg).max(-1) > TOL
    bb = _bbox(fg)
    if bb is None:
        return None
    ax0, ay0, ax1, ay1 = bb
    S = c["scale"]
    if scales is None:
        scales = [S]
        for fr in frames:
            fb = _bbox(fr[..., 3] > 0)
            if fb:
                for est in ((ax1 - ax0 + 1) / (fb[2] - fb[0] + 1), (ay1 - ay0 + 1) / (fb[3] - fb[1] + 1)):
                    k = int(round(est))
                    if 1 <= k <= 8 and k not in scales and abs(est - k) < 0.15:
                        scales.append(k)
        scales = scales[:3]
    best = None
    H, W = act.shape[:2]
    for s in scales:
        for j, fr in enumerate(frames):
            for mirror in (False, True):
                big = up(fr, s, mirror)
                fb = _bbox(big[..., 3] > 0)
                if fb is None:
                    continue
                if around is not None:
                    base = [(around[0], around[1])]
                else:
                    base = [(ax0 - fb[0], ay0 - fb[1])]
                r = rad if s == S else 1
                for bl, bt in base:
                    for dy in range(-r, r + 1):
                        for dx in range(-r, r + 1):
                            left, top = bl + dx, bt + dy
                            wx0, wy0 = max(0, min(ax0, left) - 2), max(0, min(ay0, top) - 2)
                            wx1, wy1 = min(W, max(ax1 + 1, left + big.shape[1]) + 2), min(H, max(ay1 + 1, top + big.shape[0]) + 2)
                            cand = blend(bg[wy0:wy1, wx0:wx1], big, left - wx0, top - wy0)
                            k = nbad(act[wy0:wy1, wx0:wx1], cand)
                            if best is None or k < best["bad"]:
                                best = {"bad": k, "frame": j, "mirror": mirror, "scale": s, "left": left, "top": top,
                                        "fg_px": int(fg.sum()), "bbox": bb}
    return best


def crisp_stats(act, bg, m, frames):
    """distinct colours inside the drawn sprite area vs the colours the sprite + background can produce at this frame"""
    x0, y0, x1, y1 = m["bbox"]
    reg = np.rint(act[y0:y1 + 1, x0:x1 + 1]).astype(np.int16)
    fg = np.abs(act[y0:y1 + 1, x0:x1 + 1] - bg[y0:y1 + 1, x0:x1 + 1]).max(-1) > TOL
    got = {tuple(v) for v in reg[fg].tolist()}
    exp = blend(bg, up(frames[m["frame"]], m["scale"], m["mirror"]), m["left"], m["top"])
    ereg = np.rint(exp[y0:y1 + 1, x0:x1 + 1]).astype(np.int16)
    want = {tuple(v) for v in ereg.reshape(-1, 3).tolist()}
    wantarr = np.array(sorted(want), np.int16) if want else np.zeros((0, 3), np.int16)
    foreign = 0
    for v in got:
        if not len(wantarr) or np.abs(wantarr - np.array(v, np.int16)).max(-1).min() > TOL:
            foreign += 1
    return len(got), len(want), foreign


# ================================================================================================ the readback
class Rep:
    def __init__(self):
        self.lines, self.stage, self.first = [], {}, {}
        self.checks_ok, self.checks = 0, 0

    def check(self, ok):
        self.checks += 1
        self.checks_ok += bool(ok)
        return ok

    def set(self, stage, status, msg=None):
        """stage status only gets worse (ok < incomplete < mismatch); the message of the first worst event is kept"""
        order = {"ok": 0, "incomplete": 1, "mismatch": 2}
        cur = self.stage.get(stage)
        if cur is None or order[status] > order[cur]:
            self.stage[stage] = status
            if status != "ok":
                self.first[stage] = msg


def _durs(d):
    return "/".join(str(x) for x in d)


def check_source(ws, c, td, R, cache):
    """-> (frames, durations) of the current source, or (None, None)"""
    src, art = ws / c["source"], ws / c["artist"]
    nl = c["new_layer"]
    R.set("source", "ok")
    if not src.is_file():
        R.set("source", "incomplete", f"{c['source']} does not exist")
        R.lines.append(f"source {c['source']}: missing -> not checked")
        return None, None
    try:
        sf, sd, stags, slayers = ase_frames(src, td / "src")
    except Unreadable as e:
        R.set("source", "incomplete", str(e))
        R.lines.append(f"source {c['source']}: {e} -> not checked")
        return None, None
    head = (f"source {c['source']}: {len(sf)} frames {_durs(sd)} ms (cycle {sum(sd)}), tags "
            f"{','.join(f'{t[0]} {t[1] + 1}-{t[2] + 1}' for t in stags) or 'none'}, layers {','.join(slayers)}")
    probs = []
    sw, sh = c["sprite"]
    if not R.check(sf and sf[0].shape[1] == sw and sf[0].shape[0] == sh):
        probs.append(f"sprite is {sf[0].shape[1]}x{sf[0].shape[0]} px, task {sw}x{sh}" if sf else "no frames")
    ah = hashlib.sha256(art.read_bytes()).hexdigest() if art.is_file() else None
    if ah and cache.get("art_sha") != ah:
        try:
            af, ad, atags, alayers = ase_frames(art, td / "art")
            cache.update(art_sha=ah, art=(af, ad, atags, alayers))
        except Unreadable:
            cache.pop("art", None)
    if not ah or "art" not in cache:
        R.set("source", "incomplete", f"{c['artist']} unreadable: artist comparison not checked")
        probs.append(f"{c['artist']} unreadable (artist comparison not checked)")
    else:
        af, ad, atags, alayers = cache["art"]
        if not R.check(len(sf) == len(af)):
            probs.append(f"{len(sf)} frames, the artist's file has {len(af)}")
        if not R.check(sd == ad):
            probs.append(f"durations {_durs(sd)} ms differ from the artist's {_durs(ad)} ms")
        if not R.check(stags == atags):
            probs.append(f"tags {stags} differ from the artist's {atags}")
        want = list(alayers) + [nl["name"]]
        if not R.check(slayers == want):
            probs.append(f"layers bottom->top {','.join(slayers)}; task: {','.join(want)} ({nl['name']} new, on top)")
        if nl["name"] in slayers:
            try:
                kf = ase_frames(src, td / "keep", ["--ignore-layer", nl["name"]])[0]
                diffs = [same_px(a, b) for a, b in zip(kf, af)] if len(kf) == len(af) else None
                if not R.check(diffs is not None and not any(diffs)):
                    bad = [i + 1 for i, d in enumerate(diffs or []) if d]
                    probs.append("the artist's layers changed" + (f" in frame(s) {bad} ({sum(diffs)} px)" if bad else ""))
            except Unreadable as e:
                R.set("source", "incomplete", str(e))
                probs.append(f"artist layers not checked: {e}")
    if nl["name"] in slayers:
        try:
            lf = ase_frames(src, td / "new", ["--layer", nl["name"]])[0]
            col = _rgb(nl["colour"]).astype(np.int16)
            pxs, rows, other = [], [], {}
            for fr in lf:
                a = fr[..., 3] > 0
                pxs.append(int(a.sum()))
                ys = np.nonzero(a)[0]
                rows.append((int(ys.min()), int(ys.max())) if len(ys) else None)
                for v in {tuple(x) for x in fr[a][:, :3].astype(np.int16).tolist()}:
                    if tuple(v) != tuple(col.tolist()):
                        other[_hex(v)] = other.get(_hex(v), 0) + int((np.abs(fr[a][:, :3].astype(np.int16) - np.array(v)).max(-1) == 0).sum())
            r0, r1 = nl["rows"]
            lo = [i + 1 for i, p in enumerate(pxs) if p < nl["min_px"]]
            out = [i + 1 for i, r in enumerate(rows) if r and (r[0] < r0 or r[1] > r1)]
            if not R.check(not lo):
                probs.append(f"layer {nl['name']}: frame(s) {lo} have fewer than {nl['min_px']} px ({'/'.join(map(str, pxs))})")
            if not R.check(not other):
                probs.append(f"layer {nl['name']}: colours other than {nl['colour']}: " + ", ".join(f"{k} ({v} px)" for k, v in list(other.items())[:3]))
            if not R.check(not out):
                probs.append(f"layer {nl['name']}: pixels outside rows {r0}-{r1} in frame(s) {out}")
            head += f"; {nl['name']} px/frame {'/'.join(map(str, pxs))}"
        except Unreadable as e:
            R.set("source", "incomplete", str(e))
            probs.append(f"layer {nl['name']} not checked: {e}")
    elif not R.check(False):
        pass
    if probs:
        if any(not p.endswith("not checked)") and "not checked:" not in p for p in probs):
            R.set("source", "mismatch", "source: " + probs[0])
        R.lines.append(head + " -> MISMATCH: " + "; ".join(probs[:3]))
    else:
        R.lines.append(head + f" -> ok (task + artist's {c['artist']}: layers/frames/durations/tag kept, {nl['name']} rules)")
    return sf, sd


def check_atlas(ws, c, sf, sd, R, cache):
    png, js = ws / c["atlas_png"], ws / c["atlas_json"]
    name = f"atlas {c['atlas_png']} + .json"
    R.set("atlas", "ok")
    miss =[p for p, q in ((c["atlas_png"], png), (c["atlas_json"], js)) if not q.is_file()]
    if miss:
        R.set("atlas", "incomplete", f"{', '.join(miss)} missing")
        R.lines.append(f"{name}: {', '.join(miss)} missing -> not checked")
        return None
    try:
        A = read_atlas(png, js)
    except Unreadable as e:
        R.set("atlas", "incomplete", str(e))
        R.lines.append(f"{name}: {e} -> not checked")
        return None
    n = len(A["frames"])
    if sf is None:
        R.set("atlas", "incomplete", "source unreadable: atlas pixels not compared")
        R.lines.append(f"{name}: {n} frames, durations {_durs(A['durations'])}; source unavailable -> not compared")
        return A
    sw, sh = c["sprite"]
    note, probs, order = "", [], []
    frames = A["frames"]
    if frames and frames[0].shape[:2] != (sh, sw):
        k = frames[0].shape[1] // sw
        if k > 1 and frames[0].shape[1] == sw * k and frames[0].shape[0] == sh * k and all(f.shape == frames[0].shape for f in frames):
            frames = [f[::k, ::k] for f in frames]
            note = f" (exported at {k}x; compared at 1x)"
        else:
            probs.append(f"frame size {frames[0].shape[1]}x{frames[0].shape[0]} (sourceSize), sprite {sw}x{sh}")
    art = (cache.get("art") or (None,))[0]
    matched = 0
    if not probs:
        for i, fa in enumerate(frames):
            if i < len(sf) and same_px(fa, sf[i]) == 0:
                matched += 1
                order.append(str(i + 1))
                continue
            j = next((j for j in range(len(sf)) if same_px(fa, sf[j]) == 0), None)
            jm = next((j for j in range(len(sf)) if same_px(fa[:, ::-1], sf[j]) == 0), None)
            ja = next((j for j in range(len(art or [])) if same_px(fa, art[j]) == 0), None)
            if j is not None:
                order.append(str(j + 1))
                probs.append(f"atlas frame {i + 1} = source frame {j + 1} (order differs)")
            elif jm is not None:
                order.append(f"{jm + 1}m")
                probs.append(f"atlas frame {i + 1} = source frame {jm + 1} mirrored")
            elif ja is not None:
                order.append("?")
                probs.append(f"atlas frame {i + 1} = the artist's ORIGINAL frame {ja + 1} without your changes (stale export)")
            else:
                order.append("?")
                d = same_px(fa, sf[i]) if i < len(sf) else -1
                probs.append(f"atlas frame {i + 1} matches no current source frame" + (f" ({d} px differ from source frame {i + 1}: stale or edited export)" if d > 0 else ""))
    R.check(not probs and n == len(sf))
    if n != len(sf):
        probs.insert(0, f"{n} atlas frames, source has {len(sf)}")
    if not R.check(list(A["durations"]) == list(sd)):
        probs.append(f"durations {_durs(A['durations'])} ms, source {_durs(sd)} ms")
    if not R.check(c["tag"] in A["tags"]):
        probs.append(f"tag {c['tag']} missing from atlas meta (tags {A['tags']})")
    head = (f"{name}: {n} frames{' (trimmed)' if A['trimmed'] else ''}{note}, pixels rebuilt from rect + trim offset: "
            f"{matched}/{len(sf)} equal the source frames in order" + (f" [atlas order {' '.join(order)}]" if order and matched != len(sf) else "")
            + f"; durations {_durs(A['durations'])}")
    if probs:
        R.set("atlas", "mismatch", "atlas: " + probs[0])
        R.lines.append(head + " -> MISMATCH: " + "; ".join(probs[:3]))
    else:
        R.lines.append(head + " -> ok")
    return A


def check_canvas(ws, c, sf, sd, A, R, call, tmp):
    page = ws / c["page"]
    R.set("canvas", "ok")
    if not page.is_file():
        R.set("canvas", "incomplete", f"{c['page']} does not exist")
        R.lines.append(f"canvas {c['page']}: page missing -> not checked")
        return
    if sf is None:
        R.set("canvas", "incomplete", "source unreadable: no expected frames")
        R.lines.append(f"canvas {c['page']}: no readable source frames -> not checked")
        return
    times = sample_times(sd, c)
    W, H = c["canvas"]
    req = {"id": int(time.time() * 1000), "path": c["page"], "size": [max(960, W + 40), max(600, H + 40)], "reload": True,
           "look": {"times": times}, "js": "document.querySelectorAll('canvas').length", "timeout_s": 10}
    r = call(req)
    errs = list(r.get("errors") or []) + [x for x in (r.get("console") or []) if x.startswith("error")]
    if not r.get("ok"):
        why = "; ".join(errs)[:300] or "page failed"
        if "renderAt" in why or "waitForFunction" in why or "Timeout" in why:
            r2 = call({"id": req["id"] + 1, "path": c["page"], "size": req["size"], "js": "typeof window.renderAt", "timeout_s": 10})
            ty = (r2.get("js_result") or "?").strip('"')
            why = f"window.renderAt is {ty} 10 s after load (the test hook is required)" if ty != "function" else why
        R.set("canvas", "incomplete", f"page: {why}")
        R.lines.append(f"canvas {c['page']}: {why} -> not checked")
        return
    cv = r.get("canvas")
    ncanv = r.get("js_result")
    bg = background(c)
    n_ok, first, seq, results = 0, None, [], []
    acts = []
    for f in r.get("frames", []):
        im = Image.open(f["png"])
        alpha_lt = im.mode == "RGBA" and int(np.asarray(im)[..., 3].min()) < 255
        act = np.asarray(im.convert("RGB"), np.float32)
        acts.append((f["t"], act, alpha_lt))
        try:
            os.unlink(f["png"])
        except OSError:
            pass
    if not R.check(cv == [W, H]):
        msg = f"canvas is {cv[0]}x{cv[1]} px, task {W}x{H} (pixel density {c['density']})" if cv else "no <canvas> size"
        R.set("canvas", "mismatch", "canvas: " + msg)
        R.lines.append(f"canvas {c['page']} via renderAt: {msg} -> MISMATCH")
        return
    if ncanv not in (None, "1"):
        R.check(False)
        R.set("canvas", "mismatch", f"canvas: {ncanv} <canvas> elements, task: one")
    for t, act, alpha_lt in acts:
        k = frame_at(sd, t)
        left, top = box_of(c, t)
        exp = blend(bg, up(sf[k], c["scale"]), left, top)
        bad = nbad(act, exp)
        ok = bad == 0 and not alpha_lt
        n_ok += ok
        results.append((t, k, bad, ok))
        if not ok and first is None:
            first = (t, k, act, exp, left, top, bad, alpha_lt)
    R.check(n_ok == len(acts) and len(acts) == len(times))
    head = (f"canvas {c['page']} via renderAt in a fresh browser: {W}x{H}, {n_ok}/{len(times)} times match the expected pixels "
            f"(t={', '.join(f'{t:g}' for t in times[:4])}, ... {times[-1]:g} s: both edges of each frame, loop wrap, later cycles)")
    if errs:
        head += f"; {len(errs)} page error(s): {errs[0][:120]}"
    if ncanv not in (None, "1"):
        head += f"; {ncanv} <canvas> elements (task: one)"
    if first is None and len(acts) == len(times):
        R.lines.append(head + (" -> MISMATCH" if R.stage.get("canvas") == "mismatch" else " -> ok"))
        return
    if first is None:
        R.set("canvas", "incomplete", f"only {len(acts)} of {len(times)} frames rendered")
        R.lines.append(head + " -> INCOMPLETE")
        return
    t, k, act, exp, left, top, bad, alpha_lt = first
    S = c["scale"]
    sw, sh = c["sprite"]
    d = [f"first mismatch t={t:g} s: expected frame {k + 1} at {S}x, box x {left}..{left + sw * S - 1}, y {top}..{top + sh * S - 1}; {bad} px differ"]
    if alpha_lt:
        d.append("canvas has transparent pixels (background not painted?)")
    for (px, py) in ((3, 3), (W - 4, 3), (3, H - 4), (W - 4, H - 4)):
        if np.abs(act[py, px] - bg[py, px]).max() > TOL:
            d.append(f"background at ({px},{py}) is {_hex(act[py, px])}, task {_hex(bg[py, px])}")
            break
    m = best_match(act, bg, sf, c, t)
    if m is None:
        d.append("page: nothing drawn over the background (no sprite)")
    else:
        area = max(1, sw * sh * S * S)
        dx, dy = m["left"] - box_of(c, t, m["scale"])[0], m["top"] - box_of(c, t, m["scale"])[1]
        if m["bad"] <= max(9, area // 50):
            what = f"page shows frame {m['frame'] + 1}" + (" MIRRORED (faces the wrong way)" if m["mirror"] else "") + f" at {m['scale']}x"
            if m["scale"] != S:
                what += f" (task {S}x)"
            if dx or dy:
                what += f", box offset dx {dx:+d} dy {dy:+d} px from the task position"
            if m["frame"] != k:
                what += f" (wrong frame: expected {k + 1})"
            d.append(what + (f"; {m['bad']} px still differ" if m["bad"] else ""))
        else:
            ng, nw, foreign = crisp_stats(act, bg, m, sf)
            what = (f"page: closest is frame {m['frame'] + 1}{' mirrored' if m['mirror'] else ''} at {m['scale']}x, dx {dx:+d} dy {dy:+d}, "
                    f"still {m['bad']} px differ")
            if foreign > max(6, nw // 2):
                what += f"; NOT CRISP: {foreign} blended colours not produced by the sprite (smoothing / scaling filter on?)"
            d.append(what)
        # frame sequence over all checked times at the found placement model
        if m["bad"] <= max(9, area // 50):
            for tt, kk, bb, okk in results:
                if okk:
                    seq.append(kk)
                    continue
                act2 = next(a for x, a, _ in acts if x == tt)
                bl, bt = box_of(c, tt, m["scale"])
                mm = best_match(act2, bg, sf, c, tt, scales=[m["scale"]], around=(bl + dx, bt + dy), rad=0)
                seq.append(mm["frame"] if mm and mm["bad"] <= max(9, area // 50) else None)
            src_seq = [frame_at(sd, tt) for tt, *_ in results]
            shown = " ".join("?" if v is None else str(v + 1) for v in seq)
            hint = ""
            ad = A["durations"] if A else None
            if ad and all(isinstance(x, (int, float)) and x > 0 for x in ad) and len(ad) == len(sd) and list(ad) != list(sd) \
                    and seq == [frame_at(ad, tt) for tt, *_ in results]:
                hint = " = the ATLAS durations (atlas timing differs from the source)"
            else:
                for fps in FPS_PROBES:
                    if seq == [int(tt * fps + 1e-9) % len(sd) for tt, *_ in results]:
                        hint = f" = a constant {fps} fps, not the source durations"
                        break
            if seq != src_seq:
                d.append(f"frames shown at the checked times: {shown}; source timing: {' '.join(str(v + 1) for v in src_seq)}{hint}")
    R.set("canvas", "mismatch", "canvas: " + d[0])
    R.lines.append(head + " -> MISMATCH")
    R.lines.append("  " + "; ".join(d))


def verify(ws, c, tmp, call, linked=None):
    """-> dict(text, verdict, stages, first, checks_ok, checks, times)"""
    ws = Path(ws).resolve()
    t0 = time.time()
    R = Rep()
    cache = verify.cache.setdefault(str(ws), {})
    td = Path(tempfile.mkdtemp(prefix="vf_", dir=str(tmp) if tmp else None))
    try:
        R.lines.append(summary_line(c))
        if linked and (linked.get("source") != c["source"] or linked.get("target") != c["page"] or linked.get("asset") != c["atlas_png"]):
            R.lines.append(f"note: the studio chain links {linked.get('source')} -> {linked.get('asset')} -> {linked.get('target')}; "
                           f"this readback checks the task's files {c['source']}, {c['atlas_png']}, {c['page']}")
        sf, sd = check_source(ws, c, td, R, cache)
        A = check_atlas(ws, c, sf, sd, R, cache)
        try:
            check_canvas(ws, c, sf, sd, A, R, call, td)
        except Exception as e:  # noqa
            R.set("canvas", "incomplete", f"canvas readback failed: {str(e)[:160]}")
            R.lines.append(f"canvas: readback failed ({str(e)[:160]}) -> not checked")
    finally:
        shutil.rmtree(td, ignore_errors=True)
    st = {k: R.stage.get(k, "incomplete") for k in ("source", "atlas", "canvas")}
    for k in st:
        if k not in R.stage:
            R.first.setdefault(k, "not reached")
    mism = [k for k in st if st[k] == "mismatch"]
    inc = [k for k in st if st[k] == "incomplete"]
    if mism:
        verdict = "MISMATCH"
        tail = f"verdict: MISMATCH ({R.checks_ok}/{R.checks} checks agree; first: {R.first.get(mism[0])})"
        if inc:
            tail += f"; also not checked: {', '.join(inc)}"
    elif inc:
        verdict = "INCOMPLETE"
        tail = (f"verdict: INCOMPLETE -- not checked: " + "; ".join(f"{k} ({R.first.get(k)})" for k in inc)
                + f"; {R.checks_ok}/{R.checks} checks agree. This is NOT an all-clear.")
    else:
        verdict = "OK"
        tail = (f"verdict: OK ({R.checks_ok}/{R.checks} checks agree: source = task + artist's file, atlas = source pixels/order/durations, "
                f"page canvas = expected pixels at every checked time; current files only)")
    R.lines.append(tail)
    return {"text": "\n".join(R.lines), "verdict": verdict, "stages": st, "first": {k: v for k, v in R.first.items() if v},
            "checks_ok": R.checks_ok, "checks": R.checks, "secs": round(time.time() - t0, 3), "version": VERSION}


verify.cache = {}


# ================================================================================================ browser worker client
class Worker:
    """client of browser_worker.cjs (resident headless Chromium; JSON line per request / reply)"""

    def __init__(self, cjs, ws, tmp, logdir):
        self.cjs, self.ws, self.tmp, self.logdir, self.proc = str(cjs), str(ws), str(tmp), Path(logdir), None

    def _start(self):
        self.logdir.mkdir(parents=True, exist_ok=True)
        Path(self.tmp).mkdir(parents=True, exist_ok=True)
        err = (self.logdir / "browser_worker.log").open("a")
        self.proc = subprocess.Popen([shutil.which("node") or "node", self.cjs, self.ws, self.tmp], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=err, text=True, cwd=self.ws)

    def call(self, req):
        for _ in (0, 1):
            if self.proc is None or self.proc.poll() is not None:
                self._start()
            try:
                self.proc.stdin.write(json.dumps(req) + "\n")
                self.proc.stdin.flush()
                line = self.proc.stdout.readline()
                if line:
                    return json.loads(line)
            except (BrokenPipeError, OSError, json.JSONDecodeError):
                pass
            self.close()
        return {"ok": False, "errors": ["verification browser failed twice"]}

    def close(self):
        p, self.proc = self.proc, None
        if p is not None and p.poll() is None:
            try:
                p.stdin.close()
                p.wait(timeout=10)
            except Exception:  # noqa
                p.kill()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--parse-task")
    ap.add_argument("--ws")
    ap.add_argument("--contracts")
    ap.add_argument("--cjs")
    ap.add_argument("--tmp")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    if a.parse_task:
        print(json.dumps(parse_task(Path(a.parse_task).read_text(encoding="utf-8")), indent=1))
        return 0
    c, why = load_contract(a.ws, a.contracts)
    tmp = Path(a.tmp or tempfile.mkdtemp(prefix="vfcli_"))
    if c is None:
        res = {"text": f"{MARK} INCOMPLETE: {why}. This is NOT an all-clear.", "verdict": "INCOMPLETE", "stages": {}, "first": {}}
    else:
        w = Worker(a.cjs, Path(a.ws).resolve(), tmp / "browser", tmp / "log")
        try:
            res = verify(a.ws, c, tmp, w.call)
        finally:
            w.close()
    print(res["text"])
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
