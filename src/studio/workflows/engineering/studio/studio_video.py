# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Video Studio (w10 family: Blender Cycles -> FFmpeg). One stdio MCP server "studio" per run, host side.
usage: python3 studio_video.py <workspace> <log.jsonl> (put Blender and FFmpeg on PATH)
Tools
  chain_start(build)  link your build script, run it on the host (Cycles render + FFmpeg encode, however your script
                      chains them) and wait for it, then return QC of the delivered video: one contact sheet + fact lines
  look(media, times)  QC of the delivered video now; re-runs the linked build first if inputs or scripts changed
  blender(code, blend) run bpy code in background Blender on a .blend (or factory scene); printed output returns; if a
                      chain file changed during the call, the build re-runs and the QC comes back too
QC = vidqc.py from the native video-delivery skill (identical measurements: ffprobe facts, BT.709/tv decode, chart
Delta E, cue table, audio offset/drift, cuts and flash frames, contact sheet)."""
import os
import sys
import tempfile
import time
from pathlib import Path

from mcp.server.fastmcp import FastMCP

HERE = Path(__file__).resolve().parent
PACK = HERE.parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(PACK / "skills/native/video-delivery/scripts"))
import studiokit as SK  # noqa: E402
import vidqc as Q  # noqa: E402

WS = Path(sys.argv[1]).resolve()
LOG = Path(sys.argv[2])
BUILD_TIMEOUT = int(os.environ.get("STUDIO_BUILD_TIMEOUT", "3000"))
CALL_TIMEOUT = int(os.environ.get("STUDIO_CALL_TIMEOUT", "900"))
TMP = Path(tempfile.mkdtemp(prefix="studio_video_", dir=os.environ.get("TMPDIR")))
chain = SK.Chain(WS, LOG)
server = FastMCP("studio")
MEDIA = (".mp4", ".mov", ".mkv", ".m4v")


def deliverables():
    out = WS / "outputs"
    if not out.is_dir():
        return []
    vids = [p for p in out.iterdir() if p.is_file() and p.suffix.lower() in MEDIA and not p.name.startswith("_")]
    return sorted(vids, key=lambda p: p.stat().st_mtime, reverse=True)


def references():
    i = WS / "inputs"
    chart = i / "chart.json"
    srts = sorted(i.glob("*.srt"))
    ref = None
    for name in ("narration.wav", "music.wav", "master_v1.mp4", "master_v1.mov"):
        if (i / name).is_file():
            ref = i / name
            break
    return (chart if chart.is_file() else None), (srts[0] if srts else None), ref


def qc_blocks(head, rec, media=None, times=None):
    vids = deliverables()
    if media:
        try:
            m = WS / chain.rel(media)
        except ValueError as e:
            return [SK.text(head + [str(e)])]
    else:
        m = vids[0] if vids else None
    if m is None or not m.is_file():
        rec["qc"] = "no_media"
        return [SK.text(head + ["no delivered video in outputs/ yet (looked for " + ", ".join(MEDIA) + ")"])]
    chart, srt, ref = references()
    sheet = TMP / f"sheet_{int(time.time() * 1000)}.png"
    try:
        r = Q.qc(m, chart, srt, ref, times.split(",") if times else None, sheet)
    except Exception as ex:  # noqa: BLE001
        rec["qc"] = "error"
        return [SK.text(head + [f"QC of {m.relative_to(WS)} failed: {str(ex)[-500:]}"])]
    rec.update(qc="ok", media=str(m.relative_to(WS)))
    lines = head + [f"QC of {m.relative_to(WS)}" + (f" (other videos: {[v.name for v in vids if v != m][:3]})"
                                                      if len(vids) > 1 else "")] + Q.summary_lines(r)[:-1]
    blocks = [SK.text(lines)]
    if r.get("sheet"):
        blocks.append(SK.image(r["sheet"]))
        rec["n_images"] = 1
    return blocks


def finish(rec, t0, blocks):
    rec["secs"] = round(time.time() - t0, 2)
    rec.setdefault("n_images", 0)
    chain.log(rec)
    return blocks


def chain_start(build: str = "outputs/make.sh"):
    """Link your build script (run on the host as `bash <build>` from the workspace root), run it now and wait until
    the whole Blender -> FFmpeg chain has finished, then return the QC of the delivered video in outputs/: one
    contact sheet (frames decoded as BT.709 tv range, with frame/time labels) and fact lines (stream facts, colour
    tags, counted frames, audio, cue table, cuts / flash frames, chart Delta E if inputs/chart.json exists, audio
    offset against the input narration / music / previous master). Afterwards any change to inputs/ or to a script
    under outputs/ re-runs the build at the next studio call. Does not write any script for you."""
    t0 = time.time()
    rec = {"tool": "chain_start", "build": build}
    try:
        b = chain.rel(build)
    except ValueError as e:
        return finish(rec, t0, [SK.text([str(e)])])
    if not (WS / b).is_file():
        rec["error"] = "missing build"
        return finish(rec, t0, [SK.text([f"{b} does not exist yet: write your build script first, then link it"])])
    chain.build = b
    res = chain.run_build(BUILD_TIMEOUT)
    rec["build_rc"], rec["build_secs"] = res["rc"], res["secs"]
    head = chain.build_lines(res, "chain_start") + [f"linked: changes to inputs/ or scripts under outputs/ re-run "
                                                   f"`bash {b}` at the next studio call"]
    return finish(rec, t0, qc_blocks(head, rec))


def look(media: str | None = None, times: str | None = None):
    """QC of the delivered video now (default: newest video in outputs/; or media="outputs/x.mp4"). times =
    comma-separated seconds to show on the contact sheet, e.g. "0.5,1.96,2.0,7.4" (default: first/last frame, both
    sides of every detected cut, evenly spaced frames). If inputs or scripts changed since the last build, the linked
    build re-runs first (host waits)."""
    t0 = time.time()
    rec = {"tool": "look", "media": media, "times": times}
    head = []
    if chain.stale(preview=True):
        res = chain.run_build(BUILD_TIMEOUT)
        rec["build_rc"], rec["build_secs"] = res["rc"], res["secs"]
        head = chain.build_lines(res, "files changed")
    return finish(rec, t0, qc_blocks(head, rec, media, times))


def blender(code: str, blend: str | None = None):
    """Run bpy Python in background Blender 4.5 with `blend` opened (a workspace path such as inputs/product.blend;
    default: factory scene) and return what it prints (errors included). Use it to inspect scenes, cameras, markers,
    animation, render settings, or to render test frames. Files you save are real files. If a chain file changed by
    the end of the call, the linked build re-runs and the QC comes back."""
    t0 = time.time()
    rec = {"tool": "blender", "blend": blend, "code_chars": len(code or "")}
    cmd = ["blender", "-b"]
    if blend:
        try:
            cmd.append(str(WS / chain.rel(blend)))
        except ValueError as e:
            return finish(rec, t0, [SK.text([str(e)])])
    else:
        cmd.append("--factory-startup")
    script = TMP / f"call_{int(time.time() * 1000)}.py"
    script.write_text(code or "")
    cmd += ["--python-exit-code", "1", "--python", str(script)]
    rc, lines = SK.run_engine(cmd, WS, CALL_TIMEOUT)
    lines = [ln for ln in lines if not ln.startswith(("Blender 4.", "Read blend:", "Blender quit"))]
    rec["rc"] = rc
    out = lines[-120:] + ([f"[blender exit code {rc}]"] if rc else [])
    if chain.stale():
        res = chain.run_build(BUILD_TIMEOUT)
        rec["build_rc"], rec["build_secs"] = res["rc"], res["secs"]
        return finish(rec, t0, [SK.text(out)] + qc_blocks(chain.build_lines(res, "files changed"), rec))
    return finish(rec, t0, [SK.text(out)])


if sys.argv[3:] in (["--film"], ["--render"]):
    import film
    import json
    from base64 import b64encode
    from mcp.types import ImageContent

    project = film.Film()

    def picture(data):
        return ImageContent(type="image", mimeType="image/png", data=b64encode(data).decode())

    def preview():
        """Sample up to eight source frames from inputs/timeline.json and outputs/scene.mjs. No audio needed."""
        t0 = time.time()
        try:
            png, ids = film.preview()
        except Exception as exc:
            chain.log(dict(tool="preview", error=str(exc)))
            raise
        return finish(dict(tool="preview", n_images=1), t0,
                      [SK.text([f"Preview frames {ids}"]), picture(png)])

    def deliver(gain_db: float | None = None, fresh: bool = False):
        """Build and verify outputs/film/final.mp4 with outputs/score.py. Set absolute gain_db to save a mix
        change in this call. Reuse matching verified picture automatically. fresh forces a new render."""
        t0 = time.time()
        try:
            r, sheet = project.deliver(gain_db, fresh)
        except Exception as exc:
            chain.log(dict(tool="deliver", stale=True, error=str(exc)))
            raise ValueError(f"STALE: {exc}") from exc
        blocks = [SK.text([f"{r['mode']} | outputs/film/final.mp4 | {r['frames']} frames, "
                           f"{r['samples']} stereo samples, {r['gain_db']:g} dB, "
                           f"peak {r['peak']:.4f}, RMS {r['rms']:.4f}",
                           f"verified video {r['video_sha256'][:16]} | outputs/film/receipt.json",
                           *r['warnings']])]
        if r["mode"] == "full" or r["warnings"]:
            blocks.append(picture(sheet))
        return finish(dict(tool="deliver", n_images=len(blocks)-1, **r), t0, blocks)

    if sys.argv[3] == "--render":
        result, _ = project.deliver(fresh=True)
        print(json.dumps(result))
        sys.exit(0)
    tools = (preview, deliver)
else:
    tools = (chain_start, look, blender)

for _fn in tools:
    server.tool(structured_output=False)(_fn)

if __name__ == "__main__":
    server.run("stdio")
