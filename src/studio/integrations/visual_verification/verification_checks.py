# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Unit tests for vfverify (no Aseprite, no browser needed): contract parsing of the public task texts, atlas rebuild from
rect + trim offset (array and hash forms, rotated -> unsupported), check-time sampling, canvas model + diagnosis
(mirror, offset, scale, smoothing, wrong frame, empty), verdict logic with a fake browser.
usage: python -I test_vfverify.py [TASK.md ...]        exit 0 = all passed; prints one line per test"""
import json
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vfverify as VF  # noqa: E402

C = {"artist": "inputs/art/bot.aseprite", "sprite": [8, 8], "artist_layers": ["a"], "n_frames": 3, "tag": "walk",
     "source": "outputs/bot.aseprite", "new_layer": {"name": "hat", "colour": "#F4A300", "min_px": 2, "rows": [0, 2]},
     "exporter": "outputs/export_atlas.sh", "atlas_png": "outputs/game/atlas.png", "atlas_json": "outputs/game/atlas.json",
     "page": "outputs/game/index.html", "canvas": [120, 60], "density": 1, "sky": "#9BD4E4", "sky_until": 50, "ground": "#5C8A3A",
     "ground_from": 50, "scale": 3, "ground_line": 50, "x": {"kind": "walk", "x0": 30, "v": 10.0, "text": "x(t) = 30 + floor(10 t)"}}
RESULTS = []


def test(fn):
    try:
        fn()
        RESULTS.append((fn.__name__, True, ""))
    except Exception as e:  # noqa
        RESULTS.append((fn.__name__, False, repr(e)[:300]))
    return fn


def frames3():
    out = []
    for k in range(3):
        f = np.zeros((8, 8, 4), np.uint8)
        f[3:8, 2:6] = (200, 40, 40, 255)          # body
        f[3 + k % 2, 6] = (10, 10, 10, 255)        # asymmetric "nose" that moves with the frame
        f[7, 1 + k] = (30, 200, 30, 255)            # foot position differs per frame
        f[1:3, 3] = (0xF4, 0xA3, 0x00, 255)        # hat
        f[0, 0] = (0, 0, 255, 128)                  # semi-transparent pixel
        out.append(f)
    return out


DURS = [100, 150, 80]


def render(c, frames, durs, t, mirror=False, dx=0, scale=None, smooth=False, frame=None):
    s = scale or c["scale"]
    k = VF.frame_at(durs, t) if frame is None else frame
    left, top = VF.box_of(c, t, s)
    img = VF.blend(VF.background(c), VF.up(frames[k], s, mirror), left + dx, top)
    if smooth:
        im = Image.fromarray(np.rint(img).astype(np.uint8))
        from PIL import ImageFilter
        img = np.asarray(im.filter(ImageFilter.GaussianBlur(1.2)), np.float32)
    return np.rint(img).astype(np.float32)


@test
def parse_corpus_tasks():
    for p in sys.argv[1:]:
        c = VF.parse_task(Path(p).read_text(encoding="utf-8"))
        assert c["canvas"] == [480, 270] and c["scale"] == 3 and c["sprite"] == [32, 32], c
        assert c["source"].startswith("outputs/") and c["page"] == "outputs/game/index.html", c
        assert c["x"]["kind"] in ("walk", "fixed") and c["new_layer"]["colour"].startswith("#"), c


@test
def parse_rejects_unknown_text():
    try:
        VF.parse_task("hello")
    except ValueError:
        return
    raise AssertionError("no ValueError")


@test
def x_and_times():
    assert VF.x_at(C, 0) == 30 and VF.x_at(C, 1.05) == 40
    ts = VF.sample_times(DURS, C)
    assert 0 < len(ts) <= VF.MAX_TIMES
    ks = {VF.frame_at(DURS, t) for t in ts}
    assert ks == {0, 1, 2}, ks
    assert any(t > sum(DURS) / 1000 for t in ts), "no later cycle"
    for t in ts:     # never closer than 1 ms to a frame boundary
        ms = (t * 1000) % sum(DURS)
        assert all(abs(ms - b) >= 1 for b in (0, 100, 250, 330)), (t, ms)


def write_atlas(d, frames, durs, as_hash=False, trim=True, rotated=False, order=None):
    d.mkdir(parents=True, exist_ok=True)
    order = order or list(range(len(frames)))
    sheet = np.zeros((8, 8 * len(frames), 4), np.uint8)
    items = []
    for i, k in enumerate(order):
        f = frames[k]
        ys, xs = np.nonzero(f[..., 3] > 0)
        x0, y0, x1, y1 = (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1) if trim else (0, 0, 8, 8)
        w, h = x1 - x0, y1 - y0
        sheet[0:h, 8 * i:8 * i + w] = f[y0:y1, x0:x1]
        items.append({"filename": f"f{i}", "frame": {"x": 8 * i, "y": 0, "w": int(w), "h": int(h)}, "rotated": rotated,
                      "trimmed": trim, "spriteSourceSize": {"x": int(x0), "y": int(y0), "w": int(w), "h": int(h)},
                      "sourceSize": {"w": 8, "h": 8}, "duration": durs[i]})
    Image.fromarray(sheet).save(d / "atlas.png")
    data = {"frames": {it["filename"]: it for it in items} if as_hash else items, "meta": {"frameTags": [{"name": "walk", "from": 0, "to": 2}]}}
    (d / "atlas.json").write_text(json.dumps(data))
    return d / "atlas.png", d / "atlas.json"


@test
def atlas_rebuild_array_and_hash():
    fr = frames3()
    with tempfile.TemporaryDirectory() as td:
        for as_hash in (False, True):
            p, j = write_atlas(Path(td) / str(as_hash), fr, DURS, as_hash=as_hash)
            A = VF.read_atlas(p, j)
            assert A["trimmed"] and A["durations"] == DURS and A["tags"] == ["walk"]
            assert all(VF.same_px(a, b) == 0 for a, b in zip(A["frames"], fr))


@test
def atlas_rotated_unsupported():
    with tempfile.TemporaryDirectory() as td:
        p, j = write_atlas(Path(td), frames3(), DURS, rotated=True)
        try:
            VF.read_atlas(p, j)
        except VF.Unreadable as e:
            assert "rotated" in str(e)
            return
        raise AssertionError("rotated accepted")


@test
def diagnosis_mirror_offset_scale_frame_blur_empty():
    fr, bg = frames3(), VF.background(C)
    t = 0.12                                       # frame 2
    exact = render(C, fr, DURS, t)
    m = VF.best_match(exact, bg, fr, C, t)
    assert m["bad"] == 0 and m["frame"] == 1 and not m["mirror"] and m["scale"] == 3, m
    m = VF.best_match(render(C, fr, DURS, t, mirror=True), bg, fr, C, t)
    assert m["bad"] == 0 and m["mirror"] and m["frame"] == 1, m
    m = VF.best_match(render(C, fr, DURS, t, dx=2), bg, fr, C, t)
    assert m["bad"] == 0 and m["left"] - VF.box_of(C, t)[0] == 2, m
    m = VF.best_match(render(C, fr, DURS, t, frame=2), bg, fr, C, t)
    assert m["bad"] == 0 and m["frame"] == 2, m
    m = VF.best_match(render(C, fr, DURS, t, scale=2), bg, fr, C, t)
    assert m["bad"] == 0 and m["scale"] == 2, m
    blur = render(C, fr, DURS, t, smooth=True)
    m = VF.best_match(blur, bg, fr, C, t)
    ng, nw, foreign = VF.crisp_stats(blur, bg, m, fr)
    assert m["bad"] > 0 and foreign > nw // 2, (m, ng, nw, foreign)
    assert VF.best_match(bg.copy(), bg, fr, C, t) is None


class FakeBrowser:
    """stands in for browser_worker.cjs: renders the canvas model with an injected defect"""

    def __init__(self, tmp, fr, src_durs, **defect):    # defect "durs" = the page's own (wrong) timing
        self.tmp, self.fr, self.durs, self.defect, self.n = Path(tmp), fr, src_durs, defect, 0

    def call(self, req):
        if self.defect.get("no_render_at"):
            if req.get("look"):
                return {"ok": False, "errors": ["page.waitForFunction: Timeout 10000ms exceeded."]}
            return {"ok": True, "js_result": '"undefined"'}
        out = []
        for t in req["look"]["times"]:
            durs = self.defect.get("durs") or self.durs
            img = render(C, self.fr, durs, t, mirror=self.defect.get("mirror", False), dx=self.defect.get("dx", 0),
                         smooth=self.defect.get("smooth", False), frame=VF.frame_at(durs, t))
            self.n += 1
            f = self.tmp / f"f{self.n}.png"
            Image.fromarray(img.astype(np.uint8)).save(f)
            out.append({"t": t, "png": str(f)})
        return {"ok": True, "frames": out, "canvas": C["canvas"], "js_result": "1", "errors": [], "console": []}


def fake_ws(td, fr, durs):
    """workspace without Aseprite: patch ase_frames to read numpy frames"""
    ws = Path(td) / "ws"
    (ws / "inputs/art").mkdir(parents=True)
    (ws / "outputs/game").mkdir(parents=True)
    (ws / C["artist"]).write_bytes(b"artist")
    (ws / C["source"]).write_bytes(b"source")
    (ws / C["page"]).write_text("<canvas></canvas>")
    write_atlas(ws / "outputs/game", fr, durs)
    art = [f.copy() for f in fr]
    for a in art:
        a[1:3, 3] = 0                                  # the artist's file has no hat

    def fake(src, td_, pre=()):
        pre = list(pre)
        if str(src).endswith(C["artist"]):
            return [a.copy() for a in art], list(DURS), [("walk", 0, 2, "forward")], ["a"]
        if pre[:1] == ["--layer"]:
            out = []
            for f in fr:
                g = np.zeros_like(f)
                g[1:3, 3] = f[1:3, 3]
                out.append(g)
            return out, list(durs), [("walk", 0, 2, "forward")], ["a", "hat"]
        if pre[:1] == ["--ignore-layer"]:
            return [a.copy() for a in art], list(durs), [("walk", 0, 2, "forward")], ["a", "hat"]
        return [f.copy() for f in fr], list(durs), [("walk", 0, 2, "forward")], ["a", "hat"]
    return ws, fake


def run_case(**defect):
    fr = frames3()
    with tempfile.TemporaryDirectory() as td:
        ws, fake = fake_ws(td, fr, defect.pop("src_durs", DURS))
        if defect.pop("stale_atlas_durs", False):
            write_atlas(ws / "outputs/game", fr, [100, 100, 100])
        if defect.pop("drop_atlas", False):
            (ws / C["atlas_json"]).unlink()
        old = VF.ase_frames
        VF.ase_frames = fake
        VF.verify.cache.clear()
        try:
            return VF.verify(ws, C, td, FakeBrowser(td, fr, DURS, **defect).call)
        finally:
            VF.ase_frames = old


@test
def verdict_ok():
    r = run_case()
    assert r["verdict"] == "OK" and r["stages"] == {"source": "ok", "atlas": "ok", "canvas": "ok"}, r["text"]
    assert r["text"].startswith(VF.MARK)


@test
def verdict_mirror():
    r = run_case(mirror=True)
    assert r["verdict"] == "MISMATCH" and "MIRRORED" in r["text"], r["text"]


@test
def verdict_offset():
    r = run_case(dx=2)
    assert r["verdict"] == "MISMATCH" and "dx +2" in r["text"], r["text"]


@test
def verdict_blur():
    r = run_case(smooth=True)
    assert r["verdict"] == "MISMATCH" and "NOT CRISP" in r["text"], r["text"]


@test
def verdict_timing_constant_fps():
    r = run_case(durs=[100, 100, 100])
    assert r["verdict"] == "MISMATCH" and "10 fps" in r["text"], r["text"]


@test
def verdict_stale_atlas_durations():
    r = run_case(stale_atlas_durs=True, durs=[100, 100, 100])
    assert r["verdict"] == "MISMATCH" and r["stages"]["atlas"] == "mismatch" and "durations" in r["first"]["atlas"], r["text"]


@test
def verdict_missing_atlas_incomplete():
    r = run_case(drop_atlas=True)
    assert r["verdict"] == "INCOMPLETE" and "NOT an all-clear" in r["text"], r["text"]


@test
def verdict_no_render_at():
    r = run_case(no_render_at=True)
    assert r["verdict"] == "INCOMPLETE" and "renderAt is undefined" in r["text"], r["text"]


if __name__ == "__main__":
    for name, ok, err in RESULTS:
        print(("PASS " if ok else "FAIL ") + name + (" " + err if err else ""))
    print(json.dumps({"passed": sum(ok for _, ok, _ in RESULTS), "total": len(RESULTS)}))
    sys.exit(0 if all(ok for _, ok, _ in RESULTS) else 1)
