# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""GIS chain checker / capture library (QGIS reference render, MapLibre page capture in Chromium on Xvfb+llvmpipe).
Used by gischeck.py and by the studio sheets."""
import functools, glob, gzip, io, json, math, os, re, shutil, subprocess, sys, threading, time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
import numpy as np
from PIL import Image, ImageDraw

VWRUN = os.environ.get("GIS_VWRUN") or shutil.which("vw-display-run")
CHROME_ARGS = ["--ignore-gpu-blocklist", "--use-gl=angle", "--use-angle=gl", "--no-sandbox", "--disable-dev-shm-usage"]
WEBMERC = 40075016.685578488
TILE = 512


def ensure_display():
    """Re-exec the current script on a private Xvfb display (Mesa llvmpipe) unless one is set."""
    if VWRUN and not os.environ.get("DISPLAY"):
        os.environ.setdefault("LP_NUM_THREADS", "8")
        os.execvp(VWRUN, [VWRUN, sys.executable, *sys.argv])


# ---------------------------------------------------------------- static server with HTTP Range (PMTiles needs it)
class _H(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header("Accept-Ranges", "bytes"); self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_head(self):
        rng, path = self.headers.get("Range"), self.translate_path(self.path)
        if not rng or not os.path.isfile(path):
            return super().send_head()
        m = re.match(r"bytes=(\d*)-(\d*)", rng); size = os.path.getsize(path)
        if not m or (not m[1] and not m[2]):
            return super().send_head()
        a = int(m[1]) if m[1] else max(0, size - int(m[2]))
        b = min(int(m[2]), size - 1) if (m[1] and m[2]) else size - 1
        with open(path, "rb") as f:
            f.seek(a); data = f.read(b - a + 1)
        self.send_response(206); self.send_header("Content-Type", self.guess_type(path))
        self.send_header("Content-Range", f"bytes {a}-{b}/{size}"); self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        return io.BytesIO(data)


class Server:
    def __init__(self, root):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_H, directory=str(root)))
        self.httpd.daemon_threads = True
        self.t = threading.Thread(target=self.httpd.serve_forever, daemon=True); self.t.start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/"

    def close(self):
        self.httpd.shutdown(); self.httpd.server_close()


# ---------------------------------------------------------------- inputs
def _ogr_layer(gpkg, name):
    from osgeo import ogr, osr
    from shapely import wkb
    ds = ogr.Open(str(gpkg)); ly = ds.GetLayerByName(name)
    src = ly.GetSpatialRef(); src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    dst = osr.SpatialReference(); dst.ImportFromEPSG(3857); dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ct = osr.CoordinateTransformation(src, dst); out = []
    for f in ly:
        g = f.GetGeometryRef().Clone(); g.Transform(ct)
        out.append(({k: f.GetField(k) for k in f.keys()}, wkb.loads(bytes(g.ExportToWkb()))))
    return out


class Inputs:
    """The task inputs a check / sheet is measured against."""
    def __init__(self, inputs_dir, task):
        self.dir = Path(inputs_dir); self.task = task; nm = task["names"]
        self.gpkg = self.dir / nm["gpkg"]; self.qgz = self.dir / nm["qgz"]; self.dem = self.dir / "dem.tif"
        self.view = json.loads((self.dir / "view.json").read_text())
        self.layers = {k: _ogr_layer(self.gpkg, nm[k]) for k in ("fill", "line", "building")}
        xs = [g.bounds for _, g in self.layers["fill"]]
        x0, y0, x1, y1 = min(b[0] for b in xs), min(b[1] for b in xs), max(b[2] for b in xs), max(b[3] for b in xs)
        self.cx, self.cy = (x0 + x1) / 2, (y0 + y1) / 2
        self.side = 0.8 * min(x1 - x0, y1 - y0)   # acceptance box: central 80 % of the extract, square, Web Mercator

    def expected_height(self, a):
        h, l = a.get("height"), a.get("levels")
        return h if h is not None else (l * 3 if l is not None else None)

    def view_lonlat(self):
        from pyproj import Transformer
        lat, lon = Transformer.from_crs(self.view["crs"], "EPSG:4326").transform(*self.view["center"])
        return lon, lat

    def box(self, W, H):
        res = self.side / max(W, H)
        return (self.cx - W / 2 * res, self.cy - H / 2 * res, self.cx + W / 2 * res, self.cy + H / 2 * res), res

    def box_camera(self, W, H):
        from pyproj import Transformer
        _, res = self.box(W, H)
        lon, lat = Transformer.from_crs("EPSG:3857", "EPSG:4326", always_xy=True).transform(self.cx, self.cy)
        return {"center": [lon, lat], "zoom": math.log2(WEBMERC / (TILE * res)), "pitch": 0, "bearing": 0}

    def palette(self):
        """{'fill': {class: rgb}, 'line': {class: (rgb, width_mm)}} read from the QGIS project itself."""
        qgis_app()
        from qgis.core import QgsProject
        pj = QgsProject(); pj.read(str(self.qgz)); out = {"fill": {}, "line": {}}
        for ly in pj.mapLayers().values():
            for k in ("fill", "line"):
                if ly.name() == self.task["names"][k]:
                    for c in ly.renderer().categories():
                        col = c.symbol().color(); rgb = (col.red(), col.green(), col.blue())
                        out[k][str(c.value())] = rgb if k == "fill" else (rgb, c.symbol().width())
        return out


# ---------------------------------------------------------------- QGIS
_APP = None


def qgis_app():
    global _APP
    if _APP is None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from qgis.core import QgsApplication
        _APP = QgsApplication.instance() or QgsApplication([], False); _APP.initQgis()
        import qgis._3d as q3
        q3.Qgs3D.initialize()   # 3D renderer types, else renderer3D() is None after reading a project
    return _APP


def qgis_render(qgz, box, W, H, only=None, out=None):
    """Render the project's visible layers (or only the named ones) for a Web Mercator box; labels off. -> RGB array."""
    qgis_app()
    from qgis.core import QgsProject, QgsMapSettings, QgsMapRendererParallelJob, QgsCoordinateReferenceSystem, QgsRectangle
    from qgis.PyQt.QtCore import QSize
    from qgis.PyQt.QtGui import QColor
    pj = QgsProject(); pj.read(str(qgz))
    lys = [n.layer() for n in pj.layerTreeRoot().findLayers() if (n.layer().name() in only if only else n.isVisible())]
    ms = QgsMapSettings(); ms.setLayers(lys); ms.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    ms.setExtent(QgsRectangle(*box)); ms.setOutputSize(QSize(W, H)); ms.setOutputDpi(96); ms.setBackgroundColor(QColor("white"))
    ms.setTransformContext(pj.transformContext())
    ms.setFlag(QgsMapSettings.DrawLabeling, False); ms.setFlag(QgsMapSettings.Antialiasing, False)   # MapLibre fills are drawn without antialiasing too
    job = QgsMapRendererParallelJob(ms); job.start(); job.waitForFinished()
    img = job.renderedImage(); buf = io.BytesIO()
    from qgis.PyQt.QtCore import QBuffer, QIODevice
    qb = QBuffer(); qb.open(QIODevice.WriteOnly); img.save(qb, "PNG"); qb.close()
    im = Image.open(io.BytesIO(bytes(qb.data()))).convert("RGB")
    if out:
        im.save(out)
    return np.asarray(im)


