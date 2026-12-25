# MAX-M10S breakout Rev C enclosure model

This example uses the unchanged `MAX-M10S-Passive.kicad_pcb` from the
[fixed Rev C release](https://github.com/John-owo/pcb-agent-workflow/blob/357cff4bc95b5908caa175f6fc0efcf51f7719c5/examples/max-m10s-breakout-revc/README.md).
The [kicad-enclosure-step skill](../../skills/kicad-enclosure-step/SKILL.md) generated the model for
enclosure design. Use the original board files for manufacturing.

![Front view of the MAX-M10S breakout](preview-top.png)

## Files in the upstream example

| File | Contents |
| --- | --- |
| `MAX-M10S-RevC.step` | The board and 19 components. Five flat test pads have no height and need no models. |
| `preview-top.png` and `preview-bottom.png` | Front and back renders |
| `enclosure-step.json` | Export settings that map footprints to models |
| `models/*.json` → `models/*.step` | Dimension specifications with sources and the resulting STEP files for three custom models |

To regenerate the assembly, run these commands from the upstream repository root with KiCad 10 and CadQuery installed.

```bash
python skills/kicad-enclosure-step/scripts/simple_model.py examples/max-m10s-breakout-revc-cad/models/*.json
python skills/kicad-enclosure-step/scripts/export_step.py examples/max-m10s-breakout-revc-cad/enclosure-step.json --render examples/max-m10s-breakout-revc-cad/preview
python skills/kicad-enclosure-step/scripts/verify_placement.py examples/max-m10s-breakout-revc-cad/enclosure-step.json
```

## Coordinates

- Dimensions are in millimeters. The origin is on the bottom face at the lower-left corner of the board.
  Positive X points right, positive Y points up and positive Z points toward the component side.
- The board measures 25.0 × 36.5 × 1.6 mm and spans x = 0–25, y = 0–36.5 and z = 0–1.6.
  Antenna socket J1 sits at the upper edge, toward increasing Y.
- The assembly spans x = 0–25, y = 0–36.5 and z = −8.63 to +4.10.

## Enclosure constraints

| Feature | STEP position | Notes |
| --- | --- | --- |
| Highest front component, U1 MAX-M10S | x 7.45–17.55, y 17.05–26.75 | Top z 4.10, or 2.5 mm above the board. The datasheet gives 2.5 mm typical and 2.7 mm maximum. |
| Antenna socket J1 (I-PEX MHF I) | x 14.3–17.3, y 32.4–35.0 | The receptacle is 1.25 mm high. A mated 20670 series plug reaches at most 2.5 mm above the board (z about 4.1). Allow a side exit for the cable. The STEP omits the passive antenna and cable. |
| Power and PPS LEDs D2 and D3 | x 15.2–16.8, y 3.9–4.7 (D2) and 1.6–2.4 (D3) | The 0603 packages are 1.1 mm high. Add windows or light pipes here to make the indicators visible. |
| Headers J2 and J3 | J2 x 2.3–4.9, J3 x 20.1–22.7, y 2.0–17.2 | The headers insert from the bottom. The plastic bodies sit on the back and the pins extend down to z −8.63. The solder ends protrude about 1.3 mm above the front face to z 2.92. The 17.78 mm row spacing fits a breadboard. |
| Back face | Headers only | No other components |
| Mounting holes | None | Secure the enclosure using the headers or by gripping the board edges. |

The upstream `verify_placement.py` height report dated 2026-10-22 recorded passes for all 19 components.

## Model sources

| Footprint | References | Source |
| --- | --- | --- |
| C_0603, R_0603, LED_0603, SOT23, Header_1x06 | C1–C3, R1–R8, D2, D3, Q1, J2, J3 | Official KiCad 10 3D library, referenced through `${KICAD10_3DMODEL_DIR}`. The renamed footprints retain the original pads and use zero offsets. See the upstream NOTICE. |
| MAX_M10S | U1 | Custom model based on Table 21 of the u-blox MAX-M10S datasheet (UBX-20035208 R08), 9.7 × 10.1 × 2.5 mm typical |
| MHF_I | J1 | Custom model based on I-PEX drawing 20279-001E-03, body 2.6 × 3.0 mm and height 1.25 mm |
| PESD3V3C1BSF | D1 | Custom model based on Nexperia DSN0603-2 (SOD962-2), 0.6 × 0.3 × 0.3 mm |

The custom models represent external envelopes only. Measure critical opening and snap-fit dimensions
on the actual hardware.

## Licenses

- The custom models in `models/` and this page use the upstream repository's MIT license.
- `MAX-M10S-RevC.step` includes geometry from the official KiCad 3D library. The upstream NOTICE describes
  the KiCad library exception that allows use of outputs incorporating these models.
