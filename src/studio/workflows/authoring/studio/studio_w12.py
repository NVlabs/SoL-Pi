# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""w12 Studio: LibreSprite sprites / LDtk levels -> Godot 4.7 2D game as one fused, self-syncing chain.
usage: python3 studio_w12.py <workspace> <log.jsonl>
Tools: chain_start(build), look(view), frames(anim), ray(coords). Sheets and facts come from the native gamekit
functions (kits/gamekit.py), the same as `gamekit look|frames|ray`."""
import base64
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "kits"))
sys.dont_write_bytecode = True
import gamekit as K  # noqa: E402
import studio_core as C  # noqa: E402

ws, log = C.main_args()
S = C.Studio("studio", ws, log,
             chain_globs=["inputs/**/*", "outputs/*", "outputs/tools/**/*", "outputs/game/**/*"],
             derived_globs=["outputs/.gamekit/*", "outputs/game/.godot/*", "outputs/*/.godot/*"],
             template=K.TEMPLATE,
             look_fn=lambda w, png, view: K.look(w, png, view or "all"))

S.register_standard(
    start_doc="""Link the chain and build it once. `build` is your rebuild script (default outputs/make.sh); a starter
    (exports every inputs/*.ase with LibreSprite into outputs/game/art and re-imports outputs/game with Godot) is
    written only if it does not exist. Returns ONE sheet: the Godot project's main scene rendered by Godot itself
    (X11, gl_compatibility), and every SpriteFrames animation as Godot draws its frames next to the same tag's frames
    exported by LibreSprite from the .ase, ms under each frame; plus <= 10 facts (main scene, per animation frame
    count / ms / loop / pixels identical to the .ase, bodies after settling: support, floor below, where sprite feet
    are drawn; TileMapLayers z order / cells / collision; render status; freshness against inputs/). Afterwards any
    change to inputs/, outputs/ files, outputs/tools/ or outputs/game/ (not .godot/), by any tool, re-runs the build
    at the next Studio call.""",
    look_doc="""Re-sync (re-run the build if any chain file changed) and return the sheet. view: all | game | frames
    (game = rendered scene only, frames = animation strips only).""")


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
def frames(anim: str):
    """After syncing the chain: one SpriteFrames animation enlarged - each frame as Godot draws it next to the .ase
    frame LibreSprite exports for the same tag, with ms, AtlasTexture region/margin and whether the pixels are
    identical (how many differ)."""
    t0 = time.time()
    rec = {"tool": "frames", "args": {"anim": anim[:200]}, "t": t0}
    head = S.sync_head(rec, t0)
    try:
        p, lines = K.frames(S.ws, anim, S.tmp / f"frames_{int(t0 * 1000)}.png")
    except Exception as e:  # noqa
        rec.update(ok=False, error=str(e)[:300])
        return S.finish(rec, t0, C.text("\n".join(head + [f"frames failed: {type(e).__name__}: {e}"[:900]])))
    return _image_reply(rec, t0, head, p, lines)


@S.mcp.tool()
def ray(coords: list[float]):
    """After syncing the chain: cast physics rays in the settled main scene. coords = [x0, y0, x1, y1, ...] in world
    pixels (groups of 4). Returns hit point, normal and collider of each ray, drawn on the scene rendered by Godot."""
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
