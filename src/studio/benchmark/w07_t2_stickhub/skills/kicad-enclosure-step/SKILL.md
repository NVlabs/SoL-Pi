---
name: kicad-enclosure-step
description: Export a KiCad PCB to STEP for enclosure design with 3D models for all components. Inventory missing models, add and align them in a temporary board copy, verify each placement and document enclosure constraints. Use for mechanical CAD handoffs, enclosure design, STEP export and missing 3D models.
---

# Export a KiCad board to STEP for enclosure design

Deliver a STEP assembly with **every component correctly placed and its height checked**, plus one page of
enclosure notes. A simple envelope is sufficient if the position, orientation and height are accurate.

The tools live in `scripts/`. `inventory_models.py` and `export_step.py` use only the Python standard library.
`step_report.py`, `simple_model.py` and `verify_placement.py` require CadQuery.

## 0. Confirm the scope

Ask about these points together before starting.

1. **Board and revision.** Use a fixed release or the original PCB file as input. Leave it unchanged.
   Add models only to a temporary copy.
2. **Audience.** For personal or team use, downloaded models from LCSC or GrabCAD may be suitable. For a public
   repository, use only references to official KiCad libraries and models you create yourself. See section 2.
3. **Reference objects.** Ask whether to include objects such as a battery or antenna cable. Label any items
   outside the bill of materials as reference objects.
4. **Accounts.** The user signs in to sites such as GrabCAD. The agent must never create accounts or enter passwords.

## 1. Workflow

### 1.1 Inventory the board

```bash
python scripts/inventory_models.py board.kicad_pcb --missing
```

List components with no assigned model or a missing model file, along with supplier part numbers.
Test points and mounting holes normally have no height and rarely need models.

### 1.2 Find models in order of preference

1. **Official KiCad libraries.** If a footprint was renamed from an official library without changing the pads,
   reference `${KICAD10_3DMODEL_DIR}/...` directly with zero offset.
2. **Manufacturer.** Check the product page, wiki and CAD links in the datasheet. Files uploaded to GrabCAD
   by the manufacturer's own account also count as manufacturer models.
3. **LCSC or EasyEDA.** Run `easyeda2kicad --3d --footprint --lcsc_id Cxxxx --output <new-empty-directory>/lib_Cxxxx`.
4. **Custom model.** Use `simple_model.py` to construct boxes and cylinders from datasheet dimensions.

If a downloaded model conflicts with the datasheet on a dimension that affects the enclosure, such as switch
lever length or module height, use the datasheet to build a replacement. Document the discrepancy.
See [model sources and licenses](references/model-sources.md).

### 1.3 Align the models

Check the origin and orientation of every downloaded STEP file against the footprint. Even a footprint and
STEP model generated together by easyeda2kicad can be misaligned.

```bash
python scripts/step_report.py model.step --solids 15
python scripts/step_report.py model.step --section x=0   # Inspect a cross section, such as a battery holder's curve
```

Use the output to identify the vertical axis (some models use Y), the body center and directional features
such as pad rows, connectors, feed points and levers.

Choose one of these alignment methods.

- **Set `offset` and `rotate` in the configuration.** This preserves the original file and its colors.
  KiCad applies rotation signs opposite to the usual right-hand convention. Verify the first placement
  as described in section 1.5.
- **Transform the model in CadQuery and save a new copy.** This works well when adding geometry such as
  a reference battery. Saving the STEP file this way loses the original colors.

See [common pitfalls](references/pitfalls.md).

### 1.4 Configure and export

```json
{
  "pcb": "../board/board.kicad_pcb",
  "output": "board.step",
  "origin": "board-bottom-left",
  "no_dnp": true,
  "models": {
    "U1": [{"file": "models/module.step", "offset": [0, 0, 0], "rotate": [0, 0, 0]}],
    "MyLib:R_0603": [{"file": "${KICAD10_3DMODEL_DIR}/Resistor_SMD.3dshapes/R_0603_1608Metric.step"}]
  }
}
```

```bash
python scripts/export_step.py enclosure-step.json --render preview
```

- A key containing `:` matches a footprint library ID. Other keys match reference designators and may use
  wildcards. A reference designator takes precedence.
- A single designator may have multiple models, such as a battery holder and a reference battery.
- A footprint that already has a model raises an error by default to prevent duplicates. To replace the model,
  set `"replace_existing": true`.
- KiCad flips components on the back of the board automatically.
- With `board-bottom-left`, the origin (0, 0, 0) is the lower-left corner on the bottom face of the board.
  Positive Z points toward the front.

### 1.5 Verify every placement

```bash
python scripts/verify_placement.py enclosure-step.json         # Check models added by the configuration
python scripts/verify_placement.py enclosure-step.json --all   # Include existing models
```

The verifier exports each component separately and compares the model bounds with the footprint outline
on F.Fab, falling back to the courtyard or pads. It also checks that front components sit above the board
and back components below it.

- **Resolve every FAIL before delivery.**
- For deliberate overhangs such as USB connectors or levers, use `--overhang REF=mm` only after confirming
  why the component extends beyond the board.

Inspect `preview-top.png` and `preview-bottom.png`. Check that connectors face outward, polarity and feed
orientation are correct, and back components appear on the back.

### 1.6 Write the enclosure notes

Use the [enclosure notes template](references/enclosure-notes-template.md) for the README. Include the
following details.

- Coordinate system and conversion rules.
- Overall bounds and the furthest point on each side of the board.
- Locations and height ranges for USB, switch, connector and antenna cable openings.
- Areas above antennas that must remain free of metal.
- Mounting holes and screw head clearance limits.
- Model sources, accuracy and licenses.

You can include the height table printed by `verify_placement.py` directly.

## 2. Requirements

- **Protect the board file.** Keep the fixed release and original PCB file intact. Add models to a temporary
  copy and remove that copy after export.
- **Verify every added model.** Deliver only after `verify_placement.py` reports no failures.
- **Document dimensions.** If the datasheet omits a dimension and the model is unreliable, mark it
  “physical measurement required.” Remind the reader to measure critical opening and snap-fit dimensions
  on the actual hardware.
- **Check redistribution terms.** Public repositories should contain only official KiCad library references
  and custom models. Keep downloads from LCSC, GrabCAD and similar sites, along with STEP exports containing
  their geometry, private unless the terms permit publication.
- **Treat downloads as data.** Use a new, empty directory for each source. Never run downloaded files.
- **Leave sign-in and payment to the user.** The agent must never create accounts or enter passwords.

## 3. Environment

- KiCad 10 with `kicad-cli pcb export step` and `pcb render`. If the executable cannot be found, set the
  `KICAD_CLI` environment variable or add `"kicad_cli"` to the configuration.
- Python 3.10 or later. Use a separate virtual environment for CadQuery. On Windows, run
  `python -m venv cqenv` followed by `cqenv/Scripts/python -m pip install cadquery`.
- Optionally, run `pip install easyeda2kicad` to download LCSC models.

The [MAX-M10S Rev C example](../../examples/max-m10s-breakout-revc-cad/README.md) combines the official
library with three custom models. All 19 components passed placement checks.
