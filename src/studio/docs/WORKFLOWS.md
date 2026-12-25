# SoLStudio profiles and source code

[Setup](MANUAL_SETUP.md) · [Specialist Action Fusion adapters](../integrations/action-fusion/README.md)

Run `"$SOL/bin/solstudio" --list` for the profiles available in this checkout. Each stdio process exposes a single profile. Choose the matching profile in the client registration command. Discovery works with the base installation. Running a workflow also requires its engines, project inputs and any fonts, plugins or SDKs it uses.

The [launcher](../server/launcher.py) maps profile names to servers. [Core tool definitions](../schema/studio_tools.json) supply parameter validation and Pi registration. The two specialist adapters use a [separate launcher](../bin/solstudio-af).

## General tools and variants

| Profile | What it does |
| --- | --- |
| [core](../server/studio_mcp.py) | Edit and inspect Blender scenes, Chromium pages and MuJoCo simulations. |
| [w10-code](../workflows/engineering/studio/film_browser.cjs) | Render Three.js or Canvas with a NumPy soundtrack. Reuse picture frames when only the audio changes. |
| [w12a](../workflows/authoring/studio/studio_w12.py) | Build a game asset workflow using LibreSprite, LDtk and Godot. |
| [w15](../workflows/engineering/studio/studio_photonics.py) | Check photonic layouts with gdsfactory, KLayout and SiEPIC. |
| [pcbfix](../workflows/engineering/studio/studio_pcbfix.py) | Check fixture geometry using KiCad and build123d. |
| [workbook](../workflows/workbook/studio/w17_workbook_server.py) | Extend w17 with workbook inspection and LibreOffice recalculation on a temporary copy. |
| [delivery](../workflows/delivery/studio/w17_delivery_server.py) | Extend workbook checks to batches of XLSX, PDF and HTML files and compare values across formats. |

## Project workflows

| Profile and source | Engines | What to check |
| --- | --- | --- |
| [w01](../workflows/godot/harness/studio_gv3.py) | Blender → Godot | Scene import, levels of detail and collision shapes |
| [w02](../workflows/gis/harness/studio_gis.py) | QGIS and GDAL → MapLibre | Maps, tiles and viewpoints |
| [w03](../workflows/robot/harness/studio_f2.py) | build123d → MuJoCo | Joints, poses and geometry |
| [w04](../workflows/aec/harness/studio_aec.py) | IfcOpenShell → browser | IFC components and floor views |
| [w05](../workflows/mol/studio/studio_mol.py) | PyMOL → Blender | Molecular views and colors |
| [w06](../workflows/robot/harness/studio_f2.py) | Blender → MuJoCo | Source scene and replay poses |
| [w07](../workflows/pcb/harness/studio_pcb.py) | KiCad → STEP → build123d | Board, enclosure and interference |
| [w08](../workflows/web/harness/studio_f1.py) | Blender → Three.js | Camera views before and after export |
| [w09](../workflows/web/harness/studio_f1.py) | Aseprite → p5.js | Atlas and browser frames |
| [w10](../workflows/engineering/studio/studio_video.py) | Blender → FFmpeg | Frames, audio and color tags |
| [w11](../workflows/engineering/studio/studio_sciviz.py) | ParaView → Blender | Surfaces, views and color scales |
| [w12](../workflows/authoring/studio/studio_w12b.py) | LDtk → Godot with godot-ldtk-importer | Levels, entities and collisions |
| [w13](../workflows/authoring/studio/studio_w13.py) | KiCad → ngspice | Schematic, netlist and plots |
| [w14](../workflows/engineering/studio/studio_print.py) | OpenSCAD → OrcaSlicer | Model and slicer settings |
| [w16](../workflows/engineering/studio/studio_terrain.py) | GDAL → Blender | Elevation, projection and lighting |
| [w17](../workflows/authoring/studio/studio_w17.py) | Inkscape → Typst | SVG, PDF, fonts and layout |
| [w18](../workflows/authoring/studio/studio_w18.py) | DuckDB → Plotly and Python Playwright | Query results and offline dashboards |
| [w19](../workflows/authoring/studio/studio_w19.py) | Graphviz → Quarto and Python Playwright | Figures and slides |
| [w20](../workflows/authoring/studio/studio_w20.py) | MuseScore → MusicXML → LilyPond | Scores, notes and MIDI |

## Shared components

- [Pi bridge](../ext/bridge.mjs) and [browser process management](../server/browser_worker.py)
- [Authoring workflows](../workflows/authoring/studio/studio_core.py) and [engineering checks](../workflows/engineering/studio/studiokit.py)
- [Build status checks before preview](../workflows/build_status.py)
