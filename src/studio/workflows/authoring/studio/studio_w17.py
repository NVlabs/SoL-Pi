# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""w17 Studio: inputs -> Inkscape export -> generator -> Typst -> PDF as one fused, self-syncing chain.
usage: python3 studio_w17.py <workspace> <log.jsonl>
Tools: chain_start(build), look(view), page(n, pdf), svg(file). Sheets and facts come from the native pagekit
functions (kits/pagekit.py), the same as `pagekit look|page|svg`."""
import base64
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "kits"))
sys.dont_write_bytecode = True
import pagekit as K  # noqa: E402
import studio_core as C  # noqa: E402

ws, log = C.main_args()
S = C.Studio("studio", ws, log,
             chain_globs=["inputs/**/*"] + [f"outputs/**/*.{x}" for x in ("sh", "py", "typ", "json", "csv", "yml", "yaml", "toml")],
             derived_globs=["outputs/.pagekit/*"],
             template=K.TEMPLATE,
             look_fn=lambda w, png, view: K.look(w, png, view or "all"))

S.register_standard(
    start_doc="""Link the chain and build it once. `build` is your rebuild script (default outputs/make.sh); a starter
    (every inputs/*.svg exported by Inkscape as a plain SVG into outputs/, every outputs/*.typ compiled by Typst) is
    written only if it does not exist. Returns ONE sheet: up to 12 PDF pages and SVGs in outputs/ (use look for more)
    as Inkscape renders them, plus <= 10 facts (pages/size, fonts and whether embedded, raster images, vector figure
    regions and the fonts of the text inside them, text off the page or overlapping, header/footer per page, SVG font
    families Typst cannot resolve, freshness). Afterwards any change to inputs/, the build script or outputs/ sources
    (*.py *.sh *.typ *.json *.csv *.yml *.toml), by any tool, re-runs the build at the next Studio call.""",
    look_doc="""Re-sync (re-run the build if any chain file changed) and return the sheet. view: all | pdf | svg. Sheets show 12 items at a time. Use all:2, pdf:2 or svg:2 for the second sheet.""")


def _img_reply(rec, t0, png, lines):
    data = Path(png).read_bytes()
    w, h = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    blocks = [C.ImageContent(type="image", mimeType="image/png", data=base64.b64encode(data).decode())] + \
        C.text("\n".join([f"image: {w}x{h} px PNG"] + lines)[:6000])
    rec.update(png_bytes=len(data), image_wh=[w, h], ok=True)
    return S.finish(rec, t0, blocks)


@S.mcp.tool()
def page(n: int, pdf: str = ""):
    """One PDF page (after syncing the chain) at 2x: vector figure regions outlined in blue, text leaving the page or
    overlapping other text outlined in red; plus every text line with its font, size and position. n starts at 1;
    pdf: path relative to the workspace (default: the first PDF in outputs/)."""
    t0 = time.time()
    rec = {"tool": "page", "args": {"n": n, "pdf": pdf}, "t": t0}
    head = S.sync_head(rec, t0)
    p = (S.ws / pdf).resolve() if pdf else (K.find(S.ws)[0] or [None])[0]
    if p is None or not Path(p).is_file() or (pdf and S.ws not in Path(p).parents):
        rec.update(ok=False)
        return S.finish(rec, t0, C.text("\n".join(head + [f"no such PDF in the workspace: {pdf or 'outputs/*.pdf'}"])))
    png = S.tmp / f"page_{n}_{int(t0 * 1000)}.png"
    try:
        _, lines = K.page_view(p, int(n), png)
    except Exception as e:  # noqa
        rec.update(ok=False, error=str(e)[:200])
        return S.finish(rec, t0, C.text("\n".join(head + [f"page failed: {type(e).__name__}: {e}"[:600]])))
    return _img_reply(rec, t0, png, head + lines)


@S.mcp.tool()
def svg(file: str):
    """Inkscape document report of one SVG in the workspace (e.g. inputs/assembly.svg or outputs/figure.svg; after
    syncing the chain): page size and viewBox, layers (label, id, visible), objects extending beyond the page, the
    drawing's bounding box, every font-family and how Inkscape (fontconfig) and Typst resolve it; plus its Inkscape
    rendering."""
    t0 = time.time()
    rec = {"tool": "svg", "args": {"file": file}, "t": t0}
    head = S.sync_head(rec, t0)
    p = (S.ws / file).resolve()
    if S.ws not in p.parents or not p.is_file():
        rec.update(ok=False)
        return S.finish(rec, t0, C.text("\n".join(head + [f"no such file in the workspace: {file}"])))
    png = S.tmp / f"svg_{int(t0 * 1000)}.png"
    try:
        lines = K.svg_table(p, png)
    except Exception as e:  # noqa
        rec.update(ok=False, error=str(e)[:200])
        return S.finish(rec, t0, C.text("\n".join(head + [f"svg failed: {type(e).__name__}: {e}"[:600]])))
    if not png.exists():
        rec.update(ok=False, png_bytes=0)
        return S.finish(rec, t0, C.text("\n".join(head + lines)))
    return _img_reply(rec, t0, png, head + lines)


if __name__ == "__main__":
    S.run()
