# Warehouse: IFC model + web viewer

I describe small buildings in a JSON file (`inputs/building.json`) and I want a build step that turns it into a proper
IFC model and a static web page that shows the model the way my reference view does (`inputs/view.json`,
`inputs/reference.png`). This one is a warehouse with a pitched roof, a loading canopy on a column grid and a
mezzanine.

**What to deliver.** Write `outputs/make.sh`. I will run it as `sh outputs/make.sh` from the workspace root; it must
regenerate `outputs/site/` from `inputs/` (whatever helper scripts it needs go in `outputs/` too). `outputs/site/`
must contain `model.ifc` and an `index.html` that I can serve as static files. Run it yourself so `outputs/site/` is
there when you finish.

**The IFC model** (`outputs/site/model.ifc`, IFC4):
- project length unit millimetre; everything placed as in the JSON (conventions below);
- one `IfcBuildingStorey` per storey (name, elevation), under building, under site, under project;
- walls (`IfcWall`), slabs (`IfcSlab`, predefined type = `kind`), the roof (`IfcRoof`, one per `roofs` entry,
  predefined type = `kind`), columns (`IfcColumn`), doors (`IfcDoor`) and windows (`IfcWindow`), each named by its
  `id` and contained in its storey; every door and window fills an `IfcOpeningElement` that cuts its wall (a real
  void, so it can be seen from outside);
- one `IfcSpace` per entry of `spaces`, named by `name`, aggregated into its storey;
- each element carries its `IfcMaterial`; every material has its colour (and transparency) as a surface style;
- georeferencing: one `IfcMapConversion` to an `IfcProjectedCRS` named `georef.crs` with map unit metre, with the
  given eastings / northings / orthogonal height / x-axis abscissa and ordinate, and the scale that converts project
  length units to map units.

**The page** (`outputs/site/index.html`), no network: use only the libraries in `vendor/` (three.js, web-ifc,
That Open components; `vendor/README.md` says how to load them offline). It must:
- load `model.ifc` and draw it with WebGL in a canvas of `view.image` pixels filling the page, on `view.background`;
- colour every element by its IFC class with the flat (unlit) `view.palette` colour, exactly that sRGB colour on
  screen; classes in `view.hidden_classes` are not drawn;
- use the fixed camera of `view.json` (IFC project coordinates in metres, Z up, `fov_deg` vertical);
- with `?storey=NAME` in the URL, draw only the elements contained in that storey;
- once drawn, set `window.AEC_VIEW = {ready: true, error: null, storey_filter, counts, storey_bboxes, map}`:
  `storey_filter` the `?storey=` value or `null`; `counts` the number of instances in the model of each of
  IfcBuildingStorey, IfcWall, IfcSlab, IfcRoof, IfcColumn, IfcWindow, IfcDoor, IfcSpace, IfcOpeningElement;
  `storey_bboxes` for every storey `[xmin, ymin, zmin, xmax, ymax, zmax]` in metres, IFC project coordinates (Z up),
  of the drawable (not hidden) elements contained in it, whatever the filter; `map` the IfcMapConversion values
  `{eastings, northings, orthogonal_height, x_axis_abscissa, x_axis_ordinate, scale}` read from the loaded model.

**JSON conventions.** Lengths in `length_unit` (mm). `site_origin` is where the site sits in the project frame. Storey
contents are relative to the storey elevation. A wall runs along its centreline `start` → `end`, `thickness`
centred on it, from the storey level up to `height`; a wall with a `profile` is that polygon instead, given as
(distance along the wall from `start`, height) points. A door or window sits in wall `wall`, `offset` along the wall
from its `start`, `sill` above the storey level (0 if absent), `width` × `height`; its body is `frame_depth` deep,
centred in the wall. A slab covers `rect` = [x0, y0, x1, y1] with its top at `top` and `thickness` below it. Each
roof plane is the rectangle `size` = [along `x_axis`, along `y_axis`] spanned from `origin`, `thickness` thick on the
side of `x_axis` × `y_axis`. `column_grid` puts a column (`size` = [x, y] section, centred on the grid point, from
the storey level up to `height`) at every intersection of the `x` and `y` grid lines, named `C-<y label><x label>`
(e.g. `C-A1`). A space covers `rect` from the storey level up to `height`. Missing values come from `defaults`.

I will keep editing `building.json` (moving doors and windows, adding storeys, new georeferencing values) and re-run
`sh outputs/make.sh` on a fresh copy of the workspace; everything above must still hold for the edited file, with
no hand edits.

Tools: `python3` has ifcopenshell 0.9 (and numpy); `blender` (4.5, headless) has the Bonsai add-on
(`bl_ext.user_default.bonsai`); `snap SITE_DIR OUT.png [--query storey=Mezzanine]` opens a static page in a
headless browser, saves a screenshot and prints `window.AEC_VIEW`.

Skills for this task: [ifcos-impl-creation](skills/ifcos-impl-creation/SKILL.md), [ifcos-impl-geometry](skills/ifcos-impl-geometry/SKILL.md), [ifcos-impl-materials](skills/ifcos-impl-materials/SKILL.md), [bonsai-impl-modeling](skills/bonsai-impl-modeling/SKILL.md), [ifc-syntax-georeferencing](skills/ifc-syntax-georeferencing/SKILL.md), [thatopen-core-web-ifc](skills/thatopen-core-web-ifc/SKILL.md), [thatopen-syntax-ifc-loading](skills/thatopen-syntax-ifc-loading/SKILL.md), [crosstech-impl-ifc-to-threejs](skills/crosstech-impl-ifc-to-threejs/SKILL.md). Read them before you start.
