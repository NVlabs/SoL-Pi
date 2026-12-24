# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Shared renderer for the W10 code profile and its clean, non-MCP rebuild."""
import fcntl
import hashlib
import json
import math
import os
import runpy
import shutil
import subprocess as sp
import sys
import tempfile
import time
from fractions import Fraction
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "skills/native/video-delivery/scripts"))
import vidqc as qc  # noqa: E402

BROWSER = HERE / "film_browser.cjs"
NODE = os.environ.get("NODE", "node")
TIMELINE = Path("inputs/timeline.json")
LEVEL = Path("inputs/level.json")
SCENE = Path("outputs/scene.mjs")
SCORE = Path("outputs/score.py")
OUT = Path("outputs/film")
SILENT = OUT / "silent.mp4"
FINAL = OUT / "final.mp4"
RECEIPT = OUT / "receipt.json"


def sha(file):
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read_spec():
    cfg = json.loads(TIMELINE.read_text())
    for name in ("width", "height", "frames", "fps", "rate"):
        if type(cfg.get(name)) is not int or cfg[name] <= 0:
            raise ValueError(f"{TIMELINE}: {name} must be a positive integer")
    if cfg["width"] % 2 or cfg["height"] % 2:
        raise ValueError("Use even dimensions for H.264 4:2:0")
    if cfg["rate"] not in (44100, 48000) or cfg["frames"] * cfg["rate"] % cfg["fps"]:
        raise ValueError("Use 44100 or 48000 Hz and a duration with an integral sample count")
    return cfg


def samples(cfg):
    return cfg["frames"] * cfg["rate"] // cfg["fps"]


def command(args, **kw):
    p = sp.run(args, stderr=sp.PIPE, **kw)
    if p.returncode:
        raise ValueError(f"{Path(args[0]).name} failed: {p.stderr.decode(errors='replace')[-1200:]}")
    return p.stdout


def picture_key():
    # Inputs covered by the closed module graph served in film_browser.cjs.
    identity = command([NODE, BROWSER, "identity"], stdout=sp.PIPE).strip()
    h = hashlib.sha256(identity)
    for path in (SCENE, TIMELINE, BROWSER, Path(__file__), Path(shutil.which(qc.FFMPEG) or qc.FFMPEG)):
        h.update(sha(path).encode())
    return h.hexdigest()


def render_picture(cfg, silent, tmp):
    # Keep diagnostics off the image pipe and drain them even if FFmpeg fails.
    with (tmp / "browser.log").open("w+b") as log:
        with sp.Popen([NODE, BROWSER, "render"], stdout=sp.PIPE, stderr=log) as p:
            try:
                command([qc.FFMPEG, "-nostdin", "-v", "error", "-f", "image2pipe", "-framerate",
                         str(cfg["fps"]), "-vcodec", "png", "-i", "-", "-an", "-vf",
                         "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264",
                         "-crf", "17", "-preset", "veryfast", "-colorspace", "bt709", "-color_range", "tv",
                         "-color_primaries", "bt709", "-color_trc", "bt709", silent], stdin=p.stdout)
                p.wait()
            finally:
                p.stdout.close()
                if p.poll() is None:
                    p.kill()
                    p.wait()
                if p.returncode:
                    log.seek(0)
                    raise ValueError("Scene failed: " + log.read().decode(errors="replace")[-1000:])


def make_score(raw, db):
    cfg = read_spec()
    t = np.arange(samples(cfg), dtype=np.float64) / cfg["rate"]
    a = np.asarray(runpy.run_path(str(SCORE))["score"](t, cfg), dtype=np.float64)
    if a.shape != (len(t), 2) or not np.isfinite(a).all():
        raise ValueError(f"score(t, cfg) must return {len(t)} rows of two finite samples")
    a = a * (10 ** (db / 20))
    if np.abs(a).max() > 1:
        raise ValueError("PCM clipping after level adjustment. Reduce the score or level.")
    a.astype("<f4").tofile(raw)


