---
name: workbook-check
description: Optional read-only command `workbook-check` that lists the sheets and formulas of an .xlsx workbook, reads cells with their formulas and stored values, and recalculates a temporary copy (optionally with changed input cells) in LibreOffice.
---

# workbook-check

Run from the workspace with `workflows/workbook/bin` on PATH.

```
workbook-check FILE                                   # overview
workbook-check FILE --cells 'Sheet1!B2' 'Sheet1!A1:C5'  # formulas + stored values
workbook-check FILE --recalc --cells 'Sheet1!D2:D9'     # recalculated values, error cells, stored-vs-recalculated
workbook-check FILE --set 'Sheet1!B2' 5 --set 'Sheet1!C2' '=B2*2' --cells 'Sheet1!D2'
workbook-check --request '{"file": "FILE", "cells": ["Sheet1!B2"], "set": {"Sheet1!B2": 5}, "recalc": true}'
```

Inspect an .xlsx workbook without modifying it (optional helper; read-only).
- file: path of the .xlsx relative to the workspace (required).
- file only: overview - every sheet with its used range, cell and formula counts, stored error values, the formula
  cells grouped into ranges with one formula each (e.g. ["D2:D40", "=B2*C2"]), and defined names.
- cells: cell references or small ranges, e.g. "Sheet1!B2", "'My sheet'!A1:C5", "B2" (= first sheet); at most 200
  cells. Returns each cell's formula and the value stored in the file by the program that saved it (not recalculated).
- recalc: true - LibreOffice opens a temporary copy, recalculates every formula and saves it; returns the requested
  cells with recalculated values ("stored" = a different value saved in the file), every error cell (#DIV/0!, #REF!,
  #NAME?, ...) and the formula cells whose recalculated value differs from the stored one.
- set: {"Sheet1!B2": 5, "Sheet1!C2": "=B2*2", ...} - first change these cells on the temporary copy (a number,
  true/false, text, "=formula", or null to clear), then recalculate as with recalc; for checking how formulas respond
  to inputs. The file itself is never changed.
Result: one line of compact JSON with "ok": true, or "ok": false and "error".

Exit status: 0 ok, 1 error reported in the JSON (`"ok": false`), 2 usage error. A Studio MCP tool `workbook_check`
with the same arguments may also exist; it runs this command and returns the same JSON.

Notes:
- Without `--recalc`/`--set`, values are whatever the saving program cached in the file; a missing value means
  none was cached. Only `--recalc`/`--set` show what LibreOffice computes.
- Quote references containing `!` or spaces for the shell.
- `--set` never writes the file; to change the workbook, edit it with your own tools and run the check again.
