# 3D enclosure model for [board name]

The source design is `<board file path>` at `<revision or commit>`. This model is for enclosure design only.
Use the original board files for manufacturing. The board file is unchanged.

## Files

| File | Contents |
| --- | --- |
| `<board-name>.step` | Board and all populated components, excluding DNP parts. List any reference objects here. |
| `preview-top.png` and `preview-bottom.png` | Front and back renders |
| `enclosure-step.json` | Export settings and model assignments for each component |
| `models/` | Additional or custom models |

To export again, run `python <skill>/scripts/export_step.py enclosure-step.json --render preview`.

## Coordinates

- All dimensions are in millimeters. The origin is the bottom face at the lower-left corner of the board.
  Positive X points right, positive Y points up and positive Z points toward the component side.
- The board spans x = 0 to [width], y = 0 to [height] and z = 0 to [board thickness].
- For board coordinates with the origin at the top left and Y increasing downward,
  STEP (x, y) = (board x, [height] − board y).
- Overall bounds are x [range], y [range] and z [range].

## Enclosure constraints

| Feature | STEP position | Notes |
| --- | --- | --- |
| Highest front component | [reference] at ([x], [y]) | Top z [value], [height] mm above the board |
| Lowest back component | [reference] | Bottom z [value] |
| Connector or USB opening | x [range], z [range], extends past [edge] to [value] | Allow clearance for the plug housing, which is larger than the receptacle |
| Switch lever | [position] | Width [value], travel [value] |
| Antenna | [position] | Only plastic above this area. Keep metal clear. |
| Through-board pins or locating posts | [position] | Extend [value] mm beyond the opposite face |
| Mounting holes | [positions and diameters] | Maximum screw head or standoff diameter [value] |

## Model sources and accuracy

| Reference | Component | Source | Alignment corrections and differences from the datasheet |
| --- | --- | --- | --- |
| … | … | … | … |

All [count] components passed `verify_placement.py` on [date]. These envelope models approximate the
manufacturer's mechanical drawings. **Measure critical opening and snap-fit dimensions on the actual hardware.**

## Licenses

List redistribution terms for each source and identify any models restricted to internal use.
