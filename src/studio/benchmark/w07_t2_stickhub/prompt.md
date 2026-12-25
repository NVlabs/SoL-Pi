# Sleeve case for StickHub: KiCad -> STEP -> build123d

`inputs/board/` is the KiCad 9 project of StickHub, a small USB hub on a stick. One end of the board is a USB-A plug
made from the board itself (the copper fingers of J1); the seven JST-SH ports J2–J8 sit along the two long edges. I want
a two-part sleeve case for it, a base and a lid, and a build I can re-run whenever the board changes.

1. **Build script.** Write `outputs/make.sh`. I will run it from the workspace root as `bash outputs/make.sh`. It must
   regenerate everything below from `inputs/board/` with no manual steps:
   - `outputs/board.step`: the board with its components, exported from KiCad;
   - `outputs/enclosure_base.step` and `outputs/enclosure_lid.step`: one solid each;
   - `outputs/review.png`: one review sheet.
   Keep KiCad's default STEP coordinates for all three STEP files, so that they open already assembled.
2. **The case.**
   - The plug end of the board passes out through a slot in the end wall, with 0.3 mm of clearance around the board.
     The plug itself stays outside the case, so it can go into a USB port.
   - Inside the case, there is 1.0 mm of clearance between the populated board (the board and every part on it) and the
     inside of the walls and lid. Nothing on the board touches the case. Note that the big capacitor C38 hangs over the
     far end of the board and below it; it has to fit inside too.
   - The board rests on ledges in the base along both long edges. There are parts on the underside close to the
     edges; the ledges leave them the same 1.0 mm of clearance (it is fine for a ledge to have gaps).
   - Each JST port gets an opening in the side wall, centred on the port, with 0.3 mm of clearance around the port all
     round.
   - The lid has one rectangular window over the seven port status LEDs (D15–D21), 0.5 mm larger than the LEDs on every
     side.
   - The base and the lid must not overlap each other.
3. **Review sheet** (`outputs/review.png`): one image with three views of the assembled case and board:
   - an isometric view;
   - a side view looking at the wall with the four ports J2–J5;
   - a top view showing the status window.
4. I will keep editing the board, for example moving the LEDs or the ports, and re-running `outputs/make.sh`.
   Everything in 2 and 3 must still hold for the edited board, with no hand edits.

`kicad-cli` (KiCad 9.0) and `blender` (4.5) are on PATH, and `python3` has build123d, numpy, trimesh, scipy and Pillow.

Skills for this task: [kicad-enclosure-step](skills/kicad-enclosure-step/SKILL.md), [kicad-cli](skills/kicad-cli/SKILL.md), [kicad-pcb](skills/kicad-pcb/SKILL.md), [enclosure-engineer](skills/enclosure-engineer/SKILL.md). Read them before you start.
