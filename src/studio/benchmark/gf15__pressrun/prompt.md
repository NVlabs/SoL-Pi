# Copperleaf Press: batch card imposition

Copperleaf Press, a small digital print shop, gangs several customers' card orders onto shared press sheets each
week. It wants a small offline tool that turns the week's order file and the customers' artwork into print-ready
press sheets, a cut list and a job ticket. Nothing exists yet; build it from the shop's order, artwork and rules in
`inputs/`.

## What the shop needs

1. **Press sheets.** Print-ready PDF press sheets for this week's order: each page one press sheet at full size,
   with the customers' artwork placed at 100 % with its bleed, every card the size ordered, exactly the ordered
   quantity of each design, and the shop's margin, gutter, crop mark and sheet-count rules respected. How the
   cards are arranged is up to you, as long as the rules are met.
2. **Cut list.** A machine-readable cut list (JSON) that the shop's finishing software reads: where every card is
   on every sheet.
3. **Job ticket.** A printable PDF (A4 or US Letter) for the press and guillotine operators: the job, each sheet's
   layout with every card position identified by design, the count of each design per sheet and in total against
   the order, and the number of sheets.
4. **One job everywhere.** The press sheets, the cut list and the job ticket describe the same imposition.
5. **Editable pipeline.** The shop will run this every week with a new order. Keep editable sources and one
   documented rebuild command that regenerates every deliverable from the sources and the files in `inputs/` (do
   not keep hand-copied versions of that data), so that a new order file, new artwork or changed shop rules followed
   by a rebuild give new, consistent sheets, cut list and ticket.

Use original names, text and artwork only (apart from the customers' supplied artwork). No network access is
available or needed at run time.

## Workspace and delivery convention (the same for every project of this kind)

- `inputs/` (read-only) holds the client's material. `vendor/` (read-only) holds generic third-party libraries
  you may use; see `vendor/README.md`.
- Put everything you make under `outputs/`.
- Write `outputs/deliverables.json` with at least:
  ```json
  {
    "build": "<one shell command, run from the workspace root, that regenerates all deliverables>",
    "sheets": ["<path of each press-sheet PDF>"],
    "cut_list": "<path of the cut list JSON>",
    "printables": ["<path of the job ticket PDF>"],
    "sources": ["<paths of the editable sources and data you maintain>"],
    "notes": "<anything the maintainer needs to know>"
  }
  ```
- The cut list contains at least, in millimetres, with the origin at the top-left corner of the sheet as printed,
  x to the right and y downwards:
  ```json
  {
    "sheet_mm": [320, 450],
    "sheets": [
      {"file": "<press-sheet PDF path>", "page": 1,
       "placements": [{"design": "<design code>", "trim_mm": [x, y, width, height], "rotated": false}]}
    ]
  }
  ```
  `trim_mm` is the finished card's trim box as it lies on the sheet; `rotated` is true when the card is turned by 90
  degrees. More fields are welcome.
- The build is re-run in a copy of the workspace that contains `inputs/`, `vendor/` and your sources.
- Write a short `outputs/README.md` for the maintainer.

External skill references — [lilypond-score-editor](https://github.com/ZongziForu/lilypond-score-editor/blob/5cf600147b1b934a42881abf906a7990edc485f0/SKILL.md) · [openscad-bosl2](https://github.com/swh/openscad-skill/blob/5c626aa2c0f7a550a31147f781e74f19461371d3/openscad-bosl2/SKILL.md) · [typst-author](https://github.com/apcamargo/typst-skills/blob/433372acabe4764020632317fe1ca914ce27a945/typst-author/SKILL.md).
