---
name: studio-page
description: >-
  The `studio` MCP tools for Inkscape -> Typst work: one linked, self-rebuilding chain (inputs -> Inkscape export ->
  your generator -> typst -> PDF) that answers every call with one sheet image (up to 12 PDF pages and exported SVGs)
  plus fact lines. Use them to build and inspect instead of assembling export/compile/inspect steps by hand.
---

# Studio for Inkscape + Typst

Tools (MCP server `studio`; each call blocks until the engines finish):

- `chain_start(build="outputs/make.sh")` — links your rebuild script (writes a starter only if the file does not
  exist: every `inputs/*.svg` exported by Inkscape as a plain SVG into `outputs/`, every `outputs/*.typ` compiled by
  Typst), runs it once and returns the sheet.
- `look(view="all"|"pdf"|"svg")` — if any chain file changed since the last build (anything in `inputs/`, the build
  script, `outputs/*.py|*.sh|*.typ|*.json|*.csv|*.yml|*.toml`, edited by any tool), the build re-runs first; then
  the sheet. The first line of facts identifies the range and total. Use `look(view="all:2")`, `pdf:2`
  or `svg:2` for the next 12 items. Failed builds withhold all previews until you edit a source or retry
  with `chain_start`.
- `page(n, pdf="")` — one PDF page at 2x with figure regions outlined in blue and text leaving the page or
  overlapping other text outlined in red, plus every text line with font, size and position.
- `svg(file)` — an Inkscape document report for an SVG in the workspace (page/viewBox, layers, objects beyond the
  page, drawing bounding box, each font-family and how Inkscape and Typst resolve it) and its Inkscape rendering.

The sheet facts: pages and size, fonts (embedded?), raster images, vector figure regions and the fonts of the text
inside them, text off the page or overlapping, header/footer text per page, SVG font families Typst cannot resolve,
stale outputs. A failed build returns its error lines instead.

Typical loop: write <code>outputs/make.sh</code> + your generator, `chain_start`, then edit and `look` / `page` until the sheet
and facts show what the task asks for. The same engines and measurements are available as plain commands (see the
pagekit skill); Studio only fuses them and re-runs your build for you.
