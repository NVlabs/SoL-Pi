# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Aseprite and web preview server with setup and compact verification feedback.

chain_start fills missing templates and can update its own unedited copies. It accepts
scene edits and a Lua script. Set templates=false to skip automatic template setup.
Each qualifying call rechecks the source, atlas and browser canvas. Keep image blocks
and failure details intact. Summarize passing checks and reference the full readback
under compact/readback-NNN.json. Record setup decisions and verification in ap_calls.jsonl.

Usage: python3 service_c.py <workspace> <log.jsonl> or python3 service_c.py --schema."""
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Annotated

from pydantic import Field

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import service_v as SV  # noqa: E402  (imports service.py + vfverify.py and installs its finish step)
from mcp.types import TextContent  # noqa: E402

S, VF = SV.S, SV.VF
_inner = SV._finish                       # Base handler for logging and returning the response
STATE = {"n": 0, "prev_text": None, "prev_digest": None, "prev_n": 0, "pointed": set(), "prev_n_any": 0, "prev_stages": None}
SKILL = {"source": "skills/aseprite-notes/SKILL.md", "atlas": "skills/aseprite-notes/SKILL.md", "canvas": "skills/p5-notes/SKILL.md"}
SKIP_DIRS = {"node_modules", ".git", "__pycache__"}


def ws_digest():
    out = {}
    for root, dirs, files in os.walk(S.WS):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for f in sorted(files):
            p = Path(root) / f
            try:
                if p.is_symlink() or not p.is_file():
                    continue
                out[str(p.relative_to(S.WS))] = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
            except OSError:
                out[str(p.relative_to(S.WS))] = "unreadable"
    return out


def trim_ok(full):
    """OK tier: measured lines only. Returns None if the text is not in the expected shape (then the full text is used)."""
    L = full.split("\n")
    if len(L) < 3 or not L[0].startswith(VF.MARK) or not L[-1].startswith("verdict: OK ("):
        return None
    m = re.match(r"verdict: OK \((\d+/\d+ checks agree)", L[-1])
    if not m:
        return None
    body = []
    for x in L[1:-1]:
        x = re.sub(r" -> ok \(task \+ artist's .*\)$", " -> ok", x)
        x = x.replace("pixels rebuilt from rect + trim offset: ", "")
        x = x.replace(" via renderAt in a fresh browser", "")
        x = re.sub(r" \(t=[^()]*\)", "", x)
        body.append(x)
    return body, f"verdict: OK ({m.group(1)})"


def tiered(full, verdict, stages, where, unchanged_k, status=()):
    tail = full.split("\n")[-1]
    st = "".join("\n" + x for x in status)            # completion status (+ suggested next step), after the verdict
    if verdict == "OK" and trim_ok(full):
        tail = trim_ok(full)[1]
    if unchanged_k:
        return f"{VF.MARK} unchanged since readback #{unchanged_k} (files and result identical; rechecked now)\n{tail}{st}\nfull readback: {where}"
    if verdict == "OK":
        t = trim_ok(full)
        if t:
            body, v = t
            return "\n".join([f"{VF.MARK} {body[0]}"] + body[1:] + [v + st, f"full readback: {where}"])
        return full + st + f"\nfull readback: {where}"
    out = full + st + f"\nfull readback: {where}"
    bad = [k for k in ("source", "atlas", "canvas") if (stages or {}).get(k) in ("mismatch", "incomplete")]
    notes = sorted({SKILL[k] for k in bad if SKILL[k] not in STATE["pointed"] and (S.WS / SKILL[k]).is_file()})
    if notes:
        STATE["pointed"].update(notes)
        out += "\nnotes for this stage: " + ", ".join(notes)
    return out


# ------------------------------------------------------------------ completion-status feedback (text only)
# Built ONLY from this call's readback (vf stages / first findings, recomputed on every qualifying call, also when nothing
# changed), the public contract paths and the chain link: which stages are verified for the current files, which are not
# (needs work / stale export / not verified = not checked), what changed since the previous readback, and -- only when
# something is outstanding -- the smallest next step those findings support. Suggestions only; nothing is enforced.
STAGES = ("source", "atlas", "canvas")
SHOWN = {"source": "source", "atlas": "atlas", "canvas": "page canvas"}


def stage_label(k, st, first):
    s = st.get(k)
    if s == "ok":
        return "verified"
    if s == "mismatch":
        return "NEEDS WORK (stale export)" if k == "atlas" and "stale" in str(first.get(k) or "") else "NEEDS WORK"
    return "NOT VERIFIED (not checked)"


def next_step(st, first):
    """-> (text or None, key): the smallest next step the current findings support; None when nothing is outstanding"""
    c, cfg, ex = SV.CONTRACT, S._link.get("cfg"), S._link.get("ex") or {}
    if not c or set(st) != set(STAGES) or all(st[k] == "ok" for k in STAGES):
        return None, None
    src, atl, cv = (st[k] for k in STAGES)
    lk = bool(cfg) and all(cfg.get(a) == c[b] for a, b in (("source", "source"), ("asset", "atlas_png"), ("target", "page")))
    N = "next (suggestion): "             # never starts a line with a stage name (the verification adapter's per-stage lines stay the only ones)
    if src != "ok":
        keep = ("the exporter and page already reproduce the current source, keep them as they are; " if atl == cv == "ok" else
                "the exporter already reproduces the current source, keep it; " if atl == "ok" else
                "the page already renders the current source, keep it; " if cv == "ok" else "")
        if src == "incomplete":
            return N + keep + f"make {c['source']} exist and readable (nothing downstream can be verified without it), then recheck.", "source_missing"
        if lk:
            return N + keep + f"update the source through the linked aseprite tool (its save re-runs {cfg['exporter']} and reloads {cfg['target']}), then recheck.", "source_linked"
        return N + keep + f"update {c['source']}, re-export (sh {c['exporter']}), then recheck.", "source_unlinked"
    if atl != "ok":
        keep = "the source is verified, keep it" + ("; the page already renders it" if cv == "ok" else "") + "; "
        if lk and ex.get("ok") is False:
            return N + keep + f"the last run of {cfg['exporter']} failed (output in the tool text): fix it, then recheck.", "export_failed"
        if lk:
            return N + keep + f"{cfg['exporter']} ran but its atlas does not match the current source: fix the exporter, then recheck.", "exporter_linked"
        return N + keep + f"re-export from the current source (sh {c['exporter']}, or link the chain with chain_start), then recheck.", "export_unlinked"
    return N + f"the source and atlas are verified, keep them; fix the page {c['page']} / its script (first issue above), then recheck.", "page"


def status_lines(n, vf, prev, unchanged_since):
    """-> (lines, audit) for readback #n; prev = (k, stages) of the previous readback or None"""
    st = {k: v for k, v in (vf.get("stages") or {}).items() if k in STAGES}
    first = vf.get("first") or {}
    if set(st) != set(STAGES):
        return ([f"status #{n} (rechecked now): no stage verified -- this readback could not check the files (see above)."],
                dict(stages=st, labels={}, next=None, delta={}))
    delta, parts = {}, []
    for k in STAGES:
        lab = stage_label(k, st, first)
        if prev and prev[1].get(k) and prev[1].get(k) != st[k]:
            delta[k] = f"{prev[1][k]}->{st[k]}"
            lab += f" (was verified at #{prev[0]})" if prev[1][k] == "ok" else " (newly verified)" if st[k] == "ok" else ""
        parts.append(f"{SHOWN[k]} {lab}")
    head = f"status #{n} (rechecked now, current files): " + ", ".join(parts)
    if unchanged_since:
        head += f"; no workspace file changed since readback #{unchanged_since}"
    if all(st[k] == "ok" for k in STAGES):
        lines, nxt, key = [head + " -- holds for the files as of this call; recheck after any later change."], None, None
    else:
        nxt, key = next_step(st, first)
        lines = [head + "."] + ([nxt] if nxt else [])
    return lines, dict(stages=st, labels={k: stage_label(k, st, first) for k in STAGES}, next=key, next_text=nxt, delta=delta,
                       unchanged_since=unchanged_since)