# ---------------------------------------------------------------- MapLibre in Chromium
IDLE_JS = """() => new Promise(res => { const m = window.map; let done = false; const fin = v => { if (!done) { done = true; res(v); } };
  m.once('idle', () => fin(true)); m.triggerRepaint(); setTimeout(() => fin(false), 90000); })"""
CANVAS_JS = """() => new Promise(res => { const m = window.map; m.once('render', () => res(m.getCanvas().toDataURL('image/png'))); m.triggerRepaint(); })"""


class Browser:
    def __init__(self):
        from playwright.sync_api import sync_playwright
        self.pw = sync_playwright().start()
        self.b = self.pw.chromium.launch(headless=False, args=CHROME_ARGS)

    def close(self):
        try:
            self.b.close()
        finally:
            self.pw.stop()

    def open(self, url, W=1024, H=1024, timeout=120):
        """Open the page offline (only 127.0.0.1 is reachable) and wait for window.map to be loaded and idle."""
        ctx = self.b.new_context(viewport={"width": W, "height": H}, device_scale_factor=1)
        pg = ctx.new_page(); pg.external, pg.errors = [], []

        def route(r):
            u = r.request.url
            if urlparse(u).hostname in ("127.0.0.1", "localhost") or u.startswith(("data:", "blob:")):
                r.continue_()
            else:
                pg.external.append(u); r.abort()
        pg.route("**/*", route)
        pg.on("pageerror", lambda e: pg.errors.append(str(e)[:300]))
        pg.on("console", lambda m: pg.errors.append(("console: " + m.text)[:300]) if m.type == "error" else None)
        t = time.time()
        pg.goto(url, wait_until="load", timeout=timeout * 1000)
        pg.wait_for_function("() => window.map && window.map.loaded && window.map.isStyleLoaded && window.map.isStyleLoaded()",
                             timeout=timeout * 1000, polling=250)
        pg.evaluate(IDLE_JS)
        pg.load_s = time.time() - t
        pg.add_style_tag(content=".maplibregl-control-container{display:none!important}")
        return pg


