# Sources and licenses for 3D models

The sources below are in order of preference. The redistribution notes reflect the upstream author's
review (2026-10). Check the current terms on each site before use.

| Source | How to obtain models | Best fit | Redistribution |
| --- | --- | --- | --- |
| Official KiCad 3D libraries | Installed with KiCad at `${KICAD10_3DMODEL_DIR}/<library>.3dshapes/<name>.step` | Passive components, standard IC packages, headers and connectors. Use zero offsets for renamed official footprints with unchanged pads. | CC BY-SA 4.0 with the KiCad exception. The terms apply to the model files. The exception covers designs and outputs that use those models. Reference `${KICAD10_3DMODEL_DIR}` in public repositories instead of copying model files. |
| Manufacturer | Product pages, wikis, CAD links in datasheets and uploads by manufacturer accounts on sites such as GrabCAD | Modules, development boards and specialized connectors | Follow the manufacturer's terms. Keep models internal unless redistribution is expressly permitted. |
| LCSC or EasyEDA | `easyeda2kicad --3d --footprint --lcsc_id Cxxxx --output <dir>/lib_Cxxxx` | Components in the board vendor's parts library | The terms reviewed gave no explicit permission to redistribute. Use internally only. |
| SnapEDA, Ultra Librarian and similar services | An account is required. Some models take until the next day to generate. | Parts missing from the sources above | Follow each platform's terms. |
| Custom geometry with `simple_model.py` | Build boxes and cylinders from datasheet dimensions | Missing models, discrepancies with a datasheet or public examples | You can publish your own models. Record the source of each dimension in the specification's `source` field. |

## Finding manufacturer models

- Search for `<part number> STEP` or `<part number> 3D model`. Check the manufacturer's own domain first.
- The Resources or Mechanical section of a development board wiki often includes 3D models, dimensioned DXF
  drawings and KiCad projects.
- Exporting a manufacturer's KiCad project with `kicad-cli pcb export step` can omit parts if model references
  point to internal paths such as `Y:/...`. Check the specified board thickness against the actual hardware too.

## Accuracy of custom models

- Model the external envelope. Include the body length, width and height, plus protruding connectors, levers,
  antenna sockets and through-board pins.
- Use **typical** datasheet dimensions for the geometry. Report maximum dimensions in the notes so the
  enclosure designer can choose clearances.
- Omit internal structures, lettering and fine pin details.