def _post(rec, t0, blocks):
    if rec.get("tool") == "chain_start" and PENDING.get("c_chain") is not None and "c_chain" not in rec:
        rec["c_chain"] = PENDING.pop("c_chain")         # opt-out path: the verification adapter's chain_start record gets this tool's audit
    vf = rec.get("vf")
    try:
        last = blocks[-1] if blocks else None
        if vf and last is not None and getattr(last, "type", None) == "text" and last.text == vf.get("text"):
            t1 = time.time()
            STATE["n"] += 1
            n = STATE["n"]
            full = vf["text"]
            dig = ws_digest()
            prev = STATE["prev_digest"]
            changed = None if prev is None else sorted(k for k in set(prev) | set(dig) if prev.get(k) != dig.get(k))
            same = prev is not None and not changed and full == STATE["prev_text"] and vf.get("verdict") == "OK"   # failures always get full detail
            path = Path(S.LOG).parent / "compact" / f"readback-{n:03d}.json"
            try:
                where = os.path.relpath(path, S.WS)
            except ValueError:
                where = str(path)
            k = STATE["prev_n"] if same else 0
            try:   # status of THIS readback (never drops the verification adapter's result; on error the tier text is returned without it)
                s_lines, s_audit = status_lines(n, vf, STATE["prev_stages"], STATE["prev_n_any"] if prev is not None and not changed and not same else 0)
            except Exception as e:  # noqa
                s_lines, s_audit = [], {"error": repr(e)[:300]}
            text = tiered(full, vf.get("verdict"), vf.get("stages"), where, k, s_lines)
            if not same:
                STATE["prev_n"] = n
            STATE.update(prev_text=full, prev_digest=dig, prev_n_any=n,
                         prev_stages=(n, dict(s_audit.get("stages") or {})) if s_audit.get("stages") else STATE["prev_stages"])
            c = {"n": n, "v_bytes": len(full.encode()), "c_bytes": len(text.encode()), "tier": "unchanged" if same else ("ok" if vf.get("verdict") == "OK" else "detail"),
                 "changed": changed[:8] if changed else changed, "n_changed": len(changed) if changed is not None else None, "files": len(dig),
                 "reuse": "vfverify artist-frame cache only", "secs": round(time.time() - t1, 3), "readback": str(path),
                 "status": dict(s_audit, lines=s_lines)}
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({"n": n, "tool": rec.get("tool"), "vf": vf, "full_text": full, "returned_text": text, "c": c}, indent=1, default=str))
            except Exception as e:  # noqa
                c["readback_error"] = type(e).__name__
            blocks = list(blocks[:-1]) + [TextContent(type="text", text=text)]
            rec["vf"] = dict(vf, text=text, chars=len(text), text_sha256=hashlib.sha256(text.encode()).hexdigest(), full_text=full,
                             full_chars=len(full), full_text_sha256=hashlib.sha256(full.encode()).hexdigest(), c=c)
    except Exception as e:  # noqa  (never lose the verification adapter's result: fall back to the verification adapter's blocks unchanged)
        rec.setdefault("vf_c_error", repr(e)[:300])
    return _inner(rec, t0, blocks)


