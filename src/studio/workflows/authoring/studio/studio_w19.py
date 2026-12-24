# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""w19 Studio: inputs -> generator -> Graphviz dot -> SVG -> Quarto revealjs as one fused, self-syncing
chain. usage: python3 studio_w19.py <workspace> <log.jsonl>
Tools: chain_start(build), look(view), slide(n, deck), graph(file). Sheets and facts come from the native deckkit
functions (kits/deckkit.py), the same as `deckkit look|slide|svg`."""
import base64
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "kits"))
sys.dont_write_bytecode = True
import deckkit as K  # noqa: E402
import studio_core as C  # noqa: E402

import concurrent.futures as _cf  # noqa: E402

# Playwright's sync API refuses to run on a thread with a running asyncio loop, and MCP tool functions run on the
# server's loop thread (every browser call failed with "using Playwright Sync API inside the asyncio
# loop"). Every deckkit call therefore runs on one worker thread; the tool still blocks until it is done.
_POOL = _cf.ThreadPoolExecutor(max_workers=1, thread_name_prefix="deckkit")


def _off(fn, *a):
    return _POOL.submit(fn, *a).result()


ws, log = C.main_args()
S = C.Studio("studio", ws, log,
             chain_globs=["inputs/**/*"] + [f"outputs/*.{x}" for x in ("sh", "py", "dot", "gv", "qmd", "json", "csv",
                                                                         "css", "scss", "yml", "yaml", "lua")],
             derived_globs=["outputs/.deckkit/*", "outputs/*_files/*"],
             template=K.TEMPLATE,
             look_fn=lambda w, png, view: _off(K.look, w, png, view or "all"))

S.register_standard(
    start_doc="""Link the chain and build it once. `build` is your rebuild script (default outputs/make.sh); a starter
    (every outputs/*.dot -> dot -Tsvg, every outputs/*.qmd -> quarto render --to revealjs) is written only if it does
    not exist. Returns ONE sheet: every slide of the revealjs deck in outputs/ as Chromium draws it at 1050x700
    (offline) + the Graphviz SVGs, plus <= 10 facts (graph sizes, labels outside their node, fonts used, slides,
    figure captions, cross-reference texts, slide overflow, smallest graph label on a slide, blocked requests,
    freshness). Afterwards any change to inputs/, the build script or outputs/ sources (*.py *.sh *.dot *.qmd *.json
    *.csv *.css *.scss *.yml), by any tool, re-runs the build at the next Studio call.""",
    look_doc="""Re-sync (re-run the build if any chain file changed) and return the sheet. view: all | deck | graphs.""")


def _img_reply(rec, t0, png, lines):
    data = Path(png).read_bytes()
    w, h = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    blocks = [C.ImageContent(type="image", mimeType="image/png", data=base64.b64encode(data).decode())] + \
        C.text("\n".join([f"image: {w}x{h} px PNG"] + lines)[:4000])
    rec.update(png_bytes=len(data), image_wh=[w, h], ok=True)
    return S.finish(rec, t0, blocks)


@S.mcp.tool()
def slide(n: int, deck: str = ""):
    """One slide of the revealjs deck (after syncing the chain) at its full 1050x700 size, every element that extends
    beyond the slide outlined in red, plus its measurements: overflowing elements (by how many px), images (size,
    loaded), figure captions, cross-reference links and the slide text. n starts at 1 (the title slide); deck: path
    of the HTML relative to the workspace (default: the revealjs deck in outputs/)."""
    t0 = time.time()
    rec = {"tool": "slide", "args": {"n": n, "deck": deck}, "t": t0}
    head = S.sync_head(rec, t0)
    png = S.tmp / f"slide_{n}_{int(t0 * 1000)}.png"
    try:
        _, lines = _off(K.slide, S.ws, int(n), (S.ws / deck) if deck else None, png)
    except Exception as e:  # noqa
        rec.update(ok=False, error=str(e)[:200])
        return S.finish(rec, t0, C.text("\n".join(head + [f"slide failed: {type(e).__name__}: {e}"[:600]])))
    return _img_reply(rec, t0, png, head + lines)


@S.mcp.tool()
def graph(file: str):
    """One Graphviz SVG (path relative to the workspace, e.g. outputs/arch.svg; after syncing the chain) as Chromium
    draws it, with its table: every node (shape, box, label width, font family/size, platform fonts used), edge
    (from -> to, label, stroke colour, width), cluster, and the node labels that are not inside their shape."""
    t0 = time.time()
    rec = {"tool": "graph", "args": {"file": file}, "t": t0}
    head = S.sync_head(rec, t0)
    p = (S.ws / file).resolve()
    if S.ws not in p.parents or not p.is_file():
        rec.update(ok=False)
        return S.finish(rec, t0, C.text("\n".join(head + [f"no such file in the workspace: {file}"])))
    png = S.tmp / f"graph_{int(t0 * 1000)}.png"
    try:
        _, lines = _off(K.svg_table, p, True, png)
    except Exception as e:  # noqa
        rec.update(ok=False, error=str(e)[:200])
        return S.finish(rec, t0, C.text("\n".join(head + [f"graph failed: {type(e).__name__}: {e}"[:600]])))
    return _img_reply(rec, t0, png, head + lines)


if __name__ == "__main__":
    S.run()
