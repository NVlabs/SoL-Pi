#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""ldtkkit - native kit for LDtk worlds imported into Godot 4.7 (godot-ldtk-importer; real engine, real renderer).

  ldtkkit look [--ws .] [-o sheet.png] [--view all|game|ldtk]
                 ONE sheet: the Godot project's main scene rendered by Godot itself (X11, gl_compatibility, Mesa
                 llvmpipe) with the .ldtk entity rectangles (cyan) and the game nodes' positions (red +) drawn on top,
                 and the same world drawn straight from inputs/*.ldtk (tile layers, IntGrid colours, entity
                 rectangles + pivot dots) for comparison; plus <= 10 fact lines: project, the .ldtk content, level
                 nodes, entity nodes vs .ldtk rectangle centres, solid tiles + IntGrid wall/water, per-level draw
                 order, bodies after settling, render status, freshness against inputs/
  ldtkkit entity KEY [--ws .] [-o entity.png]
                 one entity (KEY = identifier as named by the importer, e.g. Door, Coin2, or an iid prefix): its .ldtk
                 data (px, pivot, size, rectangle centre) next to the game node (class, groups, global position,
                 collision shapes, draw rank), with an enlarged crop of the render
  ldtkkit ray X0 Y0 X1 Y1 [...] [--ws .] [-o ray.png]
                 physics rays (world px) in the settled main scene (characters excluded): hit point, normal, collider;
                 drawn on the render, IntGrid Wall cells outlined

The game project is outputs/game/ (or the first outputs/**/project.godot). ldtkkit works on a private copy in
outputs/.ldtkkit/ (your project is never modified): `godot --headless --import` (runs the project's own LDtk import
plugin), a headless Godot probe script, and one windowed Godot render. Images go where -o says (default
outputs/.ldtkkit/); open them with your image viewer / Read tool. Nothing is estimated."""
import argparse
import json
import shutil
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gamekit as GK  # noqa: E402  (import cache, real render, sheet helpers)

LK = HERE / "godot_ldtk" / "lk_probe.gd"
INTGRID_ALPHA = 150


# ------------------------------------------------------------------------------------------------ the .ldtk itself
def ldtk_file(ws):
    c = sorted(Path(ws, "inputs").glob("*.ldtk"))
    return c[0] if c else None


def model(ws):
    """levels, entities (world rectangle + centre), IntGrid grids, tile layers - straight from the .ldtk JSON"""
    f = ldtk_file(ws)
    if f is None:
        return None
    d = json.loads(f.read_text())
    ldefs = {L["uid"]: L for L in d["defs"]["layers"]}
    ts = {t["uid"]: t for t in d["defs"]["tilesets"]}
    M = {"file": f, "levels": [], "entities": [], "order": [L["identifier"] for L in d["defs"]["layers"]], "tilesets": ts}
    for lv in d["levels"]:
        L = {"name": lv["identifier"], "x": lv["worldX"], "y": lv["worldY"], "w": lv["pxWid"], "h": lv["pxHei"],
             "bg": lv.get("__bgColor") or d.get("bgColor") or "#000000", "layers": []}
        for li in reversed(lv["layerInstances"] or []):   # bottom first
            g = li["__gridSize"]
            ent = {"name": li["__identifier"], "type": li["__type"], "g": g, "ox": li["__pxTotalOffsetX"],
                   "oy": li["__pxTotalOffsetY"], "visible": li["visible"]}
            if li["__type"] in ("Tiles", "AutoLayer", "IntGrid"):
                tiles = li["gridTiles"] + li["autoLayerTiles"]
                ent["tiles"] = [(t["px"][0], t["px"][1], t["src"][0], t["src"][1], t["f"]) for t in tiles]
                ent["tileset"] = li["__tilesetRelPath"]
            if li["__type"] == "IntGrid":
                vals = {v["value"]: (v["identifier"], v["color"]) for v in ldefs[li["layerDefUid"]]["intGridValues"]}
                cw = li["__cWid"]
                ent["grid"] = [li["intGridCsv"][r * cw:(r + 1) * cw] for r in range(li["__cHei"])]
                ent["values"] = vals
            if li["__type"] == "Entities":
                for e in li["entityInstances"]:
                    w, h = e["width"], e["height"]
                    pvx, pvy = e["__pivot"]
                    x0 = L["x"] + li["__pxTotalOffsetX"] + e["px"][0] - pvx * w
                    y0 = L["y"] + li["__pxTotalOffsetY"] + e["px"][1] - pvy * h
                    M["entities"].append({"id": e["__identifier"], "iid": e["iid"], "level": L["name"], "px": e["px"],
                                          "pivot": (pvx, pvy), "size": (w, h), "rect": (x0, y0, x0 + w, y0 + h),
                                          "c": (x0 + w / 2, y0 + h / 2), "color": e["__smartColor"]})
            L["layers"].append(ent)
        M["levels"].append(L)
    # importer-style names (Coin, Coin2, ...) per entity layer, in file order
    seen = {}
    for e in M["entities"]:
        k = (e["level"], e["id"])
        seen[k] = seen.get(k, 0) + 1
        e["name"] = e["id"] + ("" if seen[k] == 1 else str(seen[k]))
    return M


def _rgb(hexs, a=255):
    h = hexs.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a)


def draw_ldtk(M, ws):
    """the world as LDtk shows it: layers bottom-up, IntGrid as translucent colour cells, entities as rectangles"""
    from PIL import Image, ImageDraw
    W = max(L["x"] + L["w"] for L in M["levels"])
    H = max(L["y"] + L["h"] for L in M["levels"])
    im = Image.new("RGBA", (int(W), int(H)), (40, 40, 40, 255))
    cache = {}
    for L in M["levels"]:
        im.paste(Image.new("RGBA", (L["w"], L["h"]), _rgb(L["bg"])), (L["x"], L["y"]))
        for ly in L["layers"]:
            if not ly["visible"]:
                continue
            ox, oy = L["x"] + ly["ox"], L["y"] + ly["oy"]
            if ly.get("tiles") and ly.get("tileset"):
                p = (M["file"].parent / ly["tileset"]).resolve()
                if p not in cache:
                    cache[p] = Image.open(p).convert("RGBA") if p.is_file() else None
                src = cache[p]
                if src is not None:
                    g = ly["g"]
                    for x, y, sx, sy, f in ly["tiles"]:
                        t = src.crop((sx, sy, sx + g, sy + g))
                        if f & 1:
                            t = t.transpose(Image.FLIP_LEFT_RIGHT)
                        if f & 2:
                            t = t.transpose(Image.FLIP_TOP_BOTTOM)
                        im.alpha_composite(t, (ox + x, oy + y))
            if ly.get("grid"):
                ov = Image.new("RGBA", im.size, (0, 0, 0, 0))
                d = ImageDraw.Draw(ov)
                g = ly["g"]
                for r, row in enumerate(ly["grid"]):
                    for c, v in enumerate(row):
                        if v in ly["values"]:
                            d.rectangle((ox + c * g, oy + r * g, ox + (c + 1) * g - 1, oy + (r + 1) * g - 1),
                                        fill=_rgb(ly["values"][v][1], INTGRID_ALPHA))
                im.alpha_composite(ov)
            if ly["type"] == "Entities":
                ov = Image.new("RGBA", im.size, (0, 0, 0, 0))
                d = ImageDraw.Draw(ov)
                for e in M["entities"]:
                    if e["level"] != L["name"]:
                        continue
                    x0, y0, x1, y1 = e["rect"]
                    d.rectangle((x0, y0, x1 - 1, y1 - 1), fill=_rgb(e["color"], 140), outline=_rgb(e["color"]))
                    px, py = L["x"] + ly["ox"] + e["px"][0], L["y"] + ly["oy"] + e["px"][1]
                    d.ellipse((px - 1.5, py - 1.5, px + 1.5, py + 1.5), fill=(255, 255, 255, 255))
                im.alpha_composite(ov)
    return im.convert("RGB")


# ------------------------------------------------------------------------------------------------ Godot side
def _work(ws):
    w = Path(ws) / "outputs/.ldtkkit"
    w.mkdir(parents=True, exist_ok=True)
    return w


# the importer reports these while it builds nodes outside a scene tree; they are not import failures
BENIGN = ("not in a scene tree", "Cannot get path of node", "leaked at exit")


def prepare(ws, work):
    game, note = GK.prepare(ws, work)
    if game is not None:
        shutil.copy2(LK, game / "__ldtkkit_probe.gd")
        if note and note.startswith("import rc=0"):
            log = (Path(work) / "import.log").read_text(errors="replace") if (Path(work) / "import.log").exists() else ""
            errs = [l.strip()[:160] for l in log.splitlines() if "ERROR" in l and not any(b in l for b in BENIGN)][:3]
            note = f"import rc=0; {errs}" if errs else None
    return game, note


def probe(game, work, rays=(), settle=120):
    out = Path(work) / "probe"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    rc, log = GK._run([GK._exe("godot"), "--headless", "--path", str(game), "--script", "res://__ldtkkit_probe.gd", "--",
                       str(out), str(settle), json.dumps([list(r) for r in rays])], work, 300)
    (Path(work) / "probe.log").write_text(log)
    P = json.loads((out / "probe.json").read_text()) if (out / "probe.json").exists() else {"stage": "none", "errors": []}
    if rc != 0 or P.get("stage") != "done":
        P["errors"] = P.get("errors", []) + [f"probe rc={rc} stage={P.get('stage')}"] + \
            [l.strip()[:160] for l in log.splitlines() if "ERROR" in l or "SCRIPT" in l][:3]
    return P


def _match(M, P):
    """pair .ldtk entities with game nodes: by meta ldtk_iid, else importer placeholder iid"""
    nodes = P.get("entities") or []
    out = []
    for e in M["entities"] if M else []:
        cand = [n for n in nodes if n["iid"] == e["iid"] and n["has_meta_iid"]] or \
               [n for n in nodes if n["iid"] == e["iid"]]
        out.append((e, cand))
    return out


def _f(p):
    return "?" if p is None else f"({p[0]:g}, {p[1]:g})"


def entity_line(M, P):
    pairs = _match(M, P)
    if not pairs:
        return None
    n_meta = sum(1 for _, c in pairs if c and c[0]["has_meta_iid"])
    ph = sum(1 for n in P.get("entities") or [] if n["placeholder"])
    off = []
    for e, c in pairs:
        if not c:
            off.append(f"{e['level']}/{e['name']}: no node")
        elif "pos" in c[0] and (abs(c[0]["pos"][0] - e["c"][0]) > 0.5 or abs(c[0]["pos"][1] - e["c"][1]) > 0.5):
            off.append(f"{e['level']}/{e['name']} {c[0]['class']} at {_f(c[0]['pos'])} vs rect centre {_f(e['c'])}")
    kinds = {}
    for _, c in pairs:
        if c:
            kinds[c[0]["class"]] = kinds.get(c[0]["class"], 0) + 1
    s = (f"entities: {len(pairs)} in the .ldtk; game nodes with meta ldtk_iid {n_meta} "
         f"({', '.join(f'{k} {v}' for k, v in sorted(kinds.items()))}); importer placeholders left {ph}; ")
    return s + (f"all {len(pairs)} at their LDtk rectangle centre" if not off else
                f"{len(pairs) - len(off)}/{len(pairs)} at the rectangle centre; " + "; ".join(off[:3]))


def ldtk_line(M):
    cnt = {}
    for e in M["entities"]:
        cnt[e["id"]] = cnt.get(e["id"], 0) + 1
    ig = {}
    for L in M["levels"]:
        for ly in L["layers"]:
            for row in ly.get("grid") or []:
                for v in row:
                    if v in ly["values"]:
                        ig[ly["values"][v][0]] = ig.get(ly["values"][v][0], 0) + 1
    return (f"{M['file'].name}: levels " + ", ".join(f"{L['name']} ({L['x']}, {L['y']}) {L['w']}x{L['h']}" for L in M["levels"])
            + f"; layers top->bottom {M['order']}; entities " + ", ".join(f"{k} {v}" for k, v in cnt.items())
            + "; IntGrid cells " + ", ".join(f"{k} {v}" for k, v in ig.items()))


def level_line(M, P):
    got = {L["name"]: L for L in P.get("levels") or []}
    parts = []
    for L in M["levels"]:
        g = got.get(L["name"])
        parts.append(f"{L['name']} " + ("missing" if g is None else f"at {_f(g['pos'])}"
                                         + ("" if abs(g["pos"][0] - L["x"]) <= 0.5 and abs(g["pos"][1] - L["y"]) <= 0.5
                                            else f" (LDtk ({L['x']}, {L['y']}))")))
    return "game level nodes: " + "; ".join(parts)


def solid_line(P):
    tiles = {}
    for t in P.get("tilemaps") or []:
        for s in t["solid_tiles"]:
            tiles[(s[0], s[1], s[2])] = s[3]
    used = {}
    for t in P.get("tilemaps") or []:
        st = {(s[0], s[1], s[2]) for s in t["solid_tiles"]}
        n = sum(1 for c in t["used"] if (c[2], c[3], c[4]) in st)
        if n and t["collision_enabled"]:
            used[t["path"]] = n
    statics = [n for n in P.get("entities") or [] if n["class"] in ("StaticBody2D", "AnimatableBody2D")]
    s = ("solid tiles (collision polygons): " + (", ".join(f"source {k[0]} {v or ''} atlas ({k[1]},{k[2]})"
                                                       for k, v in sorted(tiles.items())) or "none")
         + "; solid cells placed: " + (", ".join(f"{p} {n}" for p, n in used.items()) or "none"))
    if statics:
        s += f"; other static bodies under levels: {len(statics)} ({statics[0]['path']})"
    return s


def draw_lines(M, P):
    L = []
    tms = P.get("tilemaps") or []
    ents = P.get("entities") or []
    for lv in M["levels"]:
        items = [(t["draw"][0], t["draw"][1], t["name"]) for t in tms if t["level"] == lv["name"] and t["draw"][0]]
        es = [n for n in ents if n["level"] == lv["name"] and (n["has_meta_iid"] or n["placeholder"]) and n["draw"][0]]
        if es:
            lo = min((n["draw"][0] for n in es), key=lambda r: tuple(r))
            hi = max((n["draw"][1] for n in es), key=lambda r: tuple(r))
            items.append((lo, hi, f"entities({len(es)})"))
        items.sort(key=lambda t: tuple(t[0]))
        txt = " < ".join(f"{n}" + (f"[z{a[1]}]" if a[1] else "") for a, _, n in items)
        clash = [f"{a[2]}/{b[2]}" for a, b in zip(items, items[1:]) if tuple(a[1]) > tuple(b[0])]
        L.append(f"{lv['name']}: {txt}" + (f" (interleaved: {clash})" if clash else ""))
    return ["draw order bottom->top [canvas layer, z, tree order]: " + "; ".join(L)] if L else []


def body_lines(P):
    out = []
    for b in (P.get("bodies") or [])[:2]:
        s = f"body {b['path']}: start {_f(b['start'])} -> after settling {_f(b['end'])} velocity {_f(b['velocity'])}; " + \
            ("supported" if b["supported_2px"] else "NOT supported (falls)")
        s += f"; solid below at y={b['below']['y']:g} ({b['below']['collider'] or '?'})" if b.get("below") else "; nothing solid below"
        out.append(s)
    return out


def _overlay(img, M, P, k=2):
    """render x k with .ldtk entity rectangles (cyan) and game node positions (red +)"""
    from PIL import Image, ImageDraw
    im = Image.open(img).convert("RGB")
    im = im.resize((im.width * k, im.height * k), Image.NEAREST)
    d = ImageDraw.Draw(im)
    for e in M["entities"] if M else []:
        x0, y0, x1, y1 = e["rect"]
        d.rectangle((k * x0, k * y0, k * x1 - 1, k * y1 - 1), outline=(0, 255, 255), width=1)
    for n in P.get("entities") or []:
        if (n["has_meta_iid"] or n["placeholder"]) and "pos" in n:
            x, y = k * n["pos"][0], k * n["pos"][1]
            d.line((x - 4, y, x + 4, y), fill=(255, 0, 0), width=2)
            d.line((x, y - 4, x, y + 4), fill=(255, 0, 0), width=2)
    return im


def look(ws, png, view="all"):
    ws = Path(ws).resolve()
    work = _work(ws)
    M = model(ws)
    game, note = prepare(ws, work)
    if game is None:
        parts = [("ldtkkit", GK._note(note))]
        if M and view in ("all", "ldtk"):
            parts.append(("the world drawn from the .ldtk (x2)", _x2(draw_ldtk(M, ws))))
        GK._stack(parts, png)
        return str(png), [note] + ([ldtk_line(M)] if M else [])
    P = probe(game, work)
    F = [f"project {GK.find_project(ws).relative_to(ws)}: main scene {P.get('main_scene')!r}, viewport {P.get('viewport')}; "
         f"Godot {P.get('godot', '?')}"]
    if note:
        F.append(note)
    F += [f"probe error: {e}" for e in (P.get("errors") or [])[:2]]
    if M:
        F += [ldtk_line(M), level_line(M, P)]
        el = entity_line(M, P)
        if el:
            F.append(el)
    else:
        F.append("no inputs/*.ldtk")
    F.append(solid_line(P))
    if M:
        F += draw_lines(M, P)
    F += body_lines(P)[:1]
    parts = []
    render = None
    if view in ("all", "game"):
        img, meta = GK.shot(game, work)
        if img:
            render = (f"render: Godot {meta['godot']} {meta['display']} gl_compatibility on {meta['adapter']}; "
                      f"{meta['size'][0]}x{meta['size'][1]}")
            parts.append(("main scene rendered by Godot (x2); cyan = .ldtk entity rectangles, red + = game node positions",
                          _overlay(img, M, P)))
        else:
            render = f"render: Godot window unavailable ({meta}); sheet shows the .ldtk drawing only"
            parts.append(("render unavailable", GK._note(render[:110])))
    if view in ("all", "ldtk") and M:
        parts.append(("the same world drawn straight from the .ldtk (x2): tiles, IntGrid colours, entity rectangles, "
                      "white dot = px (pivot)", _x2(draw_ldtk(M, ws))))
    fr = GK.freshness(ws, GK.find_project(ws))
    tail = [x for x in (render, fr) if x]
    if len(F) + len(tail) > 10:
        F = F[:10 - len(tail)]
    F += tail
    GK._stack(parts or [("ldtkkit", GK._note("nothing to show"))], png)
    return str(png), F


def _x2(im, k=2):
    from PIL import Image
    return im.resize((im.width * k, im.height * k), Image.NEAREST)


def entity(ws, key, png):
    ws = Path(ws).resolve()
    work = _work(ws)
    M = model(ws)
    if M is None:
        return None, ["no inputs/*.ldtk"]
    hits = [e for e in M["entities"] if e["name"] == key or e["iid"].startswith(key) or f"{e['level']}/{e['name']}" == key]
    if not hits:
        return None, [f"no entity {key!r}; names: " + ", ".join(f"{e['level']}/{e['name']}" for e in M["entities"])]
    game, note = prepare(ws, work)
    P = probe(game, work) if game is not None else {}
    L = [note] if note else []
    from PIL import Image, ImageDraw
    crops = []
    img, meta = GK.shot(game, work) if game is not None else (None, note)
    base = Image.open(img).convert("RGB") if img else draw_ldtk(M, ws)
    for e in hits[:4]:
        L.append(f"{e['level']}/{e['name']} iid {e['iid']}: .ldtk px {e['px']} (pivot {e['pivot']}), {e['size'][0]}x{e['size'][1]}, "
                 f"world rectangle {e['rect']}, centre {_f(e['c'])}")
        cand = [n for n in P.get("entities") or [] if n["iid"] == e["iid"]]
        if not cand:
            L.append("  no game node carries this iid (meta ldtk_iid or importer placeholder)")
        for n in cand[:3]:
            L.append(f"  node {n['path']} {n['class']}{' (importer placeholder)' if n['placeholder'] else ''} "
                     f"groups {n['groups']} at {_f(n.get('pos'))}; shapes "
                     + (", ".join(f"{s['class']} {s['size'][0]:g}x{s['size'][1]:g} offset {_f(s['offset'])}"
                                  + (" disabled" if s["disabled"] else "") for s in n["shapes"]) or "none")
                     + f"; draw rank {n['draw'][0]}..{n['draw'][1]} [canvas layer, z, tree order]")
        x0, y0, x1, y1 = e["rect"]
        pad = 24
        c = base.crop((int(x0 - pad), int(y0 - pad), int(x1 + pad), int(y1 + pad))).resize(
            (int(x1 - x0 + 2 * pad) * 6, int(y1 - y0 + 2 * pad) * 6), Image.NEAREST)
        d = ImageDraw.Draw(c)
        d.rectangle((6 * pad, 6 * pad, 6 * (pad + x1 - x0) - 1, 6 * (pad + y1 - y0) - 1), outline=(0, 255, 255), width=2)
        for n in cand[:3]:
            if "pos" in n:
                x, y = 6 * (n["pos"][0] - x0 + pad), 6 * (n["pos"][1] - y0 + pad)
                d.line((x - 8, y, x + 8, y), fill=(255, 0, 0), width=3)
                d.line((x, y - 8, x, y + 8), fill=(255, 0, 0), width=3)
        crops.append((f"{e['level']}/{e['name']} x6 ({'Godot render' if img else 'drawn from .ldtk; render unavailable'}): "
                      f"cyan = .ldtk rectangle, red + = game node", c))
    if not img:
        L.append(f"render: unavailable ({str(meta)[:100]})")
    GK._stack(crops, png)
    return str(png), L


def ray(ws, rays, png):
    ws = Path(ws).resolve()
    work = _work(ws)
    M = model(ws)
    game, note = prepare(ws, work)
    if game is None:
        return None, [note]
    P = probe(game, work, rays=rays)
    L = [f"probe error: {e}" for e in (P.get("errors") or [])[:2]]
    for r in P.get("rays") or []:
        L.append(f"ray {r['from']} -> {r['to']}: " + (f"hit at {_f(r['point'])} normal {_f(r['normal'])} collider "
                                                     f"{r['collider'] or '?'}" if r["hit"] else "no hit"))
    from PIL import Image, ImageDraw
    img, meta = GK.shot(game, work)
    if img:
        im = Image.open(img).convert("RGB")
        title = "rays on the scene rendered by Godot (x2); yellow outline = IntGrid Wall cells in the .ldtk"
    else:
        im = draw_ldtk(M, ws) if M else Image.new("RGB", tuple(int(v) for v in (P.get("viewport") or [320, 180])), "white")
        title = f"render unavailable ({str(meta)[:80]}); rays on the .ldtk drawing"
        L.append(f"render: unavailable ({str(meta)[:100]})")
    k = 2
    im = im.resize((im.width * k, im.height * k), Image.NEAREST)
    d = ImageDraw.Draw(im)
    for lv in M["levels"] if M else []:
        for ly in lv["layers"]:
            for r_, row in enumerate(ly.get("grid") or []):
                for c, v in enumerate(row):
                    if ly["values"].get(v, ("",))[0] == "Wall":
                        x, y = lv["x"] + ly["ox"] + c * ly["g"], lv["y"] + ly["oy"] + r_ * ly["g"]
                        d.rectangle((k * x, k * y, k * (x + ly["g"]) - 1, k * (y + ly["g"]) - 1), outline=(255, 220, 0))
    for r in P.get("rays") or []:
        d.line([(k * r["from"][0], k * r["from"][1]), (k * r["to"][0], k * r["to"][1])], fill=(255, 0, 255), width=2)
        if r["hit"]:
            x, y = k * r["point"][0], k * r["point"][1]
            d.ellipse((x - 5, y - 5, x + 5, y + 5), outline=(255, 0, 0), width=2)
    GK._stack([(title, im)], png)
    return str(png), L


TEMPLATE = """#!/bin/bash
# starter build (written by Studio chain_start because none existed). Edit freely: it only installs the LDtk import
# plugin and the inputs into outputs/game and re-imports; import options, post-import scripts and scenes are up to you.
set -euo pipefail
cd "$(dirname "$0")/.."
G=outputs/game
mkdir -p "$G/addons" "$G/world"
[ -d vendor/ldtk-importer ] && rm -rf "$G/addons/ldtk-importer" && cp -r vendor/ldtk-importer "$G/addons/ldtk-importer"
cp inputs/*.ldtk inputs/*.png "$G/world/" 2>/dev/null || true
if [ -f "$G/project.godot" ]; then
  godot --headless --path "$G" --import
fi
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("look"); a.add_argument("--ws", default="."); a.add_argument("-o"); a.add_argument("--view", default="all")  # noqa: E702
    a = sp.add_parser("entity"); a.add_argument("key"); a.add_argument("--ws", default="."); a.add_argument("-o")  # noqa: E702
    a = sp.add_parser("ray"); a.add_argument("coords", nargs="+", type=float); a.add_argument("--ws", default="."); a.add_argument("-o")  # noqa: E702,E501
    a = ap.parse_args()
    t0 = time.time()
    o = Path(a.o or Path(a.ws) / f"outputs/.ldtkkit/{a.cmd}.png")
    o.parent.mkdir(parents=True, exist_ok=True)
    if a.cmd == "look":
        png, F = look(a.ws, o, a.view)
        print(f"sheet: {png}")
    elif a.cmd == "entity":
        png, F = entity(a.ws, a.key, o)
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