SV._finish = _post


# ------------------------------------------------------------------ automatic generic set-up in chain_start
CK = S.CK
_V_CHAIN = S.chain_start                    # the verification adapter's tool function, called unchanged on the plain opt-out path
WRITTEN = {}                                # workspace-relative path -> sha256 of the bytes this tool last wrote there
PENDING = {}                                # opt-out path: audit handed to _post for the verification adapter's own chain_start record
SETUP = "set-up"                            # every text line this tool adds to chain_start's reply starts with this word
SCENE_KEYS = ("width", "height", "scale", "sky", "ground", "ground_y", "anchor_x", "anchor_y", "speed", "wrap")
COLOUR = re.compile(r"#[0-9A-Fa-f]{3}(?:[0-9A-Fa-f]{3})?(?:[0-9A-Fa-f]{2})?|[A-Za-z]{3,24}")
EDIT = re.compile(r"(// ---- EDIT for your game -*\n)(.*?)(\n// -{20,}\n)", re.S)
V_SENTENCE = "Writes no\n    export script and no page: create those yourself (before or after this call)."
C_SENTENCE = ("Generic set-up is automatic:\n    a missing `exporter`, `target` page or sketch.js beside the page is written from SoLStudio's "
              "generic templates;\n    existing, hand-edited and symlinked files are kept. templates=false writes none (your own implementation).")
