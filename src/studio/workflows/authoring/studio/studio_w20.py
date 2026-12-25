# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""w20 Studio: MuseScore 4 source -> MusicXML -> musicxml2ly -> LilyPond (PDF + MIDI) as one fused,
self-syncing chain.
usage: python3 studio_w20.py <workspace> <log.jsonl>
Tools: chain_start(build), look(view), page(file, page), notes(file, measures, part). Sheets and facts come from the
native scorekit functions (kits/scorekit.py), the same as `scorekit look|page|notes`."""
import base64
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "kits"))
sys.dont_write_bytecode = True
import scorekit as K  # noqa: E402
import studio_core as C  # noqa: E402

ws, log = C.main_args()
S = C.Studio("studio", ws, log,
             chain_globs=["inputs/**/*", "outputs/*.sh", "outputs/**/*.ly", "outputs/**/*.ily", "outputs/**/*.py",
                          "outputs/**/*.xsl", "outputs/**/*.json"],
             derived_globs=["outputs/.scorekit/*", "outputs/build/*", "outputs/build/**/*"],
             template=K.TEMPLATE,
             look_fn=lambda w, png, view: K.look(w, png, view or "all"))

S.register_standard(
    start_doc="""Link the chain and build it once. `build` is your rebuild script (default outputs/make.sh); a starter
    (for every inputs/*.mscz: MuseScore -> MusicXML -> raw musicxml2ly -> LilyPond PDF + MIDI) is written only if it
    does not exist. Returns ONE sheet: the pages of every PDF under outputs/ as PDFium draws them, plus <= 10 facts
    (per PDF pages, paper size and ink within 2 mm of a page edge; per MIDI file tracks, notes, length, bars in
    playback order, time signatures; the .ly files' layout/midi blocks and includes; freshness against inputs/ and the
    .ly/.ily sources). Afterwards any change to inputs/, the build script or outputs/ sources (*.ly *.ily *.py *.sh
    *.xsl *.json), by any tool, re-runs the build at the next Studio call.""",
    look_doc="""Re-sync (re-run the build if any chain file changed) and return the sheet. view: all (small pages of
    every PDF) | the stem of one PDF, e.g. score or clarinet (that PDF's pages larger).""")


def _image_reply(rec, t0, head, png, lines):
    data = Path(png).read_bytes()
    w, h = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    blocks = [C.ImageContent(type="image", mimeType="image/png", data=base64.b64encode(data).decode())] + \
        C.text("\n".join([f"image: {w}x{h} px PNG"] + head + lines)[:6000])
    rec.update(png_bytes=len(data), image_wh=[w, h], ok=True)
    return S.finish(rec, t0, blocks)


@S.mcp.tool()
def page(file: str, page: int = 1):
    """Re-sync the chain, then return ONE PDF page (1-based) at reading resolution (110 dpi), e.g.
    file='outputs/pdf/score.pdf', page=2, plus whether ink lies within 2 mm of that page's edge."""
    t0 = time.time()
    rec = {"tool": "page", "args": {"file": file, "page": page}, "t": t0}
    head = S.sync_head(rec, t0)
    png = S.tmp / f"page_{int(t0 * 1000)}.png"
    try:
        p, lines = K.page(S.ws, file, int(page), png)
    except Exception as e:  # noqa
        rec.update(ok=False, error=str(e)[:300])
        return S.finish(rec, t0, C.text("\n".join(head + [f"page failed: {type(e).__name__}: {e}"[:900]])))
    return _image_reply(rec, t0, head, p, lines)


@S.mcp.tool()
def notes(file: str, measures: str = "", part: str = ""):
    """Re-sync the chain, then list the notes measure by measure of one file: .mscz (exported by MuseScore to a
    private MusicXML), .musicxml/.xml/.mxl (music21: written pitch per part/staff/voice, time signatures, repeat
    barlines, voltas) or .mid/.midi (mido: sounding pitch, bars counted in playback order). measures: '' (all), '13'
    or '46-49'; part: '' (all), a 1-based number, or part/track name text. Token = onset-in-bar length pitch in
    quarter notes (B-4 = B flat 4), marks ~ tie, ( slur start, ) slur end, g grace, r rest."""
    t0 = time.time()
    rec = {"tool": "notes", "args": {"file": file, "measures": measures, "part": part}, "t": t0}
    head = S.sync_head(rec, t0)
    try:
        lines = K.notes(S.ws, file, measures or None, part or None)
    except Exception as e:  # noqa
        rec.update(ok=False, error=str(e)[:300])
        return S.finish(rec, t0, C.text("\n".join(head + [f"notes failed: {type(e).__name__}: {e}"[:900]])))
    rec.update(ok=True, n_lines=len(lines))
    return S.finish(rec, t0, C.text("\n".join(head + lines)[:12000]))


if __name__ == "__main__":
    S.run()