def render_mix(cfg, db, silent, tmp):
    raw = tmp / "stereo.f32"
    command([sys.executable, "-I", "-B", __file__, str(raw), str(db)], stdout=sp.DEVNULL)
    command([qc.FFMPEG, "-nostdin", "-v", "error", "-i", silent, "-f", "f32le", "-ar", str(cfg["rate"]),
             "-ac", "2", "-i", raw, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac",
             # Express edit-list durations on the audio grid, including fractional milliseconds.
             "-b:a", "256k", "-movie_timescale", str(cfg["rate"]), "-movflags", "+faststart", tmp / FINAL.name])


def video_digest(path, cfg):
    # Packet data AND presentation timestamps. Avoid hashing container metadata.
    data = json.loads(command([qc.FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_packets",
                               "-show_streams", "-show_data_hash", "sha256", "-show_entries",
                               "stream=time_base,extradata_hash:packet=pts,duration,data_hash", "-of", "json", path],
                              stdout=sp.PIPE))
    stream, = data["streams"]
    tick = Fraction(stream["time_base"])
    packets = data["packets"]
    period = Fraction(1, cfg["fps"])
    if (len(packets) != cfg["frames"] or
            any(p["pts"] * tick != i * period or p["duration"] * tick != period
                for i, p in enumerate(sorted(packets, key=lambda p: p["pts"])))):
        raise ValueError("Unexpected video frame count or timestamps")
    h = hashlib.sha256(stream["extradata_hash"].encode())
    for p in packets:
        h.update(f'{p["pts"] * tick}:{p["data_hash"]}'.encode())
    return h.hexdigest()


def frame_ids(cfg):
    return np.unique(np.linspace(0, cfg["frames"] - 1, 8).round().astype(int)).tolist()


def verify(cfg, final, silent, sheet):
    v, a = qc.probe(final)["streams"]
    if (v["codec_name"], v["pix_fmt"], v["width"], v["height"], qc.rate(v["avg_frame_rate"]),
        v.get("color_space"), v.get("color_range")) != (
            "h264", "yuv420p", cfg["width"], cfg["height"], cfg["fps"], "bt709", "tv"):
        raise ValueError("Wrong delivered picture format")
    if (a["codec_name"], a["channels"], int(a["sample_rate"])) != ("aac", 2, cfg["rate"]):
        raise ValueError("Expected AAC stereo at the requested rate")
    if a["duration_ts"] * Fraction(a["time_base"]) * cfg["rate"] != samples(cfg):
        raise ValueError("Audio duration does not match timeline")
    digest = video_digest(final, cfg)
    if len(qc.probe(silent)["streams"]) != 1 or video_digest(silent, cfg) != digest:
        raise ValueError("Mux changed the encoded picture")
    # Decode the whole film at sheet size. Full HD frame stacks can exceed 8 GiB.
    size = (320, max(1, round(320 * cfg["height"] / cfg["width"])))
    frames = qc.decode_frames(final, size=size)
    audio = qc.decode_audio(final, sr=cfg["rate"], mono=False).reshape(-1, 2)[:samples(cfg)]
    if len(frames) != cfg["frames"] or len(audio) != samples(cfg) or not np.isfinite(audio).all():
        raise ValueError("Incomplete or invalid decode")
    peak = float(np.abs(audio).max())
    rms = float(np.sqrt(np.mean(np.square(audio, dtype=np.float64))))
    warnings = []
    if rms < 1e-5:
        warnings.append("near silent")
    if peak > 1:
        warnings.append("decoded peak above full scale")
    if len(frames) > 1 and all(np.array_equal(frame, frames[0]) for frame in frames[1:]):
        warnings.append("static picture")
    qc.contact_sheet(frames, frame_ids(cfg), cfg["fps"], sheet, title="Delivery / decoded H.264")
    return dict(video_sha256=digest, samples=len(audio), frames=len(frames), peak=peak, rms=rms, warnings=warnings)