# Python 3.13+ strips the docstring's common indentation. Follow whichever form this interpreter produced,
# so the description keeps the frozen schema's text up to that indentation.
_NL = "\n    " if V_SENTENCE in _V_CHAIN.__doc__ else "\n"
V_SENTENCE, C_SENTENCE = V_SENTENCE.replace("\n    ", _NL), C_SENTENCE.replace("\n    ", _NL)
DESC = (_V_CHAIN.__doc__.replace(V_SENTENCE, C_SENTENCE) + (
        "\n    Generic exporter: all visible layers -> horizontal atlas `asset` .png + Aseprite JSON. Generic player (page +"
        "\n    sketch.js): atlas frames with their own durations, trim offsets, integer SCALE, nearest-neighbour, window.renderAt(t)."
        "\n    The creative work is yours: the art (aseprite tool, or `script` here) and the scene in sketch.js's EDIT block"
        "\n    (`scene` here, or edit the file; change it whenever you like). The returned frames, page and checks show the result."
        ).replace("\n    ", _NL))
TEMPLATES_HELP = ("Omit (default) or true: automatic generic set-up (exporter at `exporter`, page at `target`, sketch.js beside it; "
                  "each only where missing or still this tool's own unedited copy). false: opt out, writes none of them "
                  "(your own implementation; `scene` then not accepted).")
SCENE_HELP = ('Your scene, written into the generic sketch.js EDIT block (only while that file is this tool\'s own unedited copy; '
              'otherwise edit the block yourself): {"width", "height" (canvas px), "scale" (integer), "sky" (background colour), '
              '"ground" (colour) + "ground_y" (px from the top), "anchor_x" (default WIDTH/2), "anchor_y" (default ground_y, else '
              'HEIGHT): screen point of the bottom-centre of the sprite canvas, "speed" (screen px/s: x = anchor_x + floor(speed*t), '
              't in seconds, so it moves in whole pixels), "wrap" (bool: x = x mod WIDTH, 0 <= x < WIDTH)}; omitted keys keep the '
              'template values. The player draws the sprite canvas (w x h sprite px) at left = round(x - w*SCALE/2), top = '
              'round(y - h*SCALE), each trimmed frame at left + offset.x*SCALE, top + offset.y*SCALE. Or {"js": "<your whole EDIT '
              'block: WIDTH, HEIGHT, SCALE, drawBackground(), spriteAnchor(t)>"}.')
SCRIPT_HELP = "Your Lua, run on the source (app.activeSprite) before the first export; changes are saved. Its output is returned."


