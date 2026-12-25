# Common pitfalls

These examples come from a four-layer board with an MCU module, an RF module, a patch antenna and a battery
holder on the back. The upstream measurements date from October 2026. Verify the dimensions again when the
components change.

## Origins and orientation

- **The STEP origin can differ from the footprint origin.** This can happen even when easyeda2kicad generates
  both files together. On one RF module, the downloaded footprint pads were offset by 2.7 mm from the model,
  while the model itself matched the project's footprint outline. Align using the actual geometry, including
  the outline, pad solids and connector positions.
- **Some models use Y as the vertical axis.** On one MCU module, Y represented the PCB thickness. Compare the
  three axis ranges in `step_report.py` to find the thickness axis.
- **KiCad rotation signs are opposite to the right-hand convention.** In KiCad 10, setting `rotate [90, 0, 0]`
  produced a −90° rotation around X. To convert Y-up to Z-up in this case, use `-90`. The wrong sign flips the
  model below the board and `verify_placement.py` reports FAIL.
- **Check for a 90° rotation.** A model measuring 9.7 × 10.1 may correspond to a 10.1 × 9.7 footprint.
  Compare the long and short sides of their bounding boxes.
- **Check directional features.** Compare antenna feed electrodes, switch levers and connector openings with
  the F.Fab markings. A 180° rotation can leave the outline unchanged.

## Heights and dimensions

- **Check vendor library dimensions against the datasheet.** Examples from the board include the following.
  - An RF module was 5.0 mm high in the model and 3.87 mm in the datasheet.
  - A GNSS module was 2.2 mm high in the model. The datasheet specified 2.5 mm typical and 2.7 mm maximum.
  - A switch lever extended 1.5 mm in the model. The specific part called for 2.0 mm.

  Use the datasheet for dimensions that affect the enclosure and record the discrepancies in the notes.
- **Check the board thickness in manufacturer projects.** One official development board's KiCad stackup
  totaled 1.6 mm, while the official solid model used 1.25 mm. Check the solid model or the physical board.
- **Some models float above the board.** One patch antenna had its bottom at z = 0.72 and needed to move down.
- **Some origins are near the middle of the body.** A model spanning z = −0.53 to 0.48 has its bottom below
  z = 0 and needs to move up.

## Back-side and through-board components

- Configure back components in the same way as front components. KiCad flips them automatically.
- Battery holder locating posts and header pins can protrude about 2 mm through the opposite face.
  Allow clearance and document the protrusion.
- If the seated battery height is unknown, inspect the cradle with `step_report.py --section x=0` and
  infer the battery axis from the curve. In one example, three section points gave a radius of 9.58 mm,
  enough for a battery 18.6 mm in diameter.

## Export

- Use `--no-dnp` to omit unpopulated components. This is usually appropriate for enclosure models.
- Use `${KICAD10_3DMODEL_DIR}` or absolute paths for models. The temporary board copy lives outside the
  original project directory, so `${KIPRJMOD}` resolves to the temporary directory.
- `kicad-cli` can warn about a missing model and still succeed. `export_step.py` exits with code 2 when
  it sees `Could not add 3D model`.
- Saving a STEP file again with CadQuery loses its colors. To retain manufacturer colors, leave the
  original file intact and set `offset` and `rotate` in the configuration.

## Downloads

- GrabCAD requires sign-in. The agent's browser may have a different session. Ask the user to sign in there
  or download the file into the designated directory.
- GrabCAD's “Download files” action may display “Preparing” for several seconds before downloading a ZIP.
  Individual file links may be unresponsive.
- Use a fresh, empty directory for each source. After extraction, read only the STEP files.
