# Quarry on the Alvier ridge: before/after skyline views for the planning hearing (GDAL → Blender)

A gravel company wants to extend a quarry into the ridge across the Rhine. For the public hearing, the planning
office needs two rendered views from a planned viewing tower: the landscape as it is today, and the same view after
the final extraction stage. The views have to be geometrically honest. The objectors will hold the skyline in the
picture against photographs taken from the same spot, so the camera has to stand exactly where the brief puts it
and point exactly where it says. Everything is in `inputs/`:

- `dem/rhine_alvier_window.tif`: elevation (Copernicus DEM GLO-30 surface model, geographic WGS 84, 1 arc-second
  grid, EGM2008 orthometric heights).
- `extraction_area.geojson`: the planned extraction area as a polygon. It carries the elevation of the final quarry
  floor (`bench_elevation_m`). It came from the cantonal planning system, so check which coordinate reference system
  it is in.
- `view.json`: the viewpoint (longitude, latitude, camera height above the ground), the heading, the field of view
  and the image size.
- `spec.json`: the working grid for the elevation models, the extraction rule, the sun and the rendering and encoding
  rules.
- `LICENSE_DEM.txt`: the attribution that must go with the images.

## What I need

1. **`outputs/dem_before.tif`**: the DEM on exactly the grid in `spec.json`: the CRS, 30 m pixels, exactly the
   `te` extent, bilinear resampling, Float32, nodata -9999, heights unchanged.
2. **`outputs/dem_after.tif`**: the same grid after the extraction. Wherever a pixel centre lies inside the extraction
   polygon and the ground is above `bench_elevation_m`, the ground is lowered to the bench. Everything else stays
   exactly as in `dem_before.tif`.
3. **`outputs/view_before.png`** and **`outputs/view_after.png`**: perspective views **rendered in Blender** from
   `dem_before.tif` and `dem_after.tif`. Both use the camera from `view.json`: the position, the height above the
   ground at the viewpoint, the heading (measured from true north), level with no roll, and the horizontal field of
   view across the image width at the given image size. Both use the sun and shading model from `spec.json`: a white
   Lambertian surface lit only by the sun, with cast shadows. Write 8-bit RGBA, with the gray value linear in the
   shading and the sky fully transparent.
4. **`outputs/make.sh`**: builds all four files from `inputs/` with no manual steps. I will run it as
   `bash outputs/make.sh` from the root of a copy of this workspace. Keep any helper scripts it needs in `outputs/`
   and use relative paths.

The hearing will want other viewpoints: other towers, portrait-format pages, other times of day. The company may also
revise the extraction area, and the next version may come from a different system. I'll re-run `outputs/make.sh`
when `view.json`, `spec.json` or `extraction_area.geojson` change, so read everything from the inputs and don't
hard-code anything.

The following are on PATH: GDAL 3.13 command-line tools (`gdalwarp`, `gdal_translate`, `gdalinfo`, `gdal_rasterize`,
`ogr2ogr`, `ogrinfo`, `gdaltransform`, `gdalsrsinfo`, `gdallocationinfo`, `projinfo`, `cs2cs`, ...), `python3`
(3.12, with GDAL/osgeo, rasterio, pyproj, numpy, scipy and Pillow), and `blender` (4.5 LTS, Cycles CPU; its bundled
Python has numpy but not GDAL).

Skills for this task: `terrain-relief` (supplied separately), [blender-rendering](skills/blender-rendering/SKILL.md). Read them before you start.
