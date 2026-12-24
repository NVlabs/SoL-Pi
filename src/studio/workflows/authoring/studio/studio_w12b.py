# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""w12b Studio: LDtk world -> godot-ldtk-importer -> Godot 4.7 scene as one fused, self-syncing chain.
usage: python3 studio_w12b.py <workspace> <log.jsonl>
Tools: chain_start(build), look(view), entity(key), ray(coords). Sheets and facts come from the native ldtkkit
functions (kits/ldtkkit.py), the same as `ldtkkit look|entity|ray`."""
import base64
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "kits"))
sys.dont_write_bytecode = True
import ldtkkit as K  # noqa: E402
import studio_core as C  # noqa: E402

ws, log = C.main_args()
S = C.Studio("studio", ws, log,
             chain_globs=["inputs/**/*", "outputs/*", "outputs/tools/**/*", "outputs/game/**/*"],
             derived_globs=["outputs/.ldtkkit/*", "outputs/.gamekit/*", "outputs/game/.godot/*", "outputs/*/.godot/*",
                            "outputs/game/world/levels/*", "outputs/game/world/tilesets/*"],
             template=K.TEMPLATE,
             look_fn=lambda w, png, view: K.look(w, png, view or "all"))

S.register_standard(
    start_doc="""Link the chain and build it once. `build` is your rebuild script (default outputs/make.sh); a starter
    (installs vendor/ldtk-importer into outputs/game/addons, copies the .ldtk + tileset image into outputs/game/world
    and re-imports with Godot) is written only if it does not exist. Returns ONE sheet: the Godot project's main scene
    rendered by Godot itself (X11, gl_compatibility) with the .ldtk entity rectangles (cyan) and the game nodes'
    positions (red +) on top, and the same world drawn straight from the .ldtk (tiles, IntGrid colours, entity
    rectangles, pivot dots); plus <= 10 facts (the .ldtk content, level node positions, entity nodes vs .ldtk
    rectangle centres, solid tiles / IntGrid cells, draw order per level, bodies after settling, render status,
    freshness against inputs/). Afterwards any change to inputs/, outputs/ files, outputs/tools/ or outputs/game/
    (not .godot/ or the importer's generated levels/tilesets), by any tool, re-runs the build at the next Studio
    call.""",
    look_doc="""Re-sync (re-run the build if any chain file changed) and return the sheet. view: all | game | ldtk
    (game = rendered scene with overlays only, ldtk = the .ldtk drawing only).""")


def _image_reply(rec, t0, head, p, lines):
    if not p:
        rec.update(ok=True, png_bytes=0)
        return S.finish(rec, t0, C.text("\n".join(head + lines)))
    data = Path(p).read_bytes()
    w, h = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    blocks = [C.ImageContent(type="image", mimeType="image/png", data=base64.b64encode(data).decode())] + \
        C.text("\n".join([f"image: {w}x{h} px PNG"] + head + lines)[:6000])
    rec.update(png_bytes=len(data), image_wh=[w, h], ok=True)
    return S.finish(rec, t0, blocks)


@S.mcp.tool()
def entity(key: str):
    """After syncing the chain: one LDtk entity (key = importer-style name such as Door or Coin2, Level_1/Coin2, or
    an iid prefix): its .ldtk data (px, pivot, size, world rectangle and centre) next to the game node that carries
    its iid (class, groups, global position, collision shapes, draw rank), with an enlarged crop of the render."""
    t0 = time.time()
    rec = {"tool": "entity", "args": {"key": key[:200]}, "t": t0}
    head = S.sync_head(rec, t0)
    try:
        p, lines = K.entity(S.ws, key, S.tmp / f"entity_{int(t0 * 1000)}.png")
    except Exception as e:  # noqa
        rec.update(ok=False, error=str(e)[:300])
        return S.finish(rec, t0, C.text("\n".join(head + [f"entity failed: {type(e).__name__}: {e}"[:900]])))
    return _image_reply(rec, t0, head, p, lines)


@S.mcp.tool()
def ray(coords: list[float]):
    """After syncing the chain: cast physics rays in the settled main scene (characters excluded). coords = [x0, y0,
    x1, y1, ...] in world pixels (groups of 4). Returns hit point, normal and collider of each ray, drawn on the scene
    rendered by Godot with the .ldtk Wall cells outlined."""
    t0 = time.time()
    rec = {"tool": "ray", "args": {"coords": list(coords)[:64]}, "t": t0}
    head = S.sync_head(rec, t0)
    if not coords or len(coords) % 4:
        rec.update(ok=False, error="coords must be groups of 4")
        return S.finish(rec, t0, C.text("\n".join(head + ["ray needs groups of 4 numbers: x0, y0, x1, y1"])))
    rays = [[float(v) for v in coords[i:i + 4]] for i in range(0, min(len(coords), 64), 4)]
    try:
        p, lines = K.ray(S.ws, rays, S.tmp / f"ray_{int(t0 * 1000)}.png")
    except Exception as e:  # noqa
        rec.update(ok=False, error=str(e)[:300])
        return S.finish(rec, t0, C.text("\n".join(head + [f"ray failed: {type(e).__name__}: {e}"[:900]])))
    return _image_reply(rec, t0, head, p, lines)


if __name__ == "__main__":
    S.run()
