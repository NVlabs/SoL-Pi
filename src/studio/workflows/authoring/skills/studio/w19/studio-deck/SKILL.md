---
name: studio-deck
description: >-
  The `studio` MCP tools for Graphviz -> Quarto revealjs work: one linked, self-rebuilding chain (inputs -> your
  generator -> dot -> SVG -> quarto -> deck) that answers every call with one sheet image (every slide as Chromium
  draws it + the graphs) plus fact lines. Use them to build and inspect instead of assembling render/look steps by hand.
---

# Studio for Graphviz + Quarto

Tools (MCP server `studio`; each call blocks until the engines finish):

- `chain_start(build="outputs/make.sh")` — links your rebuild script (writes a starter only if the file does not
  exist: every `outputs/*.dot` through `dot -Tsvg`, every `outputs/*.qmd` through `quarto render --to revealjs`),
  runs it once and returns the sheet.
- `look(view="all"|"deck"|"graphs")` — if any chain file changed since the last build (anything in `inputs/`, the
  build script, `outputs/*.py|*.sh|*.dot|*.qmd|*.json|*.csv|*.css|*.scss|*.yml`, edited by any tool), the build
  re-runs first; then the sheet.
- `slide(n, deck="")` — one slide at full 1050x700 size with every overflowing element outlined in red, and its
  measurements (overflow, images, figure captions, cross-reference links, text).
- `graph(file)` — one Graphviz SVG as Chromium draws it, with its node/edge/cluster table, labels outside their
  node and the platform fonts Chromium used.

The sheet facts: graph sizes, node labels outside their shape, fonts used, slide list, figure captions,
cross-reference link texts, elements overflowing a slide, the smallest graph label on a slide (px), blocked network
requests and stale outputs. A failed build returns its error lines instead.

Typical loop: write <code>outputs/make.sh</code> + your generator, `chain_start`, then edit and `look` / `slide` until the
sheet and facts show what the task asks for. The same engines and measurements are available as plain commands (see
the deckkit skill); Studio only fuses them and re-runs your build for you.
