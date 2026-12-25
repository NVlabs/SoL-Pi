# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""fused Studio MCP (one server per run; the source engine and Chromium stay resident).
STUDIO_CHAIN=bt -> tools chain_start, blender, web, look   (resident Blender + resident headless Chromium)
STUDIO_CHAIN=ap -> tools chain_start, aseprite, web, look  (Aseprite CLI per call (0.1 s, no resident mode) + resident Chromium)

chain_start(source, exporter, target, asset, from_file) = kit-init (same templates, kit/chainkit.py) + link + first export
  + the first side-by-side sheet and facts. After that every source edit through the studio (a `blender` call that
  changes the scene: fingerprint in the resident Blender; an `aseprite` script that changes the file) saves the source
  automatically, re-runs the agent's exporter exactly as a user would (`blender -b <source> --python <exporter>` /
  `sh <exporter>`, subprocess), reloads the page, and returns ONE sheet (source row above target row) + <= 10 fact
  lines. A source / exporter changed on disk (shell edits) syncs at the next studio call; page files changed on disk
  reload at the next look. `look(...)` = kit-pair: the pair for the current state at a camera / times.
Sheets and facts come from kit/chainkit.py, the same code kit-pair uses; the only difference is resident
engines + automatic sync.
Without chain_start, `blender` / `aseprite` / `web` give single looks.

