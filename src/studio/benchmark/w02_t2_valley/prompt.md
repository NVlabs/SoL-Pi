# Malbun valley: QGIS project to a 3D web map

The tourist office has a QGIS project of the Malbun valley, `inputs/valley.qgz`. Its data are in `inputs/valley.gpkg`: land cover, trails and chalets. The terrain is `inputs/dem.tif`. They want a self-contained 3D MapLibre page for their website that shows the same map.

Please build it in `outputs/`:

- `outputs/web/index.html` plus everything it needs, all inside `outputs/web/`. The page must work offline when `outputs/web/` is served by a simple static server that supports HTTP range requests; nothing may be loaded from the internet. The map fills the browser window and is available to scripts as `window.map` (a `maplibregl.Map`).
- The vector data are served as PMTiles. Every feature of the three layers is kept, with its attributes.
- The terrain comes from `inputs/dem.tif`, as raster-DEM tiles (also PMTiles), shown as true-scale 3D terrain. Like the QGIS project, the map also shows hillshading.
- The style reproduces the QGIS project's symbology: the same classes with the same colours, and trail widths as in the project. Chalets are extruded in 3D, using the heights the project's 3D view uses, and stand on the terrain.
- When the page opens, the camera shows the view described in `inputs/view.json` (centre in the CRS given there, MapLibre zoom, pitch and bearing).
- `outputs/make.sh` rebuilds all of `outputs/web/` from `inputs/` alone. The office will update the extract and the QGIS project (another part of the valley, possibly another coordinate system, new classes) and will run `bash outputs/make.sh` from the workspace root to refresh the page, so do not hard-code anything that comes from the inputs.

Environment: PyQGIS 3.44 (`python`, with `qgis.core`), GDAL/OGR command-line tools and Python bindings, `tippecanoe`, `pmtiles` (go-pmtiles CLI), Node with `maplibre-gl` and `pmtiles` installed under `$NODE_PATH`, and Playwright with Chromium for Python. There is no physical display. `vw-display-run CMD ...` runs a command with a virtual X display and software OpenGL; headless Chromium does not start on this machine, so run a headed Chromium under it. Everything you need is installed, so please don't download anything.

Skills for this task: [qgis-syntax-pyqgis-api](skills/qgis-syntax-pyqgis-api/SKILL.md), [qgis-impl-3d-visualization](skills/qgis-impl-3d-visualization/SKILL.md), [qgis-core-coordinate-systems](skills/qgis-core-coordinate-systems/SKILL.md), [qgis-errors-projections](skills/qgis-errors-projections/SKILL.md), [gdal](skills/gdal/SKILL.md), [maplibre-tile-sources](skills/maplibre-tile-sources/SKILL.md), [maplibre-pmtiles-patterns](skills/maplibre-pmtiles-patterns/SKILL.md), [maplibre-terrain-rendering](skills/maplibre-terrain-rendering/SKILL.md), [maplibre-cartography](skills/maplibre-cartography/SKILL.md). Read them before you start.