def preview():
    cfg = read_spec()
    ids = frame_ids(cfg)
    with tempfile.TemporaryDirectory() as d:
        key = picture_key()
        command([NODE, BROWSER, "preview", d, json.dumps(ids)], stdout=sp.DEVNULL)
        if key != picture_key():
            raise ValueError("Picture changed during preview")
        frames = []
        for i in ids:
            with Image.open(Path(d) / f"{i}.png") as im:
                frames.append(np.asarray(im.convert("RGB")))
        sheet = Path(d) / "preview.png"
        qc.contact_sheet(np.stack(frames), range(len(ids)), cfg["fps"], sheet,
                         title="Preview / source frames", source_ids=ids)
        return sheet.read_bytes(), ids


class Film:
    """Trust only a receipt held by this live worker. Rebuild from sources on restart."""

    def __init__(self):
        self.last = None

    def deliver(self, gain_db=None, fresh=False):
        with TIMELINE.open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            previous, self.last = self.last, None
            report, sheet = self._build(gain_db, None if fresh else previous)
            self.last = report
            return report, sheet

    def _build(self, gain_db, previous):
        t0 = time.monotonic()
        for folder in (TIMELINE.parent, SCORE.parent, OUT):
            if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
                raise ValueError(f"Expected project directory at {folder}")
        for p in (TIMELINE, LEVEL, SCORE, SCENE, SILENT, FINAL, RECEIPT):
            if p.is_symlink():
                raise ValueError(f"Refusing symlink at {p}")
        if not RECEIPT.exists() and (SILENT.exists() or FINAL.exists()):
            raise ValueError("Reserved film outputs already exist without a Studio receipt")
        cfg = read_spec()
        old_level = LEVEL.read_bytes() if LEVEL.exists() else None
        db = gain_db if gain_db is not None else (json.loads(old_level) if old_level is not None else 0)
        if type(db) not in (float, int) or not math.isfinite(db):
            raise ValueError("Expected a finite absolute level in dB")
        key, score = picture_key(), sha(SCORE)
        reuse = bool(previous and previous["picture_key"] == key and SILENT.is_file()
                     and sha(SILENT) == previous["silent_sha256"])
        OUT.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=OUT) as d:
            tmp = Path(d)
            silent = SILENT if reuse else tmp / SILENT.name
            if not reuse:
                render_picture(cfg, silent, tmp)
            render_mix(cfg, db, silent, tmp)
            master = tmp / FINAL.name
            sheet = tmp / "sheet.png"
            result = verify(cfg, master, silent, sheet)
            silent_sha = sha(silent)
            if reuse and (previous["video_sha256"] != result["video_sha256"]
                          or previous["silent_sha256"] != silent_sha):
                raise ValueError("Picture changed during reuse")
            if (key != picture_key() or score != sha(SCORE) or
                    old_level != (LEVEL.read_bytes() if LEVEL.exists() else None)):
                raise ValueError("Inputs changed during build, retry with stable sources")
            result.update(mode="audio" if reuse else "full", gain_db=db, picture_key=key,
                          score_sha256=score, silent_sha256=silent_sha, final_sha256=sha(master),
                          seconds=round(time.monotonic() - t0, 3))
            receipt = tmp / RECEIPT.name
            receipt.write_text(json.dumps(result, indent=2) + "\n")
            if gain_db is not None:
                level = tmp / LEVEL.name
                level.write_text(json.dumps(db) + "\n")
                level.replace(LEVEL)
            if not reuse:
                silent.replace(SILENT)
            master.replace(FINAL)
            receipt.replace(RECEIPT)
            return result, sheet.read_bytes()


if __name__ == "__main__":
    make_score(Path(sys.argv[1]), float(sys.argv[2]))