def _num(scene, k, default, lo, hi, integer=False):
    v = scene.get(k, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or (integer and not float(v).is_integer()):
        raise ValueError(f"scene.{k} must be {'an integer' if integer else 'a number'}, got {v!r}")
    if not lo <= v <= hi:
        raise ValueError(f"scene.{k} must be within {lo}..{hi}, got {v!r}")
    return int(v) if integer else v


def _colour(scene, k, default=None):
    v = scene.get(k, default)
    if not isinstance(v, str) or not COLOUR.fullmatch(v):
        raise ValueError(f"scene.{k} must be a colour like \"#RRGGBB\" or a CSS colour name, got {v!r}")
    return json.dumps(v)


def scene_block(scene):
    """-> (EDIT block text, kind, notes) from the model's values; raises ValueError before anything is written."""
    if not isinstance(scene, dict) or not scene:
        raise ValueError("scene must be a non-empty object")
    if "js" in scene:
        js = scene["js"]
        if len(scene) != 1:
            raise ValueError('scene: give {"js": ...} alone or the setting keys, not both')
        if not isinstance(js, str) or not js.strip() or len(js) > 20000:
            raise ValueError("scene.js must be a non-empty string (<= 20000 chars)")
        miss = [n for n in ("WIDTH", "HEIGHT", "SCALE", "drawBackground", "spriteAnchor") if n not in js]
        return js.strip("\n"), "js", ([f"note: scene.js does not mention {', '.join(miss)} (the player uses them)"] if miss else [])
    bad = sorted(set(scene) - set(SCENE_KEYS))
    if bad:
        raise ValueError(f"unknown scene keys {bad}; allowed: {list(SCENE_KEYS)} or js")
    w, h = _num(scene, "width", 320, 1, 4096, True), _num(scene, "height", 180, 1, 4096, True)
    sc = _num(scene, "scale", 2, 1, 64, True)
    bg = [f"  background({_colour(scene, 'sky', '#202020')});"]
    gy = None
    if "ground" in scene or "ground_y" in scene:
        if not ("ground" in scene and "ground_y" in scene):
            raise ValueError("scene.ground and scene.ground_y go together")
        gy = _num(scene, "ground_y", 0, 0, h, True)
        bg += ["  noStroke();", f"  fill({_colour(scene, 'ground')});", f"  rect(0, {gy}, WIDTH, HEIGHT - {gy});"]
    ax = json.dumps(_num(scene, "anchor_x", 0, -100000, 100000)) if "anchor_x" in scene else "WIDTH / 2"
    ay = json.dumps(_num(scene, "anchor_y", 0, -100000, 100000)) if "anchor_y" in scene else (str(gy) if gy is not None else "HEIGHT")
    sp = _num(scene, "speed", 0, -100000, 100000)
    wrap = scene.get("wrap", False)
    if not isinstance(wrap, bool):
        raise ValueError("scene.wrap must be true or false")
    x = f"{ax} + Math.floor({json.dumps(sp)} * t)" if sp else ax      # whole-pixel motion (rule stated in SCENE_HELP)
    if wrap:
        x = f"(({x}) % WIDTH + WIDTH) % WIDTH"
    block = "\n".join([f"const WIDTH = {w}, HEIGHT = {h};   // canvas size in px (pixel density 1)",
                       f"const SCALE = {sc};                   // sprite pixel -> SCALE x SCALE screen pixels",
                       "function drawBackground() {        // everything behind the sprite"] + bg +
                      ["}", "function spriteAnchor(t) {         // where the bottom-centre of the sprite canvas stands at time t (screen px)",
                       f"  return {{ x: {x}, y: {ay} }};", "}"])
    return block, "settings", []


def _sha_nofollow(p):
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _rel_nf(p):
    """workspace-relative name WITHOUT following a symlink at the final component (report the path the caller gave)"""
    d = CK._rel(S.WS, p.parent)
    return p.name if d == "." else f"{d}/{p.name}"


def _own_block(dst):
    """the current EDIT block of dst if dst is a regular file that is still this tool's own unedited copy, else None"""
    try:
        if not stat.S_ISREG(os.lstat(dst).st_mode) or WRITTEN.get(_rel_nf(dst)) != _sha_nofollow(dst):
            return None
        fd = os.open(dst, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as f:
            m = EDIT.search(f.read().decode("utf-8"))
        return m.group(2) if m else None
    except (OSError, UnicodeDecodeError):
        return None


def _place(dst, data, mode):
    """write `data` at dst only if absent or still this tool's own unedited copy. -> (status, line, why)"""
    rel, new = _rel_nf(dst), hashlib.sha256(data).hexdigest()
    try:
        st = os.lstat(dst)
    except FileNotFoundError:
        st = None
    cur = None
    if st is not None:
        if not stat.S_ISREG(st.st_mode):
            return "kept", f"kept {rel}: not a regular file (not followed, not touched)", "not_regular"
        cur = _sha_nofollow(dst)
        if cur == new:
            return "unchanged", f"reused {rel} (already this content)", None
        if WRITTEN.get(rel) != cur:
            return "kept", f"kept existing {rel} (not written by chain_start, or edited since): not overwritten", "existing"
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.parent / f".{dst.name}.{os.getpid()}.{time.time_ns()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fchmod(f.fileno(), mode)
            os.fsync(f.fileno())
        if st is None:
            try:
                os.link(tmp, dst)                      # no-clobber: fails if the file appeared meanwhile
            except FileExistsError:
                return "kept", f"kept {rel}: appeared during this call, not overwritten", "race"
            except OSError:
                fd2 = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
                with os.fdopen(fd2, "wb") as f:
                    f.write(data)
        else:
            st2 = os.lstat(dst)
            if (st2.st_ino, st2.st_dev) != (st.st_ino, st.st_dev) or _sha_nofollow(dst) != cur:
                return "kept", f"kept {rel}: changed during this call, not overwritten", "race"
            os.replace(tmp, dst)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
    WRITTEN[rel] = new
    if st is None:
        return "wrote", f"wrote {rel} (Studio template)", None
    return "replaced", f"replaced {rel} (this tool's own unedited copy)", None


def _templates(cfg, block, cc, lines, exporter, target):
    """chainkit.init's ap templates and substitutions, written by _place; sketch.js gets the scene block if given,
    else (if it is still this tool's own unedited copy) keeps its current EDIT block. A symlink at the caller's
    exporter / target path (which init resolves) is never written through."""
    T, E, Src, A = (S._abs(cfg[k]) for k in ("target", "exporter", "source", "asset"))
    gE, gT = (Path(x) if Path(x).is_absolute() else S.WS / x for x in (exporter, target))
    J = A.with_suffix(".json")
    p5 = CK.find_vendor(S.WS, "p5/p5.min.js") or CK.find_vendor(S.WS, "p5.min.js")
    cc["p5"] = p5
    if not p5:
        lines.append(f"{SETUP}: no vendored p5.min.js found under the workspace: fix the script tag in the page")
    page = {"__P5_URL__": p5 or "/vendor/p5/p5.min.js", "__PNG_REL__": CK._relpath(A, T.parent), "__JSON_REL__": CK._relpath(J, T.parent)}
    tpl = [(CK.TPL / "ap/export_atlas.sh", E, {"__SOURCE_REL__": CK._relpath(Src, E.parent), "__PNG_REL__": CK._relpath(A, E.parent),
                                                "__JSON_REL__": CK._relpath(J, E.parent)}, gE),
           (CK.TPL / "ap/game/index.html", T, page, gT), (CK.TPL / "ap/game/sketch.js", T.parent / "sketch.js", page, None)]
    for src, dst, sub, given in tpl:
        txt = src.read_text()
        for k, v in sub.items():
            txt = txt.replace(k, v)
        sketch = src.name == "sketch.js"
        use = block if block is not None else (_own_block(dst) if sketch else None)
        if sketch and use is not None:
            txt, n = EDIT.subn(lambda m: m.group(1) + use + m.group(3), txt, count=1)
            if n != 1:
                raise RuntimeError("template sketch.js has no EDIT block")
            if block is None:
                cc["edit_block_kept"] = True
        data = txt.encode()
        if given is not None and os.path.islink(given):
            rel = _rel_nf(given)
            status, line, why = "kept", f"kept {rel}: a symlink (not followed, not touched)", "not_regular"
        else:
            status, line, why = _place(dst, data, 0o755 if dst.suffix == ".sh" else 0o644)
            rel = _rel_nf(dst)
        cc[status].append(rel)
        if why:
            cc["kept_why"][rel] = why
        if status in ("wrote", "replaced"):          # read back what was written (no-follow) == intended bytes
            cc["checks"]["written_readback"] = cc["checks"].get("written_readback", True) and _sha_nofollow(dst) == hashlib.sha256(data).hexdigest()
        lines.append(f"{SETUP}: {line}")
        if sketch and block is not None:
            cc["scene_applied"] = status != "kept"
            lines.append(f"{SETUP}: scene ({cc['scene']}) written into the EDIT block of {rel}" if status != "kept" else
                         f"{SETUP}: scene NOT applied: {rel} was kept; edit its EDIT block yourself")
    if cc["wrote"] or cc["replaced"]:
        lines.append(f"{SETUP}: generic exporter + player in place (automatic; templates=false opts out); the art and the scene "
                     f"(EDIT block of {_rel_nf(T.parent / 'sketch.js')}, or scene=...) are yours")


def _lua(src, script):
    """the aseprite tool's script run (same save epilogue for the chain's source). -> (text, exit, changed)"""
    lua = S.TMP / f"chain_script_{time.time_ns()}.lua"
    lua.write_text(script + "\n-- studio: save the chain's source automatically\nlocal __s = app.activeSprite\n"
                   f"if __s and __s.filename == {json.dumps(str(src))} and __s.isModified then __s:saveAs(__s.filename) end\n")
    h0 = src.read_bytes()
    try:
        p = subprocess.run([CK.aseprite_bin(), "-b", str(src), "--script", str(lua)], cwd=S.WS, capture_output=True, text=True,
                           timeout=120, stdin=subprocess.DEVNULL)
        out, code = f"script exit {p.returncode}\n{(p.stdout + p.stderr)[-3000:]}", p.returncode
    except subprocess.TimeoutExpired:
        out, code = "script timed out after 120 s", "timeout"
    return out, code, src.read_bytes() != h0


def _pair_reloaded(view, lines, rec):
    """Call pair_blocks with its page preview forced to reload (the verification adapter's page_look(force_reload=True)); restored afterwards."""
    pl = S.page_look
    S.page_look = lambda path, times, camera, size, force_reload=False: pl(path, times, camera, size, True)
    try:
        return S.pair_blocks(view, lines, rec)
    finally:
        S.page_look = pl


def chain_start(source: str, exporter: str, target: str, asset: str | None = None, from_file: str | None = None,
                templates: Annotated[bool | None, Field(description=TEMPLATES_HELP)] = None,
                scene: Annotated[dict | None, Field(description=SCENE_HELP)] = None,
                script: Annotated[str | None, Field(description=SCRIPT_HELP)] = None):
    scene = S._maybe_json(scene)
    auto = templates is not False                      # omitted (None) or true -> automatic generic set-up
    cc = {"mode": "auto" if auto else "off", "templates_arg": "omitted" if templates is None else bool(templates),
          "scene_arg": "omitted" if scene is None else "given", "script_arg": "omitted" if script is None else "given",
          "templates": auto, "scene": ("js" if isinstance(scene, dict) and "js" in scene else "settings") if scene is not None else None,
          "scene_keys": sorted(scene) if isinstance(scene, dict) else None, "scene_args": scene, "script_chars": len(script or ""),
          "script_sha256": hashlib.sha256(script.encode()).hexdigest() if script else None,
          "wrote": [], "replaced": [], "unchanged": [], "kept": [], "kept_why": {}, "edit_block_kept": False,
          "scene_applied": False if scene is not None else None, "script_exit": None, "script_changed": None, "p5": None, "checks": {}}
    if not auto and scene is None and script is None:  # opt-out without extras: the verification adapter's chain_start, unchanged
        cc.update(path="verification chain_start (templates disabled)")
        PENDING["c_chain"] = cc
        try:
            return _V_CHAIN(source, exporter, target, asset, from_file)
        finally:
            PENDING.clear()
    t0 = time.time()
    rec = {"tool": "chain_start", "source": source, "exporter": exporter, "target": target, "asset": asset, "from_file": from_file}
    rec["c_chain"] = cc
    try:
        if scene is not None and not auto:
            raise ValueError("scene is written into the generic sketch.js: omit templates (or pass true) to use it; "
                             "with templates=false edit your own page instead")
        block, _, notes = scene_block(scene) if scene is not None else (None, None, [])
        if script is not None and not script.strip():
            raise ValueError("script is empty")
        lines, cfg = S.init(S.WS, source, exporter, target, asset, from_file)
        if script and not S._abs(cfg["source"]).is_file():
            raise ValueError(f"script needs the source {cfg['source']} to exist: give from_file or create it first")
        cc["checks"]["args_validated"] = True
    except ValueError as e:
        cc["checks"]["args_validated"] = False
        return S.err(rec, t0, e)
    try:
        if auto:
            lines = [x for x in lines if "this studio writes none" not in x]
            _templates(cfg, block, cc, lines, exporter, target)
            lines += [f"{SETUP}: {n}" for n in notes]
        if script:
            out, code, changed = _lua(S._abs(cfg["source"]), script)
            cc.update(script_exit=code, script_changed=changed)
            lines += [out] + ([f"(saved {cfg['source']} automatically)"] if changed else [])
        S._link.update(cfg=cfg, view=None)
        rec["sync"] = S.sync("chain_start")
        view = S.set_view()
        lines += [f"linked: every source edit through this studio now saves, runs {cfg['exporter']} and reloads {cfg['target']}"]
        if cc["wrote"] or cc["replaced"]:            # this call wrote set-up files: preview them fresh (never a page cached earlier, e.g. a 404)
            cc["page_reload"] = "forced (set-up files written by this call)"
            blocks = _pair_reloaded(view, lines, rec)
        else:
            blocks = S.pair_blocks(view, lines, rec)
    except Exception as e:  # noqa  (full detail back to the model and into the ledger)
        cc["exception"] = traceback.format_exc()[-2000:]
        return S.err(rec, t0, f"chain_start failed: {type(e).__name__}: {e}\n" + "\n".join(str(x) for x in lines[-20:]))
    return S.finish(rec, t0, blocks)


_tm = S.server._tool_manager
_order = list(_tm._tools)
del _tm._tools["chain_start"]
S.server.tool(name="chain_start", description=DESC, structured_output=False)(chain_start)
_new = {k: _tm._tools[k] for k in _order}
_tm._tools.clear()
_tm._tools.update(_new)
assert V_SENTENCE in _V_CHAIN.__doc__ and list(_tm._tools) == _order

if __name__ == "__main__":
    if S.SCHEMA_MODE:
        import asyncio
        print(json.dumps({"tools": [t.model_dump(mode="json", exclude_none=True) for t in asyncio.run(S.server.list_tools())]}))
        sys.exit(0)
    try:
        S.server.run()
    finally:
        SV._shutdown()
