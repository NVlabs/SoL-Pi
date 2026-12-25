# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Aseprite and web preview server with chain_start, aseprite, web and look tools.

The base chain_start can copy an existing source. It links the files and runs the
project exporter without generating an exporter or a page. Aseprite runs per call.
A resident Chromium instance loads the workspace over loopback. The preview reports
a missing page or load failure alongside the export facts.

Usage: python3 service.py <workspace> <log.jsonl> or python3 service.py --schema.
Set ASEPRITE, STUDIO_CHROMIUM, NODE_PATH and TMPDIR as needed."""
import atexit
import base64
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ImageContent, TextContent
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "kit"))
import chainkit as CK  # noqa: E402

SCHEMA_MODE = "--schema" in sys.argv
WS = Path(sys.argv[1]).resolve() if not SCHEMA_MODE else Path(tempfile.gettempdir())
LOG = Path(sys.argv[2]) if not SCHEMA_MODE else Path(os.devnull)
CHAIN = "ap"
TMP = Path(tempfile.mkdtemp(prefix="studio_", dir=os.environ.get("TMPDIR"))) if not SCHEMA_MODE else None
server = FastMCP("studio")
_web = {"load_errors": []}
_link = {"cfg": None, "src_m": None, "exp_m": None, "ex": None, "view": None, "n_sync": 0}
MANUAL_EXPORT = re.compile(r"ExportSpriteSheet|--sheet\b")


def log(rec):
    if SCHEMA_MODE:
        return
    rec.setdefault("utc", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    with LOG.open("a") as f:
        f.write(json.dumps(rec) + "\n")


class BrowserWorker:
    """Resident headless Chromium (one Node process running browser_worker.cjs; JSON line per request / reply)."""

    def __init__(self, ws, tmp, logdir):
        self.ws, self.tmp, self.logdir, self.proc = ws, tmp, Path(logdir), None

    def _start(self):
        self.logdir.mkdir(parents=True, exist_ok=True)
        err = (self.logdir / "browser_worker.log").open("a")
        self.proc = subprocess.Popen([shutil.which("node") or "node", str(HERE / "browser_worker.cjs"), str(self.ws), str(self.tmp)],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True, cwd=self.ws)

    def call(self, req):
        for attempt in (0, 1):
            if self.proc is None or self.proc.poll() is not None:
                self._start()
            try:
                self.proc.stdin.write(json.dumps(req) + "\n")
                self.proc.stdin.flush()
                line = self.proc.stdout.readline()
                if line:
                    return json.loads(line)
            except (BrokenPipeError, OSError, json.JSONDecodeError):
                pass
            self.close()
        return {"ok": False, "reloaded": True, "errors": ["browser worker failed twice (see browser_worker.log)"]}

    def close(self):
        p, self.proc = self.proc, None
        if p is not None and p.poll() is None:
            try:
                p.stdin.close()
                p.wait(timeout=10)
            except Exception:  # noqa
                p.kill()


browser = BrowserWorker(WS, TMP, LOG.parent) if not SCHEMA_MODE else None


def require_current(ex, rec, _log):
    """Local stand-in for the supplied build_status.require_current: record whether the last export is current/ok."""
    rec["export_ok"] = bool(ex and ex.get("ok"))
    rec["export_secs"] = (ex or {}).get("secs")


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


def init(root, source, exporter, target, asset=None, from_file=None):
    """chain_start's set-up WITHOUT templates: same validation and paths as chainkit.init, copies from_file -> source,
    writes nothing else. -> (lines, cfg)."""
    root = Path(root).resolve()
    if CK.chain_of(source) != "ap":
        raise ValueError("this studio runs the Aseprite chain: source must be an .aseprite file")
    S, E, T = _abs(source), _abs(exporter), _abs(target)
    if E.suffix.lower() != ".sh":
        raise ValueError(f"exporter for an .aseprite source must be a .sh script: {exporter}")
    if T.suffix.lower() not in (".html", ".htm"):
        raise ValueError(f"target must be the page's .html file: {target}")
    A = _abs(asset) if asset else T.parent / (S.stem + ".png")
    if A.suffix.lower() != ".png":
        raise ValueError(f"asset for this chain must be a .png file (with a same-name .json): {asset}")
    for p in (S, E, T, A):
        if not p.is_relative_to(root):
            raise ValueError(f"paths must be inside the workspace: {p}")
    lines = []
    if not S.exists():
        if from_file:
            F = _abs(from_file)
            if not F.is_file() or not F.is_relative_to(root):
                raise ValueError(f"from_file not found in the workspace: {from_file}")
            S.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(F, S)
            lines.append(f"copied {CK._rel(root, F)} -> {CK._rel(root, S)}")
        else:
            lines.append(f"source {CK._rel(root, S)} does not exist yet (create it before exporting)")
    elif from_file:
        lines.append(f"kept existing {CK._rel(root, S)} (from_file not copied)")
    for p, what in ((E, "export script"), (T, "page")):
        if not p.exists():
            lines.append(f"no {what} at {CK._rel(root, p)} yet: this studio writes none; create it, the next studio call picks it up")
    cfg = {"chain": "ap", "source": CK._rel(root, S), "exporter": CK._rel(root, E), "target": CK._rel(root, T), "asset": CK._rel(root, A)}
    lines.insert(0, f"chain ap: {cfg['source']} -> {cfg['exporter']} -> {cfg['asset']} (+ .json) -> {cfg['target']}")
    return lines, cfg


def single_sheet(tiles, nearest=False):
    s = CK.sheet_scale([i for i, _ in tiles])
    imgs = CK.scaled([i for i, _ in tiles], s, nearest)
    cols, rows = CK.grid_dims(len(imgs))
    rws = [list(zip(imgs, [l for _, l in tiles]))[r * cols:(r + 1) * cols] for r in range(rows)]
    return CK.compose(rws, cols)


# ------------------------------------------------------------------------------------------------ resident Chromium
def web_call(req):
    page = (WS / req["path"]).resolve()
    if not page.is_relative_to(WS):
        raise ValueError("page must be inside the workspace")
    req["path"] = page.relative_to(WS).as_posix()
    req.setdefault("timeout_s", 20)
    r = browser.call(req)
    if r.get("reloaded"):
        _web["load_errors"] = list(r.get("errors") or []) + [c for c in (r.get("console") or []) if c.startswith("error")]
    if not r.get("ok"):
        raise RuntimeError(" | ".join(r.get("errors") or ["page failed"]))
    return r


def page_look(path, times, camera, size, force_reload=False):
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
    try:
        fr, meta = CK.aseprite_frames(src, Path(tempfile.mkdtemp(prefix="ase_", dir=TMP)))
        return CK.ase_tiles(fr, [f["duration"] for f in meta["frames"]], view["times"], view["scale"], view["background"]), None
    except Exception as e:  # noqa
        return [], str(e)[:400]


def pair_blocks(view, head, rec, extra_text=None):
    require_current(_link["ex"], rec, log)
    c = _link["cfg"]
    stiles, serr = source_tiles(view)
    reloaded, frames = False, []
    if not _abs(c["target"]).is_file():
        page = None
        head = list(head) + [f"page {c['target']} does not exist yet"]
    else:
        try:
            r, page, frames, reloaded = page_look(c["target"], view["times"], view["camera"], view["size"])
        except Exception as e:  # noqa
            page = CK.page_info(False, None, None, [str(e)[:400]], None)
    ttiles = CK.target_tiles(frames, view["times"], view["camera"], view["crop"])
    fl = CK.facts(c, _link["ex"], page, [i for i, _ in stiles], [i for _, i in frames], view)
    text = list(head) + ([f"error: source: {serr}"] if serr else [])
    text.append("source row above target row (" + f"times {view['times']})" + ("; page reloaded" if reloaded else ""))
    blocks = [TextContent(type="text", text="\n".join(l for l in text if l))]
    if extra_text:
        blocks.append(TextContent(type="text", text=extra_text))
    if stiles or ttiles:
        blocks.append(_encode(CK.pair_sheet(CHAIN, stiles, ttiles, view["crop"])))
    blocks.append(TextContent(type="text", text="\n".join(fl)))
    rec.update(paired=bool(stiles or ttiles), n_images=int(bool(stiles or ttiles)), frames=len(stiles) + len(ttiles),
               facts_mismatch=sum("MISMATCH" in l for l in fl), page_ok=bool(page and page.get("ok")),
               view={k: view[k] for k in ("camera", "times", "size", "crop")})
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
    """Start the Aseprite -> web chain (call this first). `source` = the .aseprite file you will edit (in the workspace),
    `exporter` = your export shell script (run as `sh <exporter>` from the workspace root), `target` = the game page
    (e.g. outputs/game/index.html), `asset` = the atlas .png the page loads (with a same-name .json; default
    <page folder>/<source name>.png), `from_file` = copied to `source` if the source does not exist yet. Writes no
    export script and no page: create those yourself (before or after this call). Links source -> exporter -> page,
    exports once and returns the source frames and the page side by side with hand-off facts. From then on every
    source edit through this studio is saved, exported and reloaded by itself; files edited on disk sync at the next
    studio call."""
    t0 = time.time()
    rec = {"tool": "chain_start", "source": source, "exporter": exporter, "target": target, "asset": asset, "from_file": from_file}
    try:
        lines, cfg = init(WS, source, exporter, target, asset, from_file)
    except ValueError as e:
        return err(rec, t0, e)
    _link.update(cfg=cfg, view=None)
    rec["sync"] = sync("chain_start")
    view = set_view()
    lines += [f"linked: every source edit through this studio now saves, runs {cfg['exporter']} and reloads {cfg['target']}"]
    return finish(rec, t0, pair_blocks(view, lines, rec))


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
    if not path.is_relative_to(WS):
        return err(rec, t0, "file must be inside the workspace")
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
        try:
            p = subprocess.run([CK.aseprite_bin(), "-b", str(path), "--script", str(lua)], cwd=WS, capture_output=True, text=True,
                               timeout=120, stdin=subprocess.DEVNULL)
            out = f"script exit {p.returncode}\n{(p.stdout + p.stderr)[-3000:]}"
        except subprocess.TimeoutExpired:
            out = "script timed out after 120 s"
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
    if not on_src:
        try:
            fr, meta = CK.aseprite_frames(path, Path(tempfile.mkdtemp(prefix="ase_", dir=TMP)))
        except RuntimeError as e:
            return err(rec, t0, e)
        durs = [f["duration"] for f in meta["frames"]]
        if frames_arg:
            times = [(sum(durs[:int(n) - 1]) + durs[int(n) - 1] / 2) / 1000 for n in frames_arg if 1 <= int(n) <= len(durs)]
        tiles = CK.ase_tiles(fr, durs, times or [0.0], scale or 4, look.get("background"))
        rec.update(linked=False)
        return finish(rec, t0, [TextContent(type="text", text="\n".join([x for x in (out, f"{path.name}: {len(fr)} frames, durations {durs} ms (cycle {sum(durs)} ms)") if x])),
                                _encode(single_sheet(tiles, nearest=True))])
    rec.update(linked=True)
    if rec.get("changed") or need_sync():
        rec["sync"] = sync("source changed" if rec.get("changed") else "file changed on disk")
    if frames_arg:
        durs = ((_link["ex"] or {}).get("probe") or {}).get("durations") or []
        times = [round((sum(durs[:int(n) - 1]) + durs[int(n) - 1] / 2) / 1000, 3) for n in frames_arg if 1 <= int(n) <= len(durs)] or None
    view = set_view(times=times[:8] if times else None, scale=scale, background=look.get("background"), crop=crop)
    lines = [out] if out else []
    if rec.get("changed"):
        lines.append(f"(saved {c['source']} automatically)")
    return finish(rec, t0, pair_blocks(view, lines, rec))


def web(path: str, look: bool | dict = True, size: list[int] | None = None, wait_for: str | None = None, js: str | None = None):
    """Open a page of the workspace (e.g. "outputs/game/index.html") in ONE resident headless Chromium served from the
    workspace root; it reloads when a requested file changes. `js` is evaluated in the page and its value returned;
    look=true returns a screenshot; look={"times": [...], "crop": [x, y, w, h]} calls window.renderAt(t) per time --
    on the chain's page this returns the source and the page side by side with hand-off facts (same as `look`).
    Console messages and page errors return as text."""
    t0 = time.time()
    look = _maybe_json(look)
    size = _maybe_json(size)
    rec = {"tool": "web", "path": path, "look": bool(look), "timed": isinstance(look, dict), "js_chars": len(js or "")}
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
            txt = {"ok": r.get("ok"), "errors": page["errors"], "canvas": r.get("canvas"),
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


def look(times: list[float] | None = None, size: list[int] | None = None, crop: list[int] | None = None,
         scale: int | None = None, background: str | None = None):
    """The chain's source and page side by side, now: re-exports first if the source or the exporter changed, reloads
    the page if its files changed, then renders the Aseprite frames and the page's window.renderAt(t) at the same times
    into ONE image (source row above target row) + <= 10 hand-off fact lines. times = 1-8 seconds, size [w, h] of the
    browser viewport, crop [x, y, w, h] of the page canvas, scale / background for sprite frames. Omitted values keep
    the last view."""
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
    view = set_view(times=times, size=_maybe_json(size), crop=_maybe_json(crop), scale=scale, background=background)
    return finish(rec, t0, pair_blocks(view, [], rec))


for _name, _fn in (("chain_start", chain_start), ("aseprite", aseprite), ("web", web), ("look", look)):
    server.tool(structured_output=False)(_fn)


def _shutdown(*_):
    if browser is not None:
        browser.close()


atexit.register(_shutdown)
signal.signal(signal.SIGTERM, lambda *a: (_shutdown(), os._exit(0)))

if __name__ == "__main__":
    if SCHEMA_MODE:
        import asyncio
        print(json.dumps({"tools": [t.model_dump(mode="json", exclude_none=True) for t in asyncio.run(server.list_tools())]}))
        sys.exit(0)
    try:
        server.run()
    finally:
        _shutdown()
