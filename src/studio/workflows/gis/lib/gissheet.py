# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Studio sheet + hand-off facts for the GIS chain (QGIS project -> outputs/make.sh -> outputs/web MapLibre page).
Shared by the studio's resident kernel (lib/gis_kernel.py) and the cold CLI below (parity test: same files -> same
sheet and facts). Everything is read from the workspace's own inputs (the QGIS project, its GeoPackage, dem.tif,
view.json) and the built page; facts are measurements only.
Sheet: row 1 = QGIS render of the project's visible layers | the page, same top-down box (terrain off);
       row 2 = the page at the view.json camera (terrain on).
usage (cold): python gissheet.py <workspace> <sheet.png> <facts.txt>"""
import json
import statistics
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gischk as K  # noqa: E402
import gischeck as C  # noqa: E402

TD = 512            # top-down panel size (px)
V3 = (1024, 640)    # 3D panel size (px)


def project_task(qgz):
    """-> (task dict for gischk.Inputs, {feature id: height from the project's 3D renderer}) read from the QGIS project."""
    K.qgis_app()
    from qgis.core import (Qgis, QgsProject, QgsVectorLayer, QgsRasterLayer, QgsExpression, QgsExpressionContext,
                           QgsExpressionContextUtils, QgsAbstract3DSymbol)
    from qgis.PyQt import sip
    import qgis._3d as q3
    pj = QgsProject(); pj.read(str(qgz))
    names, heights, hill = {"qgz": Path(qgz).name}, {}, False
    for node in pj.layerTreeRoot().findLayers():
        ly = node.layer()
        if isinstance(ly, QgsRasterLayer):
            hill |= ly.renderer().type() == "hillshade" and node.isVisible()
            continue
        if not isinstance(ly, QgsVectorLayer):
            continue
        names.setdefault("gpkg", Path(ly.source().split("|")[0]).name)
        lname = ly.source().split("layername=")[-1].split("|")[0]
        r3 = ly.renderer3D()
        if r3 is not None:
            names["building"] = lname
            s3 = sip.cast(sip.cast(r3, q3.QgsVectorLayer3DRenderer).symbol(), q3.QgsPolygon3DSymbol)
            key = getattr(getattr(QgsAbstract3DSymbol, "Property", QgsAbstract3DSymbol), "ExtrusionHeight", None)
            p = s3.dataDefinedProperties().property(key)
            e = QgsExpression(p.expressionString()) if p and p.isActive() else None
            ctx = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(ly))
            if e:
                e.prepare(ctx)
            idf = ly.fields().indexOf("id")
            for f in ly.getFeatures():
                ctx.setFeature(f)
                v = e.evaluate(ctx) if e else s3.extrusionHeight()
                heights[str(f.attribute(idf) if idf >= 0 else f.id())] = float(v) if v not in (None, "") and v == v else None
        elif ly.renderer().type() == "categorizedSymbol":
            names["fill" if ly.geometryType() == Qgis.GeometryType.Polygon else "line"] = lname
    return {"names": names, "hillshade": hill}, heights


def _label(im, text):
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 7 * len(text) + 10, 16], fill=(255, 255, 255))
    d.text((5, 3), text, fill=(0, 0, 0))
    return im