def idle(pg):
    return pg.evaluate(IDLE_JS)


def canvas(pg, out=None):
    d = pg.evaluate(CANVAS_JS)
    im = Image.open(io.BytesIO(__import__("base64").b64decode(d.split(",", 1)[1]))).convert("RGB")
    if out:
        im.save(out)
    return np.asarray(im)


def set_view(pg, cam, layers_visible_types=None, terrain=True):
    """Move the camera; optionally show only layers of the given types; terrain on/off (restored by reset_view)."""
    pg.evaluate("""([cam, types, terrain]) => { const m = window.map;
      if (window.__chk === undefined) window.__chk = {terrain: m.getTerrain(), vis: Object.fromEntries(m.getStyle().layers.map(l => [l.id, m.getLayoutProperty(l.id, 'visibility') || 'visible']))};
      const S = window.__chk;
      for (const l of m.getStyle().layers) m.setLayoutProperty(l.id, 'visibility', (types === null ? S.vis[l.id] : (types.includes(l.type) ? S.vis[l.id] : 'none')));
      m.setTerrain(terrain ? S.terrain : null);
      m.jumpTo(cam); }""", [cam, layers_visible_types, terrain])
    return idle(pg)


def style_info(pg):
    return pg.evaluate("""() => { const m = window.map; const s = m.getStyle();
      return {layers: s.layers.map(l => ({id: l.id, type: l.type, source: l.source, sourceLayer: l['source-layer'],
              visibility: (l.layout || {}).visibility || 'visible', paint: l.paint || {}})),
              sources: Object.fromEntries(Object.entries(s.sources).map(([k, v]) => [k, {type: v.type, url: v.url, tiles: v.tiles, encoding: v.encoding}])),
              terrain: m.getTerrain ? m.getTerrain() : null, maxPitch: m.getMaxPitch(),
              center: m.getCenter().toArray(), zoom: m.getZoom(), pitch: m.getPitch(), bearing: m.getBearing(),
              canvas: [m.getCanvas().width, m.getCanvas().height]}; }""")


EXTRUSIONS_JS = """() => { const m = window.map; const ids = m.getStyle().layers.filter(l => l.type === 'fill-extrusion' &&
    m.getLayoutProperty(l.id, 'visibility') !== 'none').map(l => l.id);
  if (!ids.length) return [];
  const z = m.getZoom();
  return m.queryRenderedFeatures({layers: ids}).map(f => {
    const sl = m.getLayer(f.layer.id); let h = null, b = null, how = 'paint';
    const p = f.layer.paint || {};
    h = p['fill-extrusion-height']; b = p['fill-extrusion-base'];
    if (typeof h !== 'number' || (b !== undefined && typeof b !== 'number')) { how = 'evaluate';
      try { const feat = {type: f.geometry.type, properties: f.properties, id: f.id};
            h = sl.paint.get('fill-extrusion-height').evaluate(feat, {}); b = sl.paint.get('fill-extrusion-base').evaluate(feat, {}); }
      catch (e) { how = 'error ' + e; } }
    return {layer: f.layer.id, props: f.properties, h, b: (b === undefined ? 0 : b), how}; }); }"""


def terrain_query(pg, pts):
    return pg.evaluate("""(pts) => { const m = window.map; const t = m.getTerrain();
      return {terrain: t, el: pts.map(p => m.queryTerrainElevation(p))}; }""", pts)


