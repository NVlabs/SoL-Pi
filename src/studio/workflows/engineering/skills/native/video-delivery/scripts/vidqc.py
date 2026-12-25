#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""vidqc - delivery QC for a rendered video master (native kit; the Studio uses this very module).

Measurements only, no pass/fail opinions:
  * ffprobe stream facts (codec, profile, pix_fmt, colour tags, rates, counted frames, durations)
  * frames decoded the way a BT.709 / tv-range player decodes them (explicit matrix + range, not file tags)
  * colour-chart Delta E 2000 against a chart description (chart.json)
  * soft-subtitle cue table read back from the container
  * audio offset / correlation against a reference WAV (whole file and per-window drift)
  * hard-cut and flash-frame detection from per-frame luma
  * contact sheet PNG with time / frame labels

usage: vidqc.py MEDIA [--chart inputs/chart.json] [--srt inputs/subtitles.srt] [--ref-audio WAV]
                      [--times 0.5,2.1] [--sheet qc.png] [--json qc.json] [--matrix bt709] [--range tv]
"""
import argparse
import json
import math
import os
import shutil
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import numpy as np

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"


# ----------------------------------------------------------------------------------------------------------- process
def run(cmd, timeout=1800):
    p = subprocess.run([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(f"{os.path.basename(str(cmd[0]))} rc={p.returncode}: "
                           f"{p.stderr.decode(errors='replace')[-800:]}")
    return p.stdout


# ------------------------------------------------------------------------------------------------------------ probe
def probe(path):
    return json.loads(run([FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", path]))


def rate(s):
    try:
        f = Fraction(s)
        return f if f > 0 else None
    except (ValueError, ZeroDivisionError, TypeError):
        return None


def count_frames(path):
    j = json.loads(run([FFPROBE, "-v", "error", "-count_frames", "-select_streams", "v:0",
                        "-show_entries", "stream=nb_read_frames", "-of", "json", path]))
    try:
        return int(j["streams"][0]["nb_read_frames"])
    except (KeyError, IndexError, ValueError):
        return None


def stream_facts(path):
    """Compact per-stream facts (first video / audio / subtitle stream) plus counted frames."""
    j = probe(path)
    out = {"format": j.get("format", {}).get("format_name"), "duration_s": _f(j.get("format", {}).get("duration"))}
    for s in j.get("streams", []):
        t = s.get("codec_type")
        if t in out:
            continue
        if t == "video":
            r = rate(s.get("avg_frame_rate")) or rate(s.get("r_frame_rate"))
            out["video"] = {k: s.get(k) for k in ("codec_name", "profile", "pix_fmt", "width", "height", "color_range",
                                                    "color_space", "color_transfer", "color_primaries",
                                                    "field_order", "sample_aspect_ratio")}
            out["video"]["fps"] = f"{r.numerator}/{r.denominator}" if r else None
            out["video"]["fps_float"] = float(r) if r else None
            out["video"]["stream_duration_s"] = _f(s.get("duration"))
        elif t == "audio":
            out["audio"] = {k: s.get(k) for k in ("codec_name", "sample_rate", "channels", "channel_layout")}
            out["audio"]["stream_duration_s"] = _f(s.get("duration"))
        elif t == "subtitle":
            out["subtitle"] = {"codec_name": s.get("codec_name"), "language": (s.get("tags") or {}).get("language")}
        out.setdefault("streams", []).append(t)
    if "video" in out:
        n = count_frames(path)
        out["video"]["frames_counted"] = n
        if n and out["video"]["fps_float"]:
            out["video"]["frames_duration_s"] = round(n / out["video"]["fps_float"], 6)
    return out


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------------------------------------------------------- decode
def decode_frames(path, size=None, matrix="bt709", rng="tv", alpha=False):
    """All frames of the first video stream as uint8 RGB(A) array [n, h, w, c], converted with an explicit YCbCr
    matrix and range (what a BT.709 tv-range player does), with no frame-rate conversion."""
    v = probe(path)
    vs = [s for s in v["streams"] if s.get("codec_type") == "video"][0]
    w, h = (size if size else (int(vs["width"]), int(vs["height"])))
    fmt = "rgba" if alpha else "rgb24"
    sc = f"scale={w}:{h}:flags=bicubic+accurate_rnd+full_chroma_int"
    if matrix:
        sc += f":in_color_matrix={matrix}"
    if rng:
        sc += f":in_range={rng}"
    raw = run([FFMPEG, "-v", "error", "-nostdin", "-i", path, "-map", "0:v:0", "-fps_mode", "passthrough",
               "-vf", f"{sc},format={fmt}", "-f", "rawvideo", "-"])
    c = 4 if alpha else 3
    n = len(raw) // (w * h * c)
    return np.frombuffer(raw[: n * w * h * c], np.uint8).reshape(n, h, w, c)


def read_image(path):
    from PIL import Image
    return np.asarray(Image.open(path).convert("RGB"))


def decode_audio(path, sr=48000, mono=True):
    raw = run([FFMPEG, "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", "-ac", "1" if mono else "2",
               "-ar", str(sr), "-f", "f32le", "-"])
    a = np.frombuffer(raw, np.float32).astype(np.float64)
    return a if mono else a.reshape(-1, 2)


def luma(rgb):
    x = rgb[..., :3].astype(np.float64)
    return 0.2126 * x[..., 0] + 0.7152 * x[..., 1] + 0.0722 * x[..., 2]


def psnr(a, b):
    d = np.mean((a.astype(np.float64) - b.astype(np.float64)) ** 2)
    return 99.0 if d <= 1e-10 else 10 * math.log10(255.0 ** 2 / d)


# ------------------------------------------------------------------------------------------------------------ colour
def srgb_to_lab(rgb8):
    c = np.asarray(rgb8, np.float64) / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    m = np.array([[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.0721750],
                  [0.0193339, 0.1191920, 0.9503041]])
    xyz = lin @ m.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > (6 / 29) ** 3, np.cbrt(xyz), xyz / (3 * (6 / 29) ** 2) + 4 / 29)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def delta_e2000(lab1, lab2):
    L1, a1, b1 = np.moveaxis(np.asarray(lab1, np.float64), -1, 0)
    L2, a2, b2 = np.moveaxis(np.asarray(lab2, np.float64), -1, 0)
    C1, C2 = np.hypot(a1, b1), np.hypot(a2, b2)
    Cb = (C1 + C2) / 2
    G = 0.5 * (1 - np.sqrt(Cb ** 7 / (Cb ** 7 + 25.0 ** 7)))
    a1p, a2p = (1 + G) * a1, (1 + G) * a2
    C1p, C2p = np.hypot(a1p, b1), np.hypot(a2p, b2)
    h1p = np.degrees(np.arctan2(b1, a1p)) % 360
    h2p = np.degrees(np.arctan2(b2, a2p)) % 360
    dLp, dCp = L2 - L1, C2p - C1p
    dh = h2p - h1p
    dh = np.where(C1p * C2p == 0, 0, np.where(dh > 180, dh - 360, np.where(dh < -180, dh + 360, dh)))
    dHp = 2 * np.sqrt(C1p * C2p) * np.sin(np.radians(dh / 2))
    Lbp, Cbp = (L1 + L2) / 2, (C1p + C2p) / 2
    hs = h1p + h2p
    hbp = np.where(C1p * C2p == 0, hs, np.where(np.abs(h1p - h2p) > 180, np.where(hs < 360, (hs + 360) / 2,
                                                                                    (hs - 360) / 2), hs / 2))
    T = (1 - 0.17 * np.cos(np.radians(hbp - 30)) + 0.24 * np.cos(np.radians(2 * hbp))
         + 0.32 * np.cos(np.radians(3 * hbp + 6)) - 0.20 * np.cos(np.radians(4 * hbp - 63)))
    dth = 30 * np.exp(-(((hbp - 275) / 25) ** 2))
    Rc = 2 * np.sqrt(Cbp ** 7 / (Cbp ** 7 + 25.0 ** 7))
    Sl = 1 + 0.015 * (Lbp - 50) ** 2 / np.sqrt(20 + (Lbp - 50) ** 2)
    Sc, Sh = 1 + 0.045 * Cbp, 1 + 0.015 * Cbp * T
    Rt = -np.sin(np.radians(2 * dth)) * Rc
    return np.sqrt((dLp / Sl) ** 2 + (dCp / Sc) ** 2 + (dHp / Sh) ** 2 + Rt * (dCp / Sc) * (dHp / Sh))


def chart_patches(frame, chart, frac=0.5):
    """Mean sRGB of each patch (inner `frac` of the patch box) of one decoded frame. chart.json gives patch centres
    and sizes in normalised frame coordinates (u right, v down)."""
    h, w = frame.shape[:2]
    out = []
    for p in chart["patches"]:
        u, v = p["uv"]
        du, dv = p["size_uv"]
        x0, x1 = int(round((u - du * frac / 2) * w)), int(round((u + du * frac / 2) * w))
        y0, y1 = int(round((v - dv * frac / 2) * h)), int(round((v + dv * frac / 2) * h))
        out.append(frame[max(y0, 0):max(y1, y0 + 1), max(x0, 0):max(x1, x0 + 1), :3].reshape(-1, 3).mean(0))
    return np.array(out)


def chart_delta_e(frame, chart):
    meas = chart_patches(frame, chart)
    ref = np.array([p["srgb"] for p in chart["patches"]], np.float64)
    de = delta_e2000(srgb_to_lab(ref), srgb_to_lab(meas))
    return {"mean": round(float(de.mean()), 3), "max": round(float(de.max()), 3),
            "worst": chart["patches"][int(de.argmax())]["name"],
            "per_patch": {p["name"]: [round(float(d), 2), [int(round(x)) for x in m]]
                          for p, d, m in zip(chart["patches"], de, meas)}}


# --------------------------------------------------------------------------------------------------------- subtitles
def _ts(s):
    s = s.strip().replace(".", ",")
    hms, ms = s.split(",")
    h, m, sec = hms.split(":")
    return int(h) * 3600 + int(m) * 60 + int(sec) + int(ms.ljust(3, "0")[:3]) / 1000.0


def parse_srt(text):
    cues = []
    for block in text.replace("\r\n", "\n").replace("﻿", "").strip().split("\n\n"):
        lines = [ln for ln in block.strip().split("\n")]
        for i, ln in enumerate(lines):
            if "-->" in ln:
                a, b = ln.split("-->")
                txt = " ".join(x.strip() for x in lines[i + 1:] if x.strip())
                if not txt:          # gap samples some muxers write between cues
                    break
                cues.append({"start": round(_ts(a), 3), "end": round(_ts(b.split()[0]), 3), "text": txt})
                break
    return cues


def media_subtitles(path):
    try:
        return parse_srt(run([FFMPEG, "-v", "error", "-nostdin", "-i", path, "-map", "0:s:0", "-f", "srt", "-"])
                         .decode("utf-8", "replace"))
    except RuntimeError:
        return None


# ------------------------------------------------------------------------------------------------------------- audio
def read_audio_file(path, sr=48000):
    return decode_audio(path, sr=sr, mono=True)


def xcorr_offset(sig, ref, sr=48000):
    """Lag (s) at which `ref` best matches inside `sig` (positive = ref starts later in sig) and the normalised
    correlation at that lag."""
    n = 1 << int(math.ceil(math.log2(len(sig) + len(ref) + 1)))
    c = np.fft.irfft(np.fft.rfft(sig, n) * np.conj(np.fft.rfft(ref, n)), n)
    lags = np.concatenate([np.arange(0, len(sig)), np.arange(-len(ref) + 1, 0)])
    vals = np.concatenate([c[:len(sig)], c[n - len(ref) + 1:]])
    k = int(np.argmax(vals))
    lag = int(lags[k])
    a0, a1 = max(lag, 0), min(lag + len(ref), len(sig))
    seg, rseg = sig[a0:a1], ref[a0 - lag:a1 - lag]
    den = math.sqrt(float(np.dot(seg, seg)) * float(np.dot(rseg, rseg))) or 1e-12
    return lag / sr, float(np.dot(seg, rseg) / den)


def window_offsets(sig, ref, ref_at_s, sr=48000, win_s=1.0, search_s=0.25):
    """Per-window local offsets of `ref` placed at `ref_at_s` inside `sig` (drift / stretch detector)."""
    # Normalize each lag to keep louder neighboring beats from producing a false offset.
    out = []
    W, S = int(win_s * sr), int(search_s * sr)
    for st in range(0, len(ref) - W + 1, W):
        r = ref[st:st + W]
        if np.sqrt(np.mean(r ** 2)) < 1e-3:
            continue
        c0 = int(round(ref_at_s * sr)) + st
        a0, a1 = max(c0 - S, 0), min(c0 + W + S, len(sig))
        if a1 - a0 < W:
            break
        seg = sig[a0:a1]
        n = 1 << int(math.ceil(math.log2(len(seg) + W)))
        c = np.fft.irfft(np.fft.rfft(seg, n) * np.conj(np.fft.rfft(r, n)), n)[:len(seg) - W + 1]
        cs = np.concatenate([[0.0], np.cumsum(seg * seg)])
        e = cs[W:] - cs[:-W]
        ncc = c / np.sqrt(np.maximum(e, 1e-20) * float(np.dot(r, r)))
        k = int(np.argmax(ncc))
        out.append({"t_ref_s": round(st / sr, 3), "offset_ms": round((a0 + k - c0) / sr * 1000, 3),
                    "corr": round(float(ncc[k]), 4)})
    return out


# ----------------------------------------------------------------------------------------------------- cuts / flashes
def luma_series(frames):
    """Per-frame mean luma and mean absolute difference to the previous frame (8-bit units)."""
    small = frames[:, ::4, ::4, :3]
    y = luma(small)
    mean = y.reshape(len(y), -1).mean(1)
    diff = np.concatenate([[0.0], np.abs(np.diff(y, axis=0)).reshape(len(y) - 1, -1).mean(1)]) if len(y) > 1 \
        else np.zeros(1)
    return mean, diff


def detect_cuts(frames, abs_thr=14.0, ratio=4.0):
    """Frame indices i where frame i starts a new shot (large jump vs i-1 relative to the local motion level)."""
    _, d = luma_series(frames)
    cuts = []
    for i in range(1, len(d)):
        nb = np.concatenate([d[max(1, i - 6):i], d[i + 1:i + 7]])
        base = float(np.median(nb)) if len(nb) else 0.0
        if d[i] > abs_thr and d[i] > ratio * max(base, 1.0):
            cuts.append({"frame": i, "jump": round(float(d[i]), 2), "local": round(base, 2)})
    return cuts


def detect_flashes(frames, jump=25.0, settle=10.0):
    mean, _ = luma_series(frames)
    out = []
    for i in range(len(mean)):
        if mean[i] < 2.0 or mean[i] > 253.0:
            out.append({"frame": i, "kind": "black" if mean[i] < 2.0 else "white", "luma": round(float(mean[i]), 1)})
            continue
        if 0 < i < len(mean) - 1:
            a, b = mean[i] - mean[i - 1], mean[i] - mean[i + 1]
            if abs(a) > jump and abs(b) > jump and a * b > 0 and abs(mean[i + 1] - mean[i - 1]) < settle:
                out.append({"frame": i, "kind": "isolated", "luma": round(float(mean[i]), 1),
                            "neighbours": [round(float(mean[i - 1]), 1), round(float(mean[i + 1]), 1)]})
    return out


# -------------------------------------------------------------------------------------------------------------- sheet
def contact_sheet(frames, idx, fps, out_png, title="", cols=4, tile_w=320, *, source_ids=None):
    from PIL import Image, ImageDraw
    idx = [i for i in idx if 0 <= i < len(frames)]
    if not idx:
        return None
    h, w = frames.shape[1:3]
    th = int(round(tile_w * h / w))
    rows = (len(idx) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tile_w, rows * (th + 18) + 22), (24, 24, 24))
    d = ImageDraw.Draw(sheet)
    d.text((6, 4), title[:160], fill=(230, 230, 230))
    for k, i in enumerate(idx):
        im = Image.fromarray(frames[i][..., :3]).resize((tile_w, th), Image.BILINEAR)
        x, y = (k % cols) * tile_w, 22 + (k // cols) * (th + 18)
        sheet.paste(im, (x, y))
        n = i if source_ids is None else source_ids[i]
        d.text((x + 4, y + th + 2), f"f{n}  t={n / fps:.3f}s" if fps else f"f{n}", fill=(220, 220, 120))
    Path(out_png).parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_png)
    return str(out_png)


# ---------------------------------------------------------------------------------------------------------------- CLI
def qc(media, chart=None, srt=None, ref_audio=None, times=None, sheet=None, matrix="bt709", rng="tv"):
    rep = {"media": str(media)}
    facts = stream_facts(media)
    rep["facts"] = facts
    fps = facts.get("video", {}).get("fps_float")
    frames = decode_frames(media, matrix=matrix, rng=rng)
    rep["decoded_frames"] = int(len(frames))
    rep["decode"] = {"matrix": matrix, "range": rng}
    mean, _ = luma_series(frames)
    rep["luma_mean_first_last"] = [round(float(mean[0]), 1), round(float(mean[-1]), 1)] if len(mean) else None
    rep["cuts"] = detect_cuts(frames)
    rep["flashes"] = detect_flashes(frames)
    if chart:
        c = json.loads(Path(chart).read_text())
        t = float(c.get("measure_at_s", 1.0))
        i = min(int(round(t * fps)) if fps else 0, len(frames) - 1)
        rep["chart"] = {"frame": i, **chart_delta_e(frames[i], c)}
    if srt:
        rep["subtitles_in_media"] = media_subtitles(media)
        rep["subtitles_source_file"] = parse_srt(Path(srt).read_text(encoding="utf-8"))
    if "audio" in facts:
        a = decode_audio(media)
        rep["audio_decoded_s"] = round(len(a) / 48000, 4)
        if ref_audio:
            r = read_audio_file(ref_audio)
            off, corr = xcorr_offset(a, r)
            rep["ref_audio"] = {"file": str(ref_audio), "offset_s": round(off, 5), "corr": round(corr, 4),
                                "ref_s": round(len(r) / 48000, 4),
                                "windows": window_offsets(a, r, off)[:12]}
    tl = [float(x) for x in times] if times else None
    if sheet and len(frames):
        if tl and fps:
            idx = [int(round(t * fps)) for t in tl]
        else:
            idx = sorted(set([0, len(frames) - 1] + [c["frame"] - 1 for c in rep["cuts"]] + [c["frame"] for c in rep["cuts"]]
                             + list(np.linspace(0, len(frames) - 1, 8).astype(int))))[:24]
        rep["sheet"] = contact_sheet(frames, idx, fps, sheet, title=f"{Path(media).name}  {facts.get('video', {}).get('fps')} fps "
                                     f"{len(frames)} frames  decode {matrix}/{rng}")
    return rep


def summary_lines(rep, limit=14):
    v = rep["facts"].get("video", {})
    a = rep["facts"].get("audio", {})
    s = rep["facts"].get("subtitle", {})
    L = [f"video {v.get('codec_name')} {v.get('profile')} {v.get('pix_fmt')} {v.get('width')}x{v.get('height')} "
         f"{v.get('fps')} fps; frames {v.get('frames_counted')} = {v.get('frames_duration_s')} s",
         f"colour tags primaries={v.get('color_primaries')} trc={v.get('color_transfer')} "
         f"matrix={v.get('color_space')} range={v.get('color_range')}",
         f"audio {a.get('codec_name')} {a.get('sample_rate')} Hz {a.get('channels')} ch; decoded {rep.get('audio_decoded_s')} s"
         if a else "audio: none",
         f"subtitle {s.get('codec_name')} lang={s.get('language')}" if s else "subtitle: none",
         f"cuts at frames {[c['frame'] for c in rep['cuts']]}",
         f"flash/black frames {[(f['frame'], f['kind']) for f in rep['flashes']][:8]}"]
    if "chart" in rep:
        L.append(f"chart @f{rep['chart']['frame']}: dE2000 mean {rep['chart']['mean']} max {rep['chart']['max']} "
                 f"({rep['chart']['worst']})")
    if rep.get("subtitles_in_media") is not None:
        L.append("cues in media: " + "; ".join(f"{c['start']:.3f}-{c['end']:.3f}" for c in rep["subtitles_in_media"][:8]))
    if "ref_audio" in rep:
        r = rep["ref_audio"]
        L.append(f"ref audio offset {r['offset_s']:.4f} s corr {r['corr']}; window offsets ms "
                 f"{[w['offset_ms'] for w in r['windows'][:6]]}")
    if rep.get("sheet"):
        L.append(f"sheet {rep['sheet']}")
    return L[:limit]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("media")
    ap.add_argument("--chart")
    ap.add_argument("--srt")
    ap.add_argument("--ref-audio")
    ap.add_argument("--times", help="comma-separated seconds for the contact sheet")
    ap.add_argument("--sheet")
    ap.add_argument("--json")
    ap.add_argument("--matrix", default="bt709")
    ap.add_argument("--range", default="tv")
    a = ap.parse_args(argv)
    rep = qc(a.media, a.chart, a.srt, a.ref_audio, a.times.split(",") if a.times else None, a.sheet, a.matrix, a.range)
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=1, default=str))
    print("\n".join(summary_lines(rep)))


if __name__ == "__main__":
    sys.exit(main())