def _blank(w, h, text):
    im = Image.new("RGB", (w, h), (235, 235, 235))
    ImageDraw.Draw(im).text((20, h // 2), text, fill=(90, 0, 0))
    return im


def facts(fmt, sem, meas):
    """Checker measurements -> <= 10 plain fact lines (no verdicts)."""
    c = {x["id"]: x for x in fmt + sem}
    out = []
    if "page:loads" not in c:
        return ["page: outputs/web/index.html missing" if not c.get("file:index_html", {}).get("pass") else "page: not loaded"]
    pl = c["page:loads"]
    if "error" in pl:
        return ["page: did not load (window.map never became loaded/idle): " + pl["error"][:240]]
    errs = meas.get("page_errors") or []
    out.append(f"page: loaded+idle in {pl['load_s']} s; requests outside the local server: {len(c['page:offline']['external'])}"
               + (f"; page errors {len(errs)}: {errs[0][:160]}" if errs else ""))
    tl = meas.get("tiles") or {}
    out.append("tiles: " + ("; ".join(f"{a} {v['type']} z<={v['max_zoom']}" + (f" layers {v['layers']}" if v["layers"] else "") for a, v in tl.items())
                            or "no .pmtiles archive referenced by the page"))
    fi = c.get("tiles:feature_ids", {}).get("counts")
    if fi:
        out.append("feature ids in tiles vs project: " + ", ".join(f"{k} {v['source'] - v['missing']}/{v['source']}" for k, v in fi.items() if isinstance(v, dict))
                   + f"; ids not in the project {fi['extra_ids']}")
    cm = c.get("camera:initial_view")
    if cm:
        w = cm["want"]
        out.append(f"initial camera vs view.json: centre off {cm['center_err_m']} m, zoom {cm['zoom']} ({w['zoom']}), "
                   f"pitch {cm['pitch']} ({w['pitch']}), bearing {cm['bearing']} ({w['bearing']})")
    v3 = c.get("view3d:terrain_and_extrusions")
    if v3:
        out.append(f"3D: terrain {json.dumps(v3['terrain'])}; extrusion features in the box {v3['extrusions_in_box']}"
                   + ("; hillshade layer " + ("shown" if c["style:hillshade"]["pass"] else "missing") if "style:hillshade" in c else ""))
    h, b = c.get("buildings:heights"), c.get("buildings:on_terrain")
    if h:
        out.append(f"extrusion heights vs the project's 3D renderer: {h['matched']} matched, {h['bad']} differ by > 0.1 m"
                   + (f" e.g. {h['examples'][:3]}" if h["examples"] else ""))
    if b:
        out.append(f"extrusion bases vs terrain under them: {b['matched']} matched, {b['bad']} off by > 0.1 m" + (f" e.g. {b['examples'][:3]}" if b["examples"] else ""))
    te = c.get("terrain:elevation")
    if te:
        ex = te["examples"]
        out.append(f"terrain height vs dem.tif at {te['n']} points: median |diff| {te['median_err_m']} m (exaggeration {te['exaggeration']})"
                   + (f"; e.g. dem {ex[0][0]} vs page {round(ex[0][1], 1) if isinstance(ex[0][1], (int, float)) else ex[0][1]}" if ex else ""))
    fc = c.get("colours:fill_classes")
    if fc:
        ov = fc.get("overlap") or fc.get("iou") or {}
        out.append("fill colours vs QGIS (area share per class): " + ", ".join(f"{k} {v}" for k, v in ov.items()))
    rc = c.get("colours:road_classes")
    if rc:
        out.append("line colours vs QGIS (share of each class's lines drawn in its colour): " + ", ".join(f"{k} {v}" for k, v in rc["hit_rate"].items()))
    return out[:10]


def make(ws, br=None):
    """-> (PIL sheet, fact lines) for workspace ws. br: a resident gischk.Browser (cold: own one)."""
    ws = Path(ws); task, heights = project_task(next((ws / "inputs").glob("*.qgz")))
    inp = K.Inputs(ws / "inputs", task)
    box, _ = inp.box(TD, TD)
    q = Image.fromarray(K.qgis_render(inp.qgz, box, TD, TD))
    web = ws / "outputs/web"
    own = br is None
    if not (web / "index.html").is_file():
        sheet = _row(q, _blank(TD, TD, "no outputs/web/index.html"), _blank(*V3, "no page"))
        return sheet, ["page: outputs/web/index.html missing"]
    br = br or K.Browser()
    try:
        srv = K.Server(web)
        try:
            pg = br.open(srv.url + "index.html", TD, TD)
            K.set_view(pg, inp.box_camera(TD, TD), None, False); m = Image.fromarray(K.canvas(pg)); pg.close()
            pg = br.open(srv.url + "index.html", *V3)
            lon, lat = inp.view_lonlat(); v = inp.view
            K.set_view(pg, {"center": [lon, lat], "zoom": v["zoom"], "pitch": v["pitch"], "bearing": v["bearing"]}, None, True)
            m3 = Image.fromarray(K.canvas(pg)); pg.close()
        except Exception as e:  # noqa
            m, m3 = _blank(TD, TD, "page did not load"), _blank(*V3, str(e)[:120])
        finally:
            srv.close()
        fmt, sem, meas = C.run_checks(ws, ws / "inputs", task, br=br, expected=heights)
    finally:
        if own:
            br.close()
    return _row(q, m, m3), facts(fmt, sem, meas)


def _row(q, m, m3):
    sheet = Image.new("RGB", (V3[0], TD + V3[1]), (255, 255, 255))
    sheet.paste(_label(q.convert("RGB"), "QGIS project (top-down)"), (0, 0))
    sheet.paste(_label(m.convert("RGB"), "page, same box (terrain off)"), (TD, 0))
    sheet.paste(_label(m3.convert("RGB"), "page at the view.json camera"), (0, TD))
    return sheet


if __name__ == "__main__":
    K.ensure_display()
    im, fl = make(sys.argv[1])
    im.save(sys.argv[2])
    Path(sys.argv[3]).write_text("\n".join(fl) + "\n")
