# Third-Party Notices

## CrossSkill-Bench

The [benchmark](benchmark/README.md) includes third-party guides, examples and supporting files under their original terms. [Skills and licenses](benchmark/SKILL_LINKS.md) lists the bundled guides, their licenses and notices, and links to additional resources. The Studio installer does not download external guides.

## Runtime and development dependencies

The packages installed by `./install.sh` retain their own licenses.

| Package | License |
| --- | --- |
| mcp, anyio, jsonschema | MIT |
| numpy | BSD-3-Clause |
| Pillow | MIT-CMU |
| mujoco | Apache-2.0 |
| pypdfium2, with a PDFium binary | Apache-2.0 or BSD-3-Clause; PDFium's own notices ship in the wheel |
| pdfplumber, pdfminer.six | MIT |
| playwright | Apache-2.0 |
| three, @earendil-works/pi-ai (tests only) | MIT |

`requirements.txt` and `package-lock.json` pin the versions. Packages that these depend on are installed with them.

Blender, Inkscape, Typst, LilyPond, KiCad, QGIS, Godot, Aseprite, LibreOffice, FFmpeg and the other engines are installed separately by the user and run as external programs under their own licenses.

## Case study images

The Lujiazui scene in `assets/case-voice.jpg` uses map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).
