---
name: studio-chart
description: >-
  The `studio` MCP tools for DuckDB -> Plotly dashboard work: one linked, self-rebuilding chain (inputs -> your SQL /
  script -> Plotly -> offline HTML) that answers every call with one sheet image (each dashboard as Chromium draws it
  offline) plus fact lines about the figure data written into the HTML. Use them to build and inspect instead of
  assembling query/render/look steps by hand.
---

# Studio for DuckDB + Plotly

Tools (MCP server `studio`; each call blocks until the engines finish):

- `chain_start(build="outputs/make.sh")` — links your rebuild script (writes a starter only if the file does not
  exist: it runs every `outputs/*.py` with the pack python, which has duckdb and plotly), runs it once and returns
  the sheet.
- `look(view="all"|"charts"|"data")` — if any chain file changed since the last build (anything in `inputs/`, the
  build script, `outputs/*.py|*.sh|*.sql|*.json|*.csv|*.yml|*.toml`, edited by any tool), the build re-runs first;
  then the sheet. `data` = facts only.
- `sql(query, max_rows=40)` — one DuckDB query run from the workspace root (relative paths such as
  `'inputs/x/*.csv'` work); the result table as an image plus columns, types and first rows.

The sheet facts: file size, plotly.js inline or not, external resources, each figure's title/axis titles, every trace
as written into the HTML (type, mode, points, first/last x, sum of y, null y, connectgaps), blocked requests and
console errors, and stale outputs. A failed build returns its error lines instead.

Typical loop: write <code>outputs/make.sh</code> + your script, `chain_start`, check numbers with `sql`, then edit and `look`
until the sheet and facts show what the task asks for. The same engines and measurements are available as plain
commands (see the plotkit skill); Studio only fuses them and re-runs your build for you.
