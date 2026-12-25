# Alpine Rhine valley print map: stitched DEM and Blender shaded relief (GDAL → Blender)

We are printing a wall map of the Rhine valley around Vaduz. The cartographer wants the relief layer rendered in
Blender, because she wants real cast shadows from the ridges into the valley, which a standard hillshade does not
give her. The elevation data came from two sources and was delivered as separate tiles. Everything is in `inputs/`:

- `tiles/*.tif`: elevation tiles (Copernicus DEM GLO-30, geographic WGS 84, 1 arc-second grid).
- `tiles.json`: lists the tiles that make up the map and gives each one's vertical datum. One tile was re-delivered
  by a survey partner in ellipsoidal heights, and its entry says how to convert it.
- `spec.json`: the print grid, the height convention, the sun, the vertical exaggeration, the shading model and the
  deliverables.
- `LICENSE_DEM.txt`: the attribution that must go on the map.

## What I need

1. **`outputs/dem_mosaic.tif`**: one seamless DEM covering the union of all tiles listed in `tiles.json`. It must be
   in orthometric heights (EGM2008) everywhere, on exactly the grid in `spec.json` (CRS, pixel size, pixels aligned
   to multiples of the pixel size, bilinear resampling, nodata -9999), as a Float32 GeoTIFF. There must be no step at
   the tile seam.
2. **`outputs/relief.tif`**: the shaded relief **rendered in Blender** from that mosaic, seen from straight above
   (orthographic, map up = north), with one pixel per mosaic pixel, georeferenced on the mosaic grid. It must use the
   sun direction and vertical exaggeration from `spec.json`. Use a white Lambertian surface lit only by the sun, with
   no sky light and no bounce light, and with cast shadows. Write it as an 8-bit single band that is linear in the
   shading: 255 means the surface faces the sun, 0 means it faces away or lies in a cast shadow, and pixels outside
   the data are also 0.
3. **`outputs/make.sh`**: builds both files from `inputs/` with no manual steps. I will run it as
   `bash outputs/make.sh` from the root of a copy of this workspace. Keep any helper scripts it needs in `outputs/`
   and use relative paths.

The map sheet may move or grow, and other partners still owe us tiles. I'll re-run `outputs/make.sh` when
`tiles/` and `tiles.json` change, so don't hard-code tile names, which tile is which, or datum offsets. Read
everything from the inputs.

The following are on PATH: GDAL 3.13 command-line tools (`gdalwarp`, `gdalbuildvrt`, `gdal_translate`, `gdalinfo`,
`gdaldem`, `gdal_calc`, `gdaltransform`, `gdalsrsinfo`, `gdallocationinfo`, `projinfo`, `cs2cs`, ...), `python3`
(3.12, with GDAL/osgeo, rasterio, pyproj, numpy, scipy and Pillow), and `blender` (4.5 LTS, Cycles CPU; its bundled
Python has numpy but not GDAL).

Skills for this task: `terrain-relief` (supplied separately), [blender-rendering](skills/blender-rendering/SKILL.md). Read them before you start.