usage: <MCP python> studio_f1.py <workspace> <log.jsonl>
env: STUDIO_CHAIN, BLENDER, ASEPRITE, NODE, PW_MODULE, CORPUS_CHROMIUM, TMPDIR"""
import atexit
import base64
import io
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from multiprocessing.connection import Client
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ImageContent, TextContent
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from build_status import require_current  # noqa: E402

WS = Path(sys.argv[1]).resolve()
LOG = Path(sys.argv[2])
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "kit"))
import chainkit as CK  # noqa: E402
sys.path.insert(0, str(HERE.parents[2] / "server"))
from browser_worker import BrowserWorker  # noqa: E402

CHAIN = os.environ.get("STUDIO_CHAIN", "bt")
TMP = Path(tempfile.mkdtemp(prefix="studio_", dir=os.environ.get("TMPDIR")))
server = FastMCP("studio")
_bl = {"proc": None, "conn": None, "session_file": None}
browser = BrowserWorker(WS, TMP, LOG.parent, dict(os.environ))
_web = {"load_errors": []}
_link = {"cfg": None, "src_m": None, "exp_m": None, "ex": None, "view": None, "n_sync": 0}
MANUAL_EXPORT = re.compile(r"export_scene\.gltf\s*\(|ExportSpriteSheet|--sheet\b|\.blend.+--python")


def log(rec):
    with LOG.open("a") as f:
        f.write(json.dumps(rec) + "\n")


def _maybe_json(v):
    if isinstance(v, str) and v.strip()[:1] in "{[":
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            return v
    return v


def _encode(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return ImageContent(type="image", mimeType="image/png", data=base64.b64encode(buf.getvalue()).decode())


def _mtime(p):
    try:
        return os.stat(p).st_mtime_ns
    except OSError:
        return None


def _abs(p):
    return CK._abs(WS, p)


def single_sheet(tiles, nearest=False):
    s = CK.sheet_scale([i for i, _ in tiles])
    imgs = CK.scaled([i for i, _ in tiles], s, nearest)
    cols, rows = CK.grid_dims(len(imgs))
    rws = [list(zip(imgs, [l for _, l in tiles]))[r * cols:(r + 1) * cols] for r in range(rows)]
    return CK.compose(rws, cols)


# ------------------------------------------------------------------------------------------------ resident Blender
def blender_conn():
    p = _bl["proc"]
    if p is None or p.poll() is not None:
        addr_file = TMP / "blender.addr"
        addr_file.unlink(missing_ok=True)
        key = secrets.token_hex(16)
        logf = (LOG.parent / "blender_resident.log").open("a")
        _bl["proc"] = subprocess.Popen([os.environ["BLENDER"], "-b", "--factory-startup", "--python",
                                        str(HERE / "blender_server.py"), "--", str(addr_file), key],
                                       stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=WS)
        for _ in range(600):
            if addr_file.exists():
                break
            if _bl["proc"].poll() is not None:
                raise RuntimeError("resident Blender exited during start; see blender_resident.log")
            time.sleep(0.05)
        host, port = addr_file.read_text().split(":")
        _bl["conn"] = Client((host, int(port)), authkey=bytes.fromhex(key))
    return _bl["conn"]


def blender_req(req):
    try:
        c = blender_conn()
        c.send(req)
        r = c.recv()
        _bl["session_file"] = (r.get("info") or {}).get("file")
        return r
    except Exception as e:  # noqa
        _bl["proc"] = None
        return {"ok": False, "text": f"resident Blender error: {e!r}", "notes": [], "info": {}}


def blender_shots(file, times, camera, size):
    """Resident Blender render of `file` (opened if needed) -> (reply, [(PIL, label)])."""
    stamp = int(time.time() * 1000)
    pngs = [str(TMP / f"bl_{stamp}_{i}.png") for i in range(len(times))]
    req = {"cwd": str(WS), "code": None, "shots": [{"t": t, "png": p} for t, p in zip(times, pngs)], "camera": camera,
           "res": size or [0, 0]}
    if file:
        req["open"] = str(file)
    r = blender_req(req)
    tiles = []
    if r.get("ok"):
        cam = (r.get("info") or {}).get("camera") or camera
        tiles = [(Image.open(p).convert("RGB"), f"source {CK.fmt_t(t)} | {cam}") for t, p in zip(times, pngs) if Path(p).exists()]
    return r, tiles


# ------------------------------------------------------------------------------------------------ resident Chromium
def web_call(req):
    page = (WS / req["path"]).resolve()
    if not page.is_relative_to(WS):
        raise ValueError("page must be inside the workspace")
    req["path"] = page.relative_to(WS).as_posix()
    req.setdefault("timeout_s", 20)
    r = browser.call(req)
    if r.get("reloaded"):
        _web["load_errors"] = list(r.get("errors") or []) + [
            c for c in (r.get("console") or []) if c.startswith("error")]
    if not r.get("ok"):
        raise RuntimeError(" | ".join(r.get("errors") or ["page failed"]))
    return r


def page_look(path, times, camera, size, force_reload=False):
    """Keep load errors for later looks on the same version of the page."""
    r = web_call({"id": int(time.time() * 1000), "path": path, "size": size or [960, 600],
                  "look": {"times": times, "camera": camera}, "reload": force_reload})
    frames = [(f["t"], Image.open(f["png"]).convert("RGB")) for f in r.get("frames", [])]
    errors = list(dict.fromkeys(_web["load_errors"] + list(r.get("errors") or [])))
    page = CK.page_info(r["ok"], r.get("canvas"), r.get("camera_names"), errors, r.get("console"))
    return r, page, frames, r["reloaded"]


# ------------------------------------------------------------------------------------------------ link / sync / pair
def linked():
    return _link["cfg"] is not None


def need_sync():
    c = _link["cfg"]
    return linked() and (_mtime(_abs(c["source"])) != _link["src_m"] or _mtime(_abs(c["exporter"])) != _link["exp_m"])


def sync(reason):
    c = _link["cfg"]
    t0 = time.time()
    ex = CK.export(WS, c)
    _link.update(ex=ex, src_m=_mtime(_abs(c["source"])), exp_m=_mtime(_abs(c["exporter"])))
    _link["n_sync"] += 1
    return {"reason": reason, "export_ok": bool(ex.get("ok")), "export_secs": ex.get("secs"), "asset_rewritten": ex.get("asset_rewritten"),
            "n": _link["n_sync"], "secs": round(time.time() - t0, 2)}


def source_tiles(view):
    c = _link["cfg"]
    src = _abs(c["source"])
    if not src.is_file():
        return [], f"no source file {c['source']}"
    if CHAIN == "bt":
        r, tiles = blender_shots(src, view["times"], view["camera"], view["size"])
        return tiles, None if r.get("ok") else (r.get("text") or "source render failed")[-500:]
    try:
        fr, meta = CK.aseprite_frames(src, Path(tempfile.mkdtemp(prefix="ase_", dir=TMP)))
        return CK.ase_tiles(fr, [f["duration"] for f in meta["frames"]], view["times"], view["scale"], view["background"]), None
    except Exception as e:  # noqa
        return [], str(e)[:400]


def pair_blocks(view, head, rec, extra_text=None):
    require_current(_link["ex"], rec, log)
    c = _link["cfg"]
    stiles, serr = source_tiles(view)
    try:
        r, page, frames, reloaded = page_look(c["target"], view["times"], view["camera"], view["size"])
    except Exception as e:
        rec.update(ok=False, error=str(e)[:300], n_images=0)
        log(rec)
        raise
    ttiles = CK.target_tiles(frames, view["times"], view["camera"], view["crop"])
    fl = CK.facts(c, _link["ex"], page, [i for i, _ in stiles], [i for _, i in frames], view)
    text = list(head) + ([f"error: source: {serr}"] if serr else [])
    text.append("source row above target row (" + (f"camera {view['camera']}; " if view["camera"] else "") + f"times {view['times']})"
                + ("; page reloaded" if reloaded else ""))
    blocks = [TextContent(type="text", text="\n".join(l for l in text if l))]
    if extra_text:
        blocks.append(TextContent(type="text", text=extra_text))
    if stiles or ttiles:
        blocks.append(_encode(CK.pair_sheet(CHAIN, stiles, ttiles, view["crop"])))
    blocks.append(TextContent(type="text", text="\n".join(fl)))
    rec.update(paired=bool(stiles or ttiles), n_images=int(bool(stiles or ttiles)), frames=len(stiles) + len(ttiles),
               facts_mismatch=sum("MISMATCH" in l for l in fl), view={k: view[k] for k in ("camera", "times", "size", "crop")})
    return blocks


def set_view(**kw):
    _link["view"] = CK.merge_view(_link["view"] or CK.default_view(_link["cfg"], _link["ex"]), **kw)
    return _link["view"]


def finish(rec, t0, blocks):
    rec["secs"] = round(time.time() - t0, 3)
    rec.setdefault("ok", True)
    rec.setdefault("n_images", sum(isinstance(b, ImageContent) for b in blocks))
    log(rec)
    return blocks


def err(rec, t0, msg):
    rec.update(ok=False, error=str(msg)[:300], n_images=0)
    return finish(rec, t0, [TextContent(type="text", text=str(msg))])


# ------------------------------------------------------------------------------------------------ tools
def chain_start(source: str, exporter: str, target: str, asset: str | None = None, from_file: str | None = None):
    """Start the source -> web chain (call this first). `source` = the file you will edit (a .blend or .aseprite in the
    workspace), `exporter` = the export script path (.py for a .blend, run as `blender -b <source> --python <exporter>`;
    .sh for an .aseprite, run as `sh <exporter>`), `target` = the page (e.g. outputs/viewer/index.html), `asset` = the
    exported file the page loads (.glb; or the atlas .png with a same-name .json), `from_file` = copied to `source` if
    the source does not exist yet. Writes a generic exporter and page template where those files do not exist yet
    (never overwrites; the page's EDIT block holds canvas size, background and other page settings), links source ->
    exporter -> page, exports once and returns the source and the page side by side with hand-off facts. From then on
    every source edit through this studio is saved, exported and reloaded by itself."""
    t0 = time.time()
    rec = {"tool": "chain_start", "source": source, "exporter": exporter, "target": target, "asset": asset, "from_file": from_file}
    try:
        lines, cfg = CK.init(WS, source, exporter, target, asset, from_file)
        if cfg["chain"] != CHAIN:
            raise ValueError(f"this studio runs the {'Blender' if CHAIN == 'bt' else 'Aseprite'} chain: source must be a "
                             f"{'.blend' if CHAIN == 'bt' else '.aseprite'} file")
    except ValueError as e:
        return err(rec, t0, e)
    _link.update(cfg=cfg, view=None)
    if CHAIN == "bt" and _abs(cfg["source"]).is_file():
        sf = _bl["session_file"]
        if sf and os.path.abspath(sf) == str(_abs(cfg["source"])):
            blender_req({"cwd": str(WS), "code": None, "link_save": str(_abs(cfg["source"])), "force_save": True})
        r = blender_req({"cwd": str(WS), "open": str(_abs(cfg["source"])), "code": None})
        lines += [n for n in r.get("notes", []) if n]
    srec = sync("chain_start")
    rec["sync"] = srec
    view = set_view()
    lines += [CK.edit_block_hint(cfg), f"linked: every source edit through this studio now saves, runs {cfg['exporter']} and reloads {cfg['target']}"]
    return finish(rec, t0, pair_blocks(view, lines, rec))


def blender(code: str = "", file: str | None = None, look: dict | None = None):
    """Run Python (bpy) in ONE resident Blender session (the scene stays loaded between calls). After chain_start the
    session is on the chain's source: a call whose code changes the scene saves the .blend, re-runs the exporter,
    reloads the page and returns the source and the page side by side with hand-off facts (also when `look` is given).
    look={"times": [seconds, ...], "camera": "<name>", "size": [w, h]} sets the times / camera of that view. `file`
    opens another .blend in the session (not synced). Printed output and errors return as text."""
    t0 = time.time()
    look = _maybe_json(look)
    rec = {"tool": "blender", "code_chars": len(code or ""), "file": file, "look": look is not None,
           "manual_export": bool(MANUAL_EXPORT.search(code or ""))}
    try:
        times = CK.check_times(look.get("times")) if isinstance(look, dict) and look.get("times") is not None else None
        if look is not None and not isinstance(look, dict):
            raise ValueError('look must be {"times": [..], "camera": "<name>", "size": [w, h]}')
    except ValueError as e:
        return err(rec, t0, e)
    if not linked():   # single look
        req = {"cwd": str(WS), "code": code or None}
        if file:
            req["open"] = str(_abs(file))
        r = blender_req(req)
        info = r.get("info") or {}
        lines = r.get("notes", []) + ([r["text"].rstrip()] if r.get("text") else []) + ([] if r.get("ok") else ["[error]"])
        blocks = []
        if r.get("ok") and times is not None:
            rr, tiles = blender_shots(None, times, look.get("camera"), look.get("size"))
            info.update({k: v for k, v in (rr.get("info") or {}).items() if k in ("camera", "resolution")})
            if not rr.get("ok"):
                lines += [(rr.get("text") or "").rstrip(), "[error]"]
            if tiles:
                blocks.append(_encode(single_sheet(tiles)))
        lines.append(json.dumps({k: info.get(k) for k in ("file", "unsaved_changes", "cameras", "camera", "resolution") if k in info}))
        rec.update(ok=bool(r.get("ok")), linked=False)
        return finish(rec, t0, [TextContent(type="text", text="\n".join(l for l in lines if l))] + blocks)
    c = _link["cfg"]
    src = str(_abs(c["source"]))
    req = {"cwd": str(WS), "code": code or None, "fingerprint": True, "link_save": src}
    if file:
        req["open"] = str(_abs(file))
    r = blender_req(req)
    info = r.get("info") or {}
    lines = r.get("notes", []) + ([r["text"].rstrip()] if r.get("text") else []) + ([] if r.get("ok") else ["[error]"])
    on_src = bool(info.get("file")) and os.path.abspath(info["file"]) == src
    rec.update(ok=bool(r.get("ok")), linked=True, changed=bool(info.get("changed")), auto_saved=bool(info.get("auto_saved")), on_source=on_src)
    srec = None
    if info.get("auto_saved"):
        lines.append(f"(saved {c['source']} automatically)")
    if r.get("ok") and info.get("changed") and not on_src:
        lines.append(f"the session file is not the chain's source {c['source']}: not synced (open it with file=\"{c['source']}\")")
    if (r.get("ok") and info.get("changed") and on_src) or need_sync():
        srec = sync("scene changed" if info.get("changed") and on_src else "file changed on disk")
        rec["sync"] = srec
    if isinstance(look, dict):
        set_view(times=times, camera=look.get("camera"), size=_maybe_json(look.get("size")))
    if on_src and (srec is not None or look is not None):
        return finish(rec, t0, pair_blocks(_link["view"], lines, rec))
    if not on_src and look is not None and r.get("ok"):
        rr, tiles = blender_shots(None, _link["view"]["times"], _link["view"]["camera"], _link["view"]["size"])
        blocks = [TextContent(type="text", text="\n".join(l for l in lines if l))]
        if tiles:
            blocks.append(_encode(single_sheet(tiles)))
        return finish(rec, t0, blocks)
    if r.get("ok") and srec is None:
        lines.append("no scene change: nothing re-exported")
    lines.append(json.dumps({k: info.get(k) for k in ("file", "unsaved_changes", "cameras") if k in info}))
    return finish(rec, t0, [TextContent(type="text", text="\n".join(l for l in lines if l))])


def aseprite(file: str | None = None, script: str | None = None, look: dict | None = None):
    """Look at / edit an Aseprite file through Aseprite itself (all visible layers composited). Optional `script` is Lua
    run on the file first (app.activeSprite). After chain_start, `file` defaults to the chain's source: a script that
    changes it is saved automatically, the exporter re-runs, the page reloads, and every call returns the source frames
    and the page side by side with hand-off facts. look={"times": [seconds, ...]} (or {"frames": [1, 3]}), "scale"
    (default 4, nearest neighbour), "background" ("#RRGGBB", default a light checkerboard), "crop" [x, y, w, h] of the
    page canvas. Frame durations return as text."""
    t0 = time.time()
    look = _maybe_json(look) or {}
    rec = {"tool": "aseprite", "file": file, "script_chars": len(script or ""), "look": bool(look),
           "manual_export": bool(MANUAL_EXPORT.search(script or ""))}
    c = _link["cfg"]
    path = _abs(file) if file else (_abs(c["source"]) if c else None)
    if path is None:
        return err(rec, t0, "give file= (an .aseprite in the workspace), or call chain_start first")
    on_src = bool(c) and path == _abs(c["source"])
    out = ""
    if script:
        lua = TMP / f"script_{int(time.time() * 1000)}.lua"
        epi = ""
        if on_src:
            epi = ("\n-- studio: save the chain's source automatically\nlocal __s = app.activeSprite\n"
                   f"if __s and __s.filename == {json.dumps(str(path))} and __s.isModified then __s:saveAs(__s.filename) end\n")
        lua.write_text(script + epi)
        h0 = path.read_bytes() if path.is_file() else None
        p = subprocess.run([CK.aseprite_bin(), "-b", str(path), "--script", str(lua)], cwd=WS, capture_output=True, text=True,
                           timeout=120, stdin=subprocess.DEVNULL)
        out = f"script exit {p.returncode}\n{(p.stdout + p.stderr)[-3000:]}"
        rec["changed"] = path.is_file() and path.read_bytes() != h0
    try:
        frames_arg = _maybe_json(look.get("frames"))
        times = CK.check_times(look.get("times"), cap=16) if look.get("times") is not None else None
        scale = int(look["scale"]) if look.get("scale") is not None else None
        if scale is not None and not 1 <= scale <= 16:
            raise ValueError("scale must be 1-16")
        crop = _maybe_json(look.get("crop"))
        if crop is not None and not (isinstance(crop, list) and len(crop) == 4):
            raise ValueError("crop must be [x, y, w, h] in canvas pixels")
    except ValueError as e:
        return err(rec, t0, e)
    if not path.is_file():
        return err(rec, t0, f"no such file: {file or c['source']}")
    if not on_src:   # single look
        try:
            fr, meta = CK.aseprite_frames(path, Path(tempfile.mkdtemp(prefix="ase_", dir=TMP)))
        except RuntimeError as e:
            return err(rec, t0, e)
        durs = [f["duration"] for f in meta["frames"]]
        if frames_arg:
            times = [(sum(durs[:int(n) - 1]) + durs[int(n) - 1] / 2) / 1000 for n in frames_arg]
        tiles = CK.ase_tiles(fr, durs, times or [0.0], scale or 4, look.get("background"))
        rec.update(linked=False)
        return finish(rec, t0, [TextContent(type="text", text="\n".join([x for x in (out, f"{path.name}: {len(fr)} frames, durations {durs} ms (cycle {sum(durs)} ms)") if x])),
                                _encode(single_sheet(tiles, nearest=True))])
    rec.update(linked=True)
    srec = None
    if rec.get("changed") or need_sync():
        srec = sync("source changed" if rec.get("changed") else "file changed on disk")
        rec["sync"] = srec
    if frames_arg:
        durs = ((_link["ex"] or {}).get("probe") or {}).get("durations") or []
        times = [round((sum(durs[:int(n) - 1]) + durs[int(n) - 1] / 2) / 1000, 3) for n in frames_arg if 1 <= int(n) <= len(durs)] or None
    view = set_view(times=times[:8] if times else None, scale=scale, background=look.get("background"), crop=crop)
    lines = [out] if out else []
    if rec.get("changed"):
        lines.append(f"(saved {c['source']} automatically)")
    return finish(rec, t0, pair_blocks(view, lines, rec))


def web(path: str, look: bool | dict = True, size: list[int] | None = None, wait_for: str | None = None, js: str | None = None):
    """Open a page of the workspace (e.g. "outputs/viewer/index.html") in ONE resident headless Chromium served from the
    workspace root; it reloads when a requested file changes. `js` is evaluated in the page and its value returned;
    look=true returns a screenshot; look={"times": [...], "camera": "<name>", "crop": [x, y, w, h]} calls
    window.renderAt(t, camera) per time -- on the chain's page this returns the source and the page side by side with
    hand-off facts (same as `look`). Console messages and page errors return as text."""
    t0 = time.time()
    look = _maybe_json(look)
    size = _maybe_json(size)
    rec = {"tool": "web", "path": path, "look": bool(look), "timed": isinstance(look, dict)}
    pre = []
    if linked():
        rec["linked"] = True
        if need_sync():
            rec["sync"] = sync("file changed on disk")
            pre.append("chain: source/exporter changed on disk: re-exported")
        require_current(_link["ex"], rec, log)
        if isinstance(look, dict) and look.get("times") is not None and _abs(path) == _abs(_link["cfg"]["target"]):
            try:
                times = CK.check_times(look.get("times"))
            except ValueError as e:
                return err(rec, t0, e)
            view = set_view(times=times, camera=look.get("camera"), size=size, crop=_maybe_json(look.get("crop")))
            return finish(rec, t0, pair_blocks(view, pre, rec))
    try:
        if isinstance(look, dict):
            times = CK.check_times(look.get("times"), cap=16)
            crop = _maybe_json(look.get("crop"))
            r, page, frames, reloaded = page_look(path, times, look.get("camera"), size)
            tiles = CK.target_tiles(frames, times, look.get("camera"), crop)
            txt = {"ok": r.get("ok"), "errors": page["errors"], "canvas": r.get("canvas"), "camera_used": r.get("camera_used"),
                   "page": "reloaded" if reloaded else "kept (no source change)"}
            blocks = [TextContent(type="text", text="\n".join(pre + [json.dumps(txt)]))]
            if tiles:
                blocks.append(_encode(single_sheet(tiles, nearest=bool(crop))))
            rec.update(ok=bool(r.get("ok")), frames=len(tiles))
            return finish(rec, t0, blocks)
        r = web_call({"id": int(t0 * 1000), "path": path, "size": size or [960, 600], "wait_for": wait_for, "js": js,
                      "look": bool(look)})
        txt = {k: r.get(k) for k in ("ok", "errors", "console", "js_result") if r.get(k) not in (None, [], "")}
        txt["page"] = "reloaded" if r.get("reloaded") else "kept (no source change)"
        blocks = [TextContent(type="text", text="\n".join(pre + [json.dumps(txt, ensure_ascii=False)[:6000]]))]
        if r.get("png"):
            blocks.append(_encode(Image.open(r["png"]).convert("RGB")))
        rec.update(ok=bool(r.get("ok")))
        return finish(rec, t0, blocks)
    except Exception as e:
        rec.update(ok=False, error=str(e)[:300], n_images=0, secs=round(time.time() - t0, 3))
        log(rec)
        raise


def look(camera: str | None = None, times: list[float] | None = None, size: list[int] | None = None,
         crop: list[int] | None = None, scale: int | None = None, background: str | None = None):
    """The chain's source and page side by side, now: re-exports first if the source or the exporter changed, reloads
    the page if its files changed, then renders the source (Blender camera / Aseprite frames) and the page's
    window.renderAt(t, camera) at the same times into ONE image (source row above target row) + <= 10 hand-off fact
    lines. camera = a camera / preset name, times = 1-8 seconds, size [w, h] (default the .blend's render size), crop
    [x, y, w, h] of the page canvas, scale / background for sprite frames. Omitted values keep the last view."""
    t0 = time.time()
    rec = {"tool": "look"}
    if not linked():
        return err(rec, t0, "no chain yet: call chain_start(source, exporter, target, asset, from_file) first")
    rec["linked"] = True
    try:
        times = CK.check_times(_maybe_json(times)) if times is not None else None
    except ValueError as e:
        return err(rec, t0, e)
    if need_sync():
        rec["sync"] = sync("file changed on disk")
    view = set_view(camera=camera, times=times, size=_maybe_json(size), crop=_maybe_json(crop), scale=scale, background=background)
    return finish(rec, t0, pair_blocks(view, [], rec))


TOOLS = {"bt": (("chain_start", chain_start), ("blender", blender), ("web", web), ("look", look)),
         "ap": (("chain_start", chain_start), ("aseprite", aseprite), ("web", web), ("look", look))}
for _name, _fn in TOOLS[CHAIN]:
    server.tool(structured_output=False)(_fn)


def _shutdown(*_):
    try:
        if _bl["conn"] is not None:
            _bl["conn"].send({"op": "quit"})
    except Exception:  # noqa
        pass
    browser.close()
    for p in (_bl["proc"],):
        if p is not None and p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=5)
            except Exception:  # noqa
                p.kill()


atexit.register(_shutdown)
signal.signal(signal.SIGTERM, lambda *a: (_shutdown(), os._exit(0)))

if __name__ == "__main__":
    try:
        server.run()
    finally:
        _shutdown()