# ---------------------------------------------------------------- tiles
def pmtiles_ids(web_dir):
    """{archive: {'type', 'max_zoom', 'layers': {tile layer: set(id)}}} for every PMTiles archive under web_dir."""
    from pmtiles.reader import Reader, MmapSource, all_tiles
    import mapbox_vector_tile
    out = {}
    for p in sorted(Path(web_dir).rglob("*.pmtiles")):
        try:
            with open(p, "rb") as f:
                r = Reader(MmapSource(f)); h = r.header(); tt = getattr(h["tile_type"], "name", str(h["tile_type"]))
                d = {"type": tt, "max_zoom": h["max_zoom"], "layers": {}}
                if "MVT" in tt.upper():
                    for zxy, data in all_tiles(r.get_bytes):
                        if zxy[0] != h["max_zoom"]:
                            continue
                        if data[:2] == b"\x1f\x8b":
                            data = gzip.decompress(data)
                        for ln, ly in mapbox_vector_tile.decode(data).items():
                            s = d["layers"].setdefault(ln, set())
                            for ft in ly["features"]:
                                s.add(str(ft["properties"].get("id")))
                out[str(p.relative_to(web_dir))] = d
        except Exception as e:  # noqa
            out[str(p.relative_to(web_dir))] = {"type": "unreadable", "error": repr(e)[:200], "layers": {}}
    return out


# ---------------------------------------------------------------- image helpers
def classify(img, pal):
    """Nearest palette entry per pixel (index), with its RGB distance."""
    P = np.array(pal, dtype="float32")
    d = np.sqrt(((img.astype("float32")[:, :, None, :] - P[None, None]) ** 2).sum(-1))
    return d.argmin(-1), d.min(-1)


def to_px(box, res, x, y):
    return (x - box[0]) / res, (box[3] - y) / res


def raster_mask(geoms, box, res, W, H, grow=0):
    im = Image.new("L", (W, H), 0); dr = ImageDraw.Draw(im)
    for g in geoms:
        for p in getattr(g, "geoms", [g]):
            ring = [to_px(box, res, x, y) for x, y in p.exterior.coords]
            dr.polygon(ring, fill=1, outline=1)
            if grow:
                dr.line(ring, fill=1, width=grow * 2)
    return np.asarray(im).astype(bool)


def dem_points(inputs, n=20, seed=7):
    """n low-slope points inside the acceptance box -> [(lon, lat, dem_elevation_m, cell_relief_m)] (bilinear in the DEM's
    own grid; cell_relief = max - min of the 4 surrounding DEM posts, the resampling uncertainty of a re-tiled DEM)."""
    from osgeo import gdal, osr
    from pyproj import Transformer
    ds = gdal.Open(str(inputs.dem)); gt = ds.GetGeoTransform(); a = ds.ReadAsArray().astype("float64")
    srs = osr.SpatialReference(wkt=ds.GetProjection()); epsg = srs.GetAuthorityCode(None)
    to_dem = Transformer.from_crs("EPSG:3857", f"EPSG:{epsg}" if epsg else ds.GetProjection(), always_xy=True)
    to_ll = Transformer.from_crs("EPSG:3857", "EPSG:4326", always_xy=True)
    geo = srs.IsGeographic()
    rng = np.random.default_rng(seed); out = []
    for _ in range(4000):
        x = inputs.cx + (rng.random() - 0.5) * inputs.side * 0.9; y = inputs.cy + (rng.random() - 0.5) * inputs.side * 0.9
        u, v = to_dem.transform(x, y)
        c, r = (u - gt[0]) / gt[1] - 0.5, (v - gt[3]) / gt[5] - 0.5
        i, j = int(math.floor(r)), int(math.floor(c))
        if i < 2 or j < 2 or i > a.shape[0] - 3 or j > a.shape[1] - 3:
            continue
        fr, fc = r - i, c - j
        z = (a[i, j] * (1 - fr) * (1 - fc) + a[i, j + 1] * (1 - fr) * fc + a[i + 1, j] * fr * (1 - fc) + a[i + 1, j + 1] * fr * fc)
        lon, lat = to_ll.transform(x, y)
        dx = abs(gt[1]) * (111320 * math.cos(math.radians(lat)) if geo else 1); dy = abs(gt[5]) * (110540 if geo else 1)
        w = a[i - 1:i + 3, j - 1:j + 3]
        gx = (w[:, 2:] - w[:, :-2]).mean() / (2 * dx); gy = (w[2:, :] - w[:-2, :]).mean() / (2 * dy)
        lap = abs(w[1:3, 1:3].mean() - w.mean())
        out.append((lap + 0.05 * math.degrees(math.atan(math.hypot(gx, gy))), lon, lat, float(z), float(np.ptp(w[1:3, 1:3]))))
    out.sort()   # flattest / least curved first: tile resampling error there is smallest
    return [o[1:] for o in out[:n]]
