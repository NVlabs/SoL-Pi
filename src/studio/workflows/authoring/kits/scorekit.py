#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""scorekit - native kit for MuseScore 4 -> MusicXML -> LilyPond engraving (real MuseScore Studio 4.7.8 CLI, LilyPond
2.24.4, music21, mido, PDFium).

  scorekit look [--ws .] [-o sheet.png] [--view all|STEM]
                                   ONE sheet: the pages of every PDF under outputs/ (view all: small pages of every
                                   PDF; view STEM, e.g. score: that PDF's pages larger), plus <= 10 fact lines: per PDF
                                   pages, paper size and ink within 2 mm of a page edge; per MIDI file tracks, notes,
                                   length, time signatures; the .ly files (layout / midi blocks, includes); freshness of
                                   the PDFs and MIDI against inputs/ and the .ly/.ily sources
  scorekit page FILE.pdf [PAGE] [-o page.png] [--dpi 110]
                                   one PDF page (1-based) at reading resolution + its edge-ink line
  scorekit notes FILE [--measures A-B] [--part N|NAME]
                                   the notes, measure by measure, of
                                     .mscz            exported by MuseScore (mscore -o x.musicxml) to a private folder
                                     .musicxml .xml .mxl   read with music21 (written pitch, per part / staff / voice)
                                     .mid .midi       read with mido (sounding pitch, bars counted in playback order)
                                   token = onset-in-bar length pitch (quarter notes; B-4 = B flat 4, F#5 = F sharp 5)
                                   + marks: ~ tie to the next note, ( slur starts, ) slur ends, g grace note; r = rest

Images are written where -o says (default outputs/.scorekit/); open them with your image viewer / Read tool.
Everything runs the real engines and file readers; nothing is estimated."""
import argparse
import re
import shutil
import subprocess
import sys
import tempfile
import time
from fractions import Fraction
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pdfkit  # noqa: E402
HERE = Path(__file__).resolve().parent
FONTS = HERE.parent / "env/fonts"
EDGE_MM, EDGE_DPI, INK = 2.0, 100, 160
SKIP_DIRS = {".scorekit", "build"}
STEP_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def _font(size=14):
    from PIL import ImageFont
    try:
        return ImageFont.truetype(str(FONTS / "DejaVuSans.ttf"), size)
    except OSError:
        return ImageFont.load_default()


def _q(x):
    f = Fraction(x).limit_denominator(192)
    return str(f)


def outputs_files(ws, suffixes):
    out = Path(ws) / "outputs"
    if not out.is_dir():
        return []
    return sorted(p for p in out.rglob("*") if p.is_file() and p.suffix.lower() in suffixes
                  and not any(x in SKIP_DIRS or x.startswith(".") for x in p.relative_to(out).parts[:-1]))


# ------------------------------------------------------------------------------------------------ PDF
def edge_ink(pdf, band_mm=EDGE_MM, dpi=EDGE_DPI):
    """-> (pages, sizes_mm, [(page, {edge: inked pixels})]); ink = gray < 160 within band_mm of the paper edge."""
    import numpy as np
    band = max(1, int(round(band_mm / 25.4 * dpi)))
    hits, sizes = [], []
    with pdfkit.opened(pdf) as doc:
        n = len(doc)
        for i in range(n):
            pg = doc[i]
            w, h = pg.get_size()
            a = np.asarray(pdfkit.render(pg, dpi / 72, gray=True)) < INK
            sizes.append((round(w / 72 * 25.4), round(h / 72 * 25.4)))
            e = {"top": int(a[:band].sum()), "bottom": int(a[-band:].sum()), "left": int(a[band:-band, :band].sum()),
                 "right": int(a[band:-band, -band:].sum())}
            e = {k: v for k, v in e.items() if v}
            if e:
                hits.append((i + 1, e))
    return n, sizes, hits


def pdf_line(ws, pdf):
    rel = pdf.relative_to(Path(ws) / "outputs").as_posix()
    try:
        n, sizes, hits = edge_ink(pdf)
    except Exception as e:  # noqa
        return f"{rel}: cannot be read as PDF ({type(e).__name__}: {str(e)[:80]})"
    size = sorted(set(sizes))
    paper = " / ".join(f"{w}x{h} mm" + (" (A4)" if (w, h) == (210, 297) else "") for w, h in size)
    edge = (f"no ink within {EDGE_MM:g} mm of a page edge" if not hits else
            f"INK within {EDGE_MM:g} mm of the page edge (page: edge pixels) " +
            "; ".join(f"p{p}: {e}" for p, e in hits[:4]))
    return f"{rel}: {n} page(s), {paper}; {edge}"


def render_pages(pdf, dpi, first=1, last=None):
    with pdfkit.opened(pdf) as doc:
        n = len(doc)
        return [(i, pdfkit.render(doc[i - 1], dpi / 72)) for i in range(max(1, first), min(n, last or n) + 1)], n


def grid(tiles, out, cols, title=None):
    """tiles: [(label, PIL image)] -> one PNG, pages framed on a grey background."""
    from PIL import Image, ImageDraw
    f = _font(14)
    if not tiles:
        im = Image.new("RGB", (640, 120), "white")
        ImageDraw.Draw(im).text((10, 50), title or "no PDF under outputs/ yet", fill="black", font=f)
        im.save(out)
        return out
    cols = max(1, min(cols, len(tiles)))
    tw = max(t.width for _, t in tiles)
    th = max(t.height for _, t in tiles)
    rows = (len(tiles) + cols - 1) // cols
    W, H = 12 + cols * (tw + 12), 12 + rows * (th + 30)
    S = Image.new("RGB", (W, H), (200, 200, 200))
    d = ImageDraw.Draw(S)
    for k, (label, t) in enumerate(tiles):
        x, y = 12 + (k % cols) * (tw + 12), 12 + (k // cols) * (th + 30)
        d.text((x, y), label, fill=(0, 0, 0), font=f)
        S.paste(t, (x, y + 20))
        d.rectangle([x - 1, y + 19, x + t.width, y + 20 + t.height], outline=(60, 60, 60))
    S.save(out)
    return out


# ------------------------------------------------------------------------------------------------ MIDI
def midi_read(path):
    """-> dict(tpb, tracks=[(name, [(on_q, pitch, len_q, channel)])], timesigs=[(q, 'n/d')], tempos=[(q, bpm)], end_q)"""
    import mido
    mf = mido.MidiFile(str(path))
    tpb = mf.ticks_per_beat
    tracks, ts, tempos, end = [], [], [], 0
    for tr in mf.tracks:
        t, on, notes, name = 0, {}, [], ""
        for msg in tr:
            t += msg.time
            if msg.type == "track_name" and not name:
                name = msg.name
            elif msg.type == "time_signature":
                ts.append((Fraction(t, tpb), f"{msg.numerator}/{msg.denominator}"))
            elif msg.type == "set_tempo":
                tempos.append((Fraction(t, tpb), round(mido.tempo2bpm(msg.tempo), 2)))
            elif msg.type == "note_on" and msg.velocity > 0:
                on.setdefault((msg.channel, msg.note), []).append(t)
            elif msg.type in ("note_off", "note_on"):
                st = on.get((msg.channel, msg.note))
                if st:
                    t0 = st.pop(0)
                    notes.append((Fraction(t0, tpb), msg.note, Fraction(t - t0, tpb), msg.channel))
        end = max(end, t)
        tracks.append((name, sorted(notes)))
    ts = sorted(set(ts))
    return {"tpb": tpb, "tracks": tracks, "timesigs": ts, "tempos": sorted(set(tempos)), "end_q": Fraction(end, tpb),
            "seconds": round(mf.length, 1)}


def bar_lines(timesigs, end_q):
    """playback bar starts (quarters) from the time-signature events (4/4 before the first one)."""
    sig = {Fraction(0): (4, 4)}
    for q, s in timesigs:
        n, d = s.split("/")
        sig[q] = (int(n), int(d))
    starts, q = [], Fraction(0)
    keys = sorted(sig)
    while q < end_q or not starts:
        cur = sig[max(k for k in keys if k <= q)]
        starts.append(q)
        q += Fraction(4 * cur[0], cur[1])
        nxt = [k for k in keys if starts[-1] < k < q]
        if nxt:          # a meter change inside a bar: restart counting there
            q = nxt[0]
    return starts


def midi_line(ws, path):
    rel = path.relative_to(Path(ws) / "outputs").as_posix()
    try:
        m = midi_read(path)
    except Exception as e:  # noqa
        return f"{rel}: cannot be read as MIDI ({type(e).__name__}: {str(e)[:80]})"
    tr = [(n or "-", len(x)) for n, x in m["tracks"] if x]
    nn = sum(len(x) for _, x in m["tracks"])
    bars = bar_lines(m["timesigs"], max([o + ln for _, x in m["tracks"] for o, _, ln, _ in x] or [Fraction(0)]))
    sigs = []
    for q, s in m["timesigs"]:
        b = max(i for i, st in enumerate(bars) if st <= q) + 1
        if not sigs or sigs[-1][1] != s:
            sigs.append((b, s))
    return (f"{rel}: {nn} notes in {len(tr)} track(s) {tr[:4]}; {_q(m['end_q'])} quarters, {len(bars)} bars in playback "
            f"order, {m['seconds']} s; time signatures (playback bar, sig) {sigs[:6]}"
            + (f"; tempo {m['tempos'][0][1]} bpm" if m["tempos"] else ""))


# ------------------------------------------------------------------------------------------------ .ly sources
def ly_line(ws):
    out = Path(ws) / "outputs"
    lys = outputs_files(ws, {".ly"})
    ilys = outputs_files(ws, {".ily"})
    if not lys:
        return "ly: no .ly file under outputs/ yet"
    parts = []
    for p in lys[:6]:
        s = re.sub(r"%[^\n]*", "", p.read_text(errors="replace"))
        tags = [t for t, pat in (("layout", r"\\layout\s*\{"), ("midi", r"\\midi\s*\{")) if re.search(pat, s)]
        parts.append(f"{p.relative_to(out).as_posix()}[{'+'.join(tags) or 'no layout/midi block'}]")
    inc = sorted({x for p in lys for x in re.findall(r'\\include\s+"([^"]+)"', p.read_text(errors="replace"))})
    return "ly: " + " ".join(parts) + (f"; includes {inc[:6]}" if inc else "") + \
        (f"; .ily files {[p.relative_to(out).as_posix() for p in ilys[:4]]}" if ilys else "")


def fresh_line(ws, made):
    ws = Path(ws)
    ins = [p for p in (ws / "inputs").rglob("*") if p.is_file()] if (ws / "inputs").is_dir() else []
    srcs = outputs_files(ws, {".ly", ".ily"})
    if not made:
        return f"inputs: {len(ins)} files; no PDF/MIDI under outputs/ yet"
    newest_in = max((p.stat().st_mtime for p in ins), default=0)
    newest_src = max((p.stat().st_mtime for p in srcs), default=0)
    old_in = [p.name for p in made if p.stat().st_mtime < newest_in]
    old_src = [p.name for p in made if p.stat().st_mtime < newest_src]
    if not old_in and not old_src:
        return f"freshness: every PDF/MIDI is newer than inputs/ ({len(ins)} files) and every .ly/.ily"
    return "freshness: STALE " + "; ".join(x for x in (f"older than an input: {old_in[:4]}" if old_in else "",
                                                       f"older than a .ly/.ily: {old_src[:4]}" if old_src else "") if x)


# ------------------------------------------------------------------------------------------------ look / page
def look(ws, png, view="all"):
    ws = Path(ws)
    view = (view or "all").strip()
    pdfs = outputs_files(ws, {".pdf"})
    mids = outputs_files(ws, {".mid", ".midi"})
    F = [pdf_line(ws, p) for p in pdfs[:4]]
    if len(pdfs) > 4:
        F.append(f"... and {len(pdfs) - 4} more PDF(s): {[p.name for p in pdfs[4:8]]}")
    if not pdfs:
        F.append("no PDF under outputs/ yet")
    F += [midi_line(ws, p) for p in mids[:2]]
    F.append(ly_line(ws))
    F.append(fresh_line(ws, pdfs + mids))
    tiles, shown, total = [], 0, 0
    sel = pdfs if view == "all" else [p for p in pdfs if p.stem == view or p.name == view]
    npages = 0
    for p in sel:
        try:
            npages += pdfkit.page_count(p)
        except Exception:  # noqa
            pass
    dpi = 72 if npages <= 2 else 54 if (npages <= 6 or view != "all") else 36
    for p in sel:
        try:
            pages, n = render_pages(p, dpi, 1, 12 if view == "all" else 8)
        except Exception:  # noqa
            continue
        total += n
        shown += len(pages)
        tiles += [(f"{p.relative_to(ws / 'outputs').as_posix()} p{k}/{n}", im) for k, im in pages]
    grid(tiles, png, 6 if view == "all" else 4,
         None if pdfs else "no PDF under outputs/ yet" if view == "all" else f"no PDF named {view!r} under outputs/")
    if view != "all" and not sel:
        F.append(f"view {view!r}: no such PDF (views: all, {', '.join(p.stem for p in pdfs[:6])})")
    F.append(f"render: {pdfkit.VERSION} at {dpi} dpi, {shown} of {total} page(s) shown (view {view})")
    if len(F) > 10:
        F = F[:9] + F[-1:]
    return str(png), F


def page(ws, file, page_no, png, dpi=110):
    p = Path(file) if Path(file).is_absolute() else Path(ws) / file
    if not p.is_file():
        raise FileNotFoundError(f"{file}: no such PDF")
    pages, n = render_pages(p, dpi, int(page_no), int(page_no))
    if not pages:
        raise ValueError(f"{file} has {n} page(s); page {page_no} does not exist (pages are 1-based)")
    pages[0][1].save(png)
    _, _, hits = edge_ink(p)
    h = [e for k, e in hits if k == int(page_no)]
    return str(png), [f"{p.name} page {page_no} of {n} at {dpi} dpi",
                      f"edge: INK within {EDGE_MM:g} mm of the page edge {h[0]}" if h else
                      f"edge: no ink within {EDGE_MM:g} mm of the page edge"]


# ------------------------------------------------------------------------------------------------ notes
def _range(measures):
    if not measures:
        return None
    m = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+))?\s*", str(measures))
    if not m:
        raise ValueError("measures must look like 13 or 46-49")
    a = int(m.group(1))
    return a, int(m.group(2) or a)


def _pick(part, index, name):
    """part filter: none -> all; a number -> that 1-based part/track; text -> name contains it (case-insensitive)."""
    if part in (None, ""):
        return True
    s = str(part).strip()
    return s == str(index) if s.isdigit() else s.lower() in str(name or "").lower()


def mscz_to_xml(mscz, tmp):
    out = Path(tmp) / (Path(mscz).stem + ".musicxml")
    q = subprocess.run(["mscore", "-o", str(out), str(Path(mscz).resolve())], cwd=tmp, capture_output=True, text=True,
                       timeout=600, stdin=subprocess.DEVNULL)
    if q.returncode != 0 or not out.is_file():
        raise RuntimeError(f"mscore -o {out.name} failed rc={q.returncode}: {(q.stdout + q.stderr)[-400:]}")
    return out


def _token(n, slur_marks):
    if n.isRest:
        return f"r{_q(n.duration.quarterLength)}" if not n.duration.isGrace else "r"
    if n.isChord:
        name = "+".join(p.nameWithOctave for p in n.pitches)
        tie = any(x.tie is not None and x.tie.type in ("start", "continue") for x in n.notes) or \
            (n.tie is not None and n.tie.type in ("start", "continue"))
    else:
        name = n.pitch.nameWithOctave
        tie = n.tie is not None and n.tie.type in ("start", "continue")
    g = n.duration.isGrace
    s = f"{_q(n.offset)} {'g' if g else _q(n.duration.quarterLength)} {name}"
    return s + ("~" if tie else "") + slur_marks.get(id(n), "")


def notes_xml(path, rng, part):
    from music21 import bar, converter, spanner, stream
    sc = converter.parse(str(path))
    lines = []
    parts = list(sc.parts)
    for pi, p in enumerate(parts, start=1):
        pname = p.partName or p.id or f"part {pi}"
        if not _pick(part, pi, pname):
            continue
        ins = p.getInstrument(returnDefault=False)
        tr = getattr(ins, "transposition", None) if ins is not None else None
        lines.append(f"part {pi}: {pname!r}" + (f" (written pitch; sounds {tr.directedNiceName})" if tr is not None
                                                 and tr.semitones else " (written = sounding pitch)"))
        sl, volta, seen = {}, {}, set()
        for sp in list(p.spannerBundle) + list(sc.spannerBundle):
            if id(sp) in seen:
                continue
            seen.add(id(sp))
            if isinstance(sp, spanner.Slur):
                els = sp.getSpannedElements()
                if els:
                    sl[id(els[0])] = sl.get(id(els[0]), "") + "("
                    sl[id(els[-1])] = sl.get(id(els[-1]), "") + ")"
            elif isinstance(sp, spanner.RepeatBracket):
                for m in sp.getSpannedElements():
                    volta[id(m)] = sp.number
        for m in p.getElementsByClass(stream.Measure):
            if rng and not (rng[0] <= (m.number or 0) <= rng[1]):
                continue
            head = f"  m{m.number}"
            if m.timeSignature is not None:
                head += f" {m.timeSignature.ratioString}"
            if isinstance(m.leftBarline, bar.Repeat):
                head += " |:"
            if id(m) in volta:
                head += f" [volta {volta[id(m)]}]"
            if isinstance(m.rightBarline, bar.Repeat):
                head += " :|"
            vs = list(m.voices) or [m]
            body = []
            for v in vs:
                toks = [_token(n, sl) for n in v.notesAndRests]
                body.append((f"v{v.id}: " if m.voices else "") + ", ".join(toks))
            lines.append(head + "  " + " || ".join(body))
    if not lines:
        lines.append(f"no part matches {part!r}; parts: {[x.partName for x in parts]}")
    return lines


def notes_midi(path, rng, part):
    m = midi_read(path)
    end = max([o + ln for _, x in m["tracks"] for o, _, ln, _ in x] or [Fraction(0)])
    bars = bar_lines(m["timesigs"], end)
    lines = [f"{Path(path).name}: sounding pitch; bars counted in playback order (repeats as played); "
             f"{len(bars)} bars, time signatures {[(s, _q(q)) for q, s in m['timesigs']][:6]} (sig, at quarter)",
             "tracks (number, name, notes): " + str([(ti, n, len(x)) for ti, (n, x) in enumerate(m["tracks"], start=1)])]
    for ti, (name, notes) in enumerate(m["tracks"], start=1):
        if not notes:
            continue
        if not _pick(part, ti, name):
            continue
        lines.append(f"track {ti}: {name!r}, {len(notes)} notes")
        by = {}
        for o, p, ln, ch in notes:
            b = max(i for i, st in enumerate(bars) if st <= o)
            by.setdefault(b, []).append(f"{_q(o - bars[b])} {_q(ln)} {STEP_NAMES[p % 12]}{p // 12 - 1}")
        for b in sorted(by):
            if rng and not (rng[0] <= b + 1 <= rng[1]):
                continue
            lines.append(f"  bar {b + 1} (q {_q(bars[b])})  " + ", ".join(by[b]))
    return lines


def notes(ws, file, measures=None, part=None, limit=160):
    p = Path(file) if Path(file).is_absolute() else Path(ws) / file
    if not p.is_file():
        raise FileNotFoundError(f"{file}: no such file")
    rng = _range(measures)
    suf = p.suffix.lower()
    if suf in (".mid", ".midi"):
        lines = notes_midi(p, rng, part)
    elif suf == ".mscz":
        tmp = tempfile.mkdtemp(prefix="scorekit_")
        try:
            lines = [f"{p.name}: MuseScore export (mscore -o {p.stem}.musicxml) read with music21"] + \
                notes_xml(mscz_to_xml(p, tmp), rng, part)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    elif suf in (".musicxml", ".xml", ".mxl"):
        lines = [f"{p.name}: read with music21"] + notes_xml(p, rng, part)
    else:
        raise ValueError("notes reads .mscz, .musicxml/.xml/.mxl or .mid/.midi (compile a .ly to MIDI to read it)")
    if len(lines) > limit:
        lines = lines[:limit] + [f"... {len(lines) - limit} more lines: narrow with --measures / --part"]
    return lines


TEMPLATE = """#!/bin/bash
# starter build (written by Studio chain_start because none existed): for every inputs/*.mscz,
# MuseScore -> MusicXML -> musicxml2ly (raw, with a \\midi block) -> LilyPond PDF + MIDI. A raw conversion only:
# replace it with your own pipeline (hand-written .ly layout, fixes of what musicxml2ly loses). Edit freely.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p outputs/build outputs/ly outputs/pdf outputs/midi
for s in inputs/*.mscz; do
  [ -e "$s" ] || continue
  n=$(basename "$s" .mscz)
  mscore -o "outputs/build/$n.musicxml" "$s"
  musicxml2ly --midi --output="outputs/ly/$n.ly" "outputs/build/$n.musicxml"
  (cd outputs/ly && lilypond -dno-point-and-click -o "../pdf/$n" "$n.ly")
  if [ -f "outputs/pdf/$n.midi" ]; then mv -f "outputs/pdf/$n.midi" outputs/midi/; fi
done
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("look"); a.add_argument("--ws", default="."); a.add_argument("-o"); a.add_argument("--view", default="all")  # noqa: E702,E501
    a = sp.add_parser("page"); a.add_argument("file"); a.add_argument("page", nargs="?", type=int, default=1); a.add_argument("--ws", default="."); a.add_argument("-o"); a.add_argument("--dpi", type=int, default=110)  # noqa: E702,E501
    a = sp.add_parser("notes"); a.add_argument("file"); a.add_argument("--ws", default="."); a.add_argument("--measures"); a.add_argument("--part")  # noqa: E702,E501
    a = ap.parse_args()
    t0 = time.time()
    if a.cmd == "look":
        o = Path(a.o or Path(a.ws) / "outputs/.scorekit/look.png")
        o.parent.mkdir(parents=True, exist_ok=True)
        png, F = look(a.ws, o, a.view)
        print(f"sheet: {png}")
        print("\n".join(F))
    elif a.cmd == "page":
        o = Path(a.o or Path(a.ws) / f"outputs/.scorekit/{Path(a.file).stem}_p{a.page}.png")
        o.parent.mkdir(parents=True, exist_ok=True)
        png, L = page(a.ws, a.file, a.page, o, a.dpi)
        print(f"image: {png}")
        print("\n".join(L))
    elif a.cmd == "notes":
        print("\n".join(notes(a.ws, a.file, a.measures, a.part)))
    print(f"({time.time() - t0:.1f}s)", file=sys.stderr)


if __name__ == "__main__":
    main()
