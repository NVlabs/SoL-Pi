# Rehearsal score with ties, slurs and repeats

An ensemble has written a violin and cello rehearsal piece in MuseScore (`inputs/rehearsal.mscz`).
Set the rehearsal score in LilyPond. Build a repeatable MuseScore → MusicXML → LilyPond pipeline
that produces editable `.ly` source, a rehearsal PDF and a MIDI file.

## Read-only inputs

`inputs/rehearsal.mscz` is a MuseScore Studio 4.7.8 file in G major and 4/4 time. It has two parts, violin
and cello, each on its own staff. It contains two repeated sections. The first has first and second endings
(voltas). Ties and slurs cross barlines, and the violin part has short bowing slurs nested inside long
phrasing slurs. See `inputs/README.md`.

## Tools

The following tools are available offline.

- `mscore`, the MuseScore Studio 4.7.8 command line. Use `mscore -o output.musicxml input.mscz` to export MusicXML.
- `musicxml2ly` and `lilypond` from LilyPond 2.24.4.
- `python3` with music21.

## Deliverables

1. **`outputs/make.sh`**. From the workspace root, `bash outputs/make.sh` must regenerate every file below
   from `inputs/rehearsal.mscz` on each run. Derive the notes from the MusicXML that MuseScore exports
   from the `.mscz` file during that run. You may write layout or wrapper files by hand and use
   `\include` files in `outputs/ly/`.
2. **`outputs/ly/rehearsal.ly`**. Deliver editable LilyPond 2.24.4 source for the full violin and cello score.
   It must compile with `lilypond rehearsal.ly` from `outputs/ly/`.
3. **`outputs/pdf/rehearsal.pdf`**. Submit the PDF that LilyPond generates from `rehearsal.ly`. Keep the
   printed repeat signs and numbered first and second ending brackets as written. Do not expand the repeats
   on the page. Keep all ink at least 2 mm from every paper edge and avoid clipping.
4. **`outputs/midi/rehearsal.midi`**. Generate the MIDI file from `rehearsal.ly` in performance order.
   Play the repeats and take each ending on its corresponding pass.

## Requirements

- Preserve the spelling, onset and duration of every pitch in the MuseScore file. Each MuseScore voice must
  correspond to one LilyPond voice containing exactly its notes.
- Attach ties and slurs to the same notes as in MuseScore, including those crossing barlines and the short
  slurs nested inside longer phrasing slurs.
- Preserve the measure count, the time signature in every measure, the barlines that carry repeats and
  the measure spans and numbers of the volta brackets.
- Every MIDI note must sound at the correct time and for the correct duration in performance order.
  Treat a chain of tied notes as one sustained note. LilyPond's default shortening for staccato and similar
  articulations is acceptable.
- The submitted PDF must come directly from LilyPond 2.24.4 compiling the delivered `.ly` source.
  The checks recompile it and compare the result page by page.

## Rebuild and verification

The composer may revise `inputs/rehearsal.mscz`, for instance by changing a measure's time signature.
A single run of `bash outputs/make.sh` must regenerate the result without manual edits. Leave `inputs/` unchanged.

The checks use MuseScore's own export of the input file as the reference. They compile your LilyPond source
and compare every engraved note, tie, slur, measure, time signature, repeat barline and volta bracket.
They also inspect every MIDI note and scan the margins of each PDF page.

Check the engraved result yourself. The initial `musicxml2ly` conversion may lose slurs or repeats.

Before you start, read [musescore](skills/musescore/SKILL.md) and the
[upstream lilypond-score-editor guide](https://github.com/ZongziForu/lilypond-score-editor/blob/5cf600147b1b934a42881abf906a7990edc485f0/SKILL.md).
This task also requires `scorekit`, supplied separately.
