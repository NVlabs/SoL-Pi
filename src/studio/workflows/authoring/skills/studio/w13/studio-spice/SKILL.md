---
name: studio-spice
description: >-
  The `studio` MCP tools for KiCad -> ngspice work: one linked, self-rebuilding chain (schematic -> netlist ->
  ngspice -> curves) that answers every call with one sheet image plus fact lines. Use them to build and inspect
  instead of assembling export/sim/plot/look steps by hand.
---

# Studio for KiCad + ngspice

Tools (MCP server `studio`; each call blocks until the engines finish):

- `chain_start(build="outputs/make.sh")` — links your rebuild script (writes a starter only if the file does not
  exist: kicad-cli SPICE export to <code>outputs/netlist.cir</code>, then `ngspice -b outputs/testbench.cir` if present), runs it
  once and returns the sheet.
- `look(view="all"|"schematic"|"curves")` — if any chain file changed since the last build (anything in `inputs/`,
  the build script, `outputs/*.py|*.sh|*.cir`, edited by any tool), the build re-runs first; then the sheet.
- `spice(deck, name="probe")` — run an ad-hoc ngspice deck now (saved under `outputs/studio_runs/`); returns rc,
  error/print/meas lines and a plot of each `wrdata` file it wrote.

The sheet: the schematic as KiCad draws it, every `outputs/*.csv` curve, and up to 10 facts — the netlist kicad-cli
exports from the current schematic, whether <code>outputs/netlist.cir</code> still matches it, `report.json` values, curve
ranges, and whether outputs are older than inputs. A failed build returns its error lines instead.

Typical loop: write <code>outputs/make.sh</code> + your testbench/analysis script, `chain_start`, then edit and `look` until the
sheet and facts show what the task asks for. The same engines and kit are available as plain commands (see the
spicekit skill); Studio only fuses them and re-runs your build for you.
