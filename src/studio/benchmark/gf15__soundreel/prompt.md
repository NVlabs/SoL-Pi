# Fenwater sampler: edited field-recording reel, chapter markers and audition index

The Fenwater Sound Archive makes short listening samplers from its field recordings for the listening post at a
nature reserve. Nothing exists yet; produce the first sampler from the recordings, running order and archivist's
brief in `inputs/`.

## What the archive needs

1. **The reel.** One audio file of the whole sampler, assembled exactly as the running order and `reel.json`
   describe (trims, clip gains, crossfades and the opening and closing fades, nothing else). The archive keeps a
   lossless master: WAV or FLAC, mono, at the recordings' sample rate, 16-bit or better. You may also make a
   compressed listening copy.
2. **Chapter markers.** A WebVTT chapters file for the reel with one cue per clip, in order, whose text is the
   clip's chapter title, timed as the archivist's brief defines chapters.
3. **Audition index.** A web page that works with no network connection where a visitor can play the sampler, sees
   every chapter listed with its title, start time and the recording and trim it comes from, can click a chapter to
   play from its start, can pause and resume, and can see which chapter is playing. When the page's URL ends in
   `#chapter=<n>` (chapters numbered from 1) it opens paused at the start of chapter n.
   For automated checking, the page also provides `window.audition.state()`, returning
   `{"src": "<path of the audio file the page plays, relative to the page>", "duration_s": <n>, "current_s": <n>,
   "paused": true | false, "chapter": <number of the chapter at current_s>}`.
4. **One running order everywhere.** The reel, the chapters and the index all follow the same running order.
5. **Editable project.** The archive will make more samplers. Keep editable sources and one documented rebuild
   command that regenerates every deliverable from the sources and the data and recordings in `inputs/` (do not
   keep hand-copied versions of that data or pre-cut audio), so that a change to the running order or the
   recordings followed by a rebuild updates the reel, the chapters and the index consistently.

Use original names and text only. No network access is available or needed at run time.

## Workspace and delivery convention (the same for every project of this kind)

- `inputs/` (read-only) holds the client's material. `vendor/` (read-only) holds generic third-party libraries
  you may use; see `vendor/README.md`.
- Put everything you make under `outputs/`.
- Write `outputs/deliverables.json` with at least:
  ```json
  {
    "build": "<one shell command, run from the workspace root, that regenerates all deliverables>",
    "reel": "<path of the lossless master, relative to the workspace root>",
    "chapters": "<path of the WebVTT chapters file>",
    "index": "<path of the audition index page>",
    "sources": ["<paths of the editable sources and data you maintain>"],
    "notes": "<anything the maintainer needs to know, e.g. how to open the page>"
  }
  ```
- The page is reviewed in a current desktop Chromium opened from a plain static file server whose root is the
  workspace root, with no network access, at a 1280x800 window.
- The build is re-run in a copy of the workspace that contains `inputs/`, `vendor/` and your sources.
- Write a short `outputs/README.md` for the maintainer.

External skill references — [lilypond-score-editor](https://github.com/ZongziForu/lilypond-score-editor/blob/5cf600147b1b934a42881abf906a7990edc485f0/SKILL.md) · [openscad-bosl2](https://github.com/swh/openscad-skill/blob/5c626aa2c0f7a550a31147f781e74f19461371d3/openscad-bosl2/SKILL.md) · [typst-author](https://github.com/apcamargo/typst-skills/blob/433372acabe4764020632317fe1ca914ce27a945/typst-author/SKILL.md).
