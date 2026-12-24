---
name: studio-score
description: >-
  The `studio` MCP tools for MuseScore -> MusicXML -> LilyPond engraving: one linked, self-rebuilding chain (the .mscz
  source -> your build script -> LilyPond PDF + MIDI) that answers every call with one sheet image (the pages of every
  PDF under outputs/) plus fact lines (pages, paper, ink at the page edge, MIDI notes/bars/time signatures, .ly blocks,
  freshness), and per-measure note listings of the source, a MusicXML or the MIDI. Use them to build and inspect
  instead of assembling convert/compile/look steps by hand.
---

# Studio for MuseScore + LilyPond

Tools (MCP server `studio`; each call blocks until the engines finish):

- `chain_start(build="outputs/make.sh")` — links your rebuild script (writes a starter only if the file does not
  exist: for every `inputs/*.mscz`, `mscore` -> MusicXML -> raw `musicxml2ly --midi` -> `lilypond` PDF + MIDI), runs
  it once and returns the sheet.
- `look(view="all"|STEM)` — if any chain file changed since the last build (anything in `inputs/`, the build script,
  `outputs/**/*.ly|*.ily|*.py|*.xsl|*.json`, `outputs/*.sh`, edited by any tool), the build re-runs first; then the
  sheet. `view="score"` shows only `score.pdf`, larger.
- `page(file, page=1)` — one PDF page (1-based) at reading resolution, plus its edge-ink line.
- `notes(file, measures="", part="")` — the notes measure by measure of a `.mscz` (exported by MuseScore to a private
  MusicXML), a `.musicxml`, `.xml`, `.mxl` (written pitch, per part/staff/voice, time signatures, repeat barlines, voltas)
  or a `.mid`, `.midi` (sounding pitch, bars counted in playback order). `measures="46-49"`, `part="1"` or a name.
  Token = onset-in-bar length pitch in quarters (`B-4` = B flat 4); `~` tie, `(` `)` slur start/end, `g` grace.

The sheet facts: per PDF pages, paper size and ink within 2 mm of a page edge; per MIDI file notes per track,
length, bars in playback order, time signatures, tempo; which .ly files have `\layout` / `\midi` blocks and their
`\include`s; PDFs/MIDI older than an input or a .ly/.ily. A failed build returns its error lines instead.

Typical loop: write <code>outputs/make.sh</code> + your .ly layout files, `chain_start`, compare `notes` of the source with
`notes` of the MIDI and the engraved pages (`page`), edit and `look` until pages and facts show what the task asks
for. The same engines and measurements are available as plain commands (`mscore`, `musicxml2ly`, `lilypond`,
`scorekit`; see the scorekit skill); Studio only fuses them and re-runs your build for you.
