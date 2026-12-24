# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""SoL-Studio MCP server (stdio, official `mcp` Python SDK low-level Server).

Resident engines behind three tools; every call that asks for a look returns ONE image in the same tool result.
The tool contract has one source of truth, ../schema/studio_tools.json: the listed tools, the argument validation
(jsonschema Draft 2020-12) and the dispatch table all come from that file.

Adapters (one call = action + optional look -> one time-labelled sheet, <= 1600 px):
- blender: ONE resident Blender 4.5 (`blender -b --factory-startup --python blender_server.py`), scene kept between calls.
  Looks render with Workbench, STUDIO light and TEXTURE colour;
  camera = a scene camera (t -> frame_start + t*fps) or a camera_path.json (nearest frame pose, sensor_fit VERTICAL).
- web: ONE resident headless Chromium (Playwright, SwiftShader WebGL). HTML pages (reload on workspace source
  change; look=true screenshot; timed look via window.renderAt).
- mujoco: ONE resident Python process (mujoco_server.py) holding model/data (and world for a world.py). Looks simulate a
  fresh copy; a world.py look replays its inputs/default.json, first model camera.
Environment: STUDIO_WORKSPACE, STUDIO_EVIDENCE_DIR, STUDIO_BLENDER, STUDIO_NODE, STUDIO_MJ_PYTHON (+ the runtime env).
STUDIO_ENGINE_TIMEOUT_S (default 900) bounds one Blender or MuJoCo request; STUDIO_WEB_TIMEOUT_S bounds one web request.
"""
import base64
import hashlib
import io
import json
import math
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from multiprocessing.connection import Client

import anyio
import jsonschema
import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from PIL import Image, ImageDraw, ImageFont

if __package__:
    from .browser_worker import BrowserWorker
else:
    from browser_worker import BrowserWorker

HERE = os.path.dirname(os.path.abspath(__file__))
RELEASE = os.path.dirname(HERE)
SCHEMA_PATH = os.path.join(RELEASE, 'schema', 'studio_tools.json')
VERSION = open(os.path.join(RELEASE, 'VERSION')).read().strip()
E = os.environ
WS = os.path.realpath(E.get('STUDIO_WORKSPACE') or os.getcwd())
EVDIR = os.path.realpath(E.get('STUDIO_EVIDENCE_DIR') or os.path.join(WS, '.studio'))
os.makedirs(EVDIR, exist_ok=True)
LEDGER = os.path.join(EVDIR, 'server.jsonl')
TMP = tempfile.mkdtemp(prefix='studio_', dir=E.get('TMPDIR'))
SCHEMA_BYTES = open(SCHEMA_PATH, 'rb').read()
SCHEMA = json.loads(SCHEMA_BYTES)
TOOLS = {t['name']: t for t in SCHEMA['tools']}
VALIDATORS = {n: jsonschema.Draft202012Validator(t['inputSchema']) for n, t in TOOLS.items()}
for _v in VALIDATORS.values():
    jsonschema.Draft202012Validator.check_schema(_v.schema)
MAX_SIDE = 1600
LABEL_H = 22
GAP = 6
LOCKS = {name: threading.Lock() for name in TOOLS}  # serialize each resident independently
T0 = time.time()
_bl = {'proc': None, 'conn': None}
_mj = {'proc': None, 'conn': None}


class ToolError(Exception):
    pass


def log(**o):
    try:
        with open(LEDGER, 'a') as f:
            f.write(json.dumps({'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                                'since_start_s': round(time.time() - T0, 3), 'pid': os.getpid(), **o}) + '\n')
    except OSError:
        pass


def wpath(p, must_exist=True):
    if not isinstance(p, str) or not p:
        raise ToolError('a workspace path is required')
    q = os.path.realpath(p if os.path.isabs(p) else os.path.join(WS, p))
    if q != WS and not q.startswith(WS + os.sep):
        raise ToolError(f'path must be inside the workspace {WS}')
    if must_exist and not os.path.exists(q):
        raise ToolError(f'no such file or directory: {p}')
    return q


def engine_env():
    env = {k: v for k, v in os.environ.items() if k not in ('PYTHONPATH', 'PYTHONNOUSERSITE')}
    return env


# ------------------------------------------------------------------------------------------------ image sheets
def _font():
    try:
        return ImageFont.load_default(size=15)
    except Exception:  # noqa
        return ImageFont.load_default()


def _fmt_t(t):
    return f't={t:.2f} s' if abs(t - round(t, 2)) < 1e-9 else f't={t:g} s'


def grid_dims(n):
    cols = n if n <= 4 else (3 if n in (5, 6, 9) else 4)
    return cols, math.ceil(n / cols)


def sheet(items, pixel_art=False):
    """items = [(PIL image, label)] -> ONE grid image (<= 4 columns, label band above each tile), <= MAX_SIDE px."""
    ims = [(i.convert('RGB'), lab) for i, lab in items]
    cols, rows = grid_dims(len(ims))
    fw, fh = max(i.width for i, _ in ims), max(i.height for i, _ in ims)
    tile_w = (MAX_SIDE - (cols - 1) * GAP) // cols
    tile_h = (MAX_SIDE - (rows - 1) * GAP) // rows - LABEL_H
    s = min(1.0, tile_w / fw, tile_h / fh)
    if s < 1:
        ims = [(i.resize((max(1, round(i.width * s)), max(1, round(i.height * s))),
                         Image.NEAREST if pixel_art else Image.LANCZOS), lab) for i, lab in ims]
        fw, fh = max(i.width for i, _ in ims), max(i.height for i, _ in ims)
    W, H = cols * fw + (cols - 1) * GAP, rows * (fh + LABEL_H) + (rows - 1) * GAP
    out = Image.new('RGB', (W, H), (255, 255, 255))
    dr, font = ImageDraw.Draw(out), _font()
    for k, (im, lab) in enumerate(ims):
        x, y = (k % cols) * (fw + GAP), (k // cols) * (fh + LABEL_H + GAP)
        dr.rectangle([x, y, x + fw - 1, y + LABEL_H - 1], fill=(30, 30, 30))
        dr.text((x + 6, y + 3), lab, fill=(255, 255, 255), font=font)
        out.paste(im, (x, y + LABEL_H))
    buf = io.BytesIO()
    out.save(buf, 'PNG')
    data = buf.getvalue()
    return types.ImageContent(type='image', mimeType='image/png', data=base64.b64encode(data).decode()), \
        {'w': out.width, 'h': out.height, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def text(s):
    return types.TextContent(type='text', text=s)


# ------------------------------------------------------------------------------------------------ resident engines
ENGINE_TIMEOUT_S = float(E.get('STUDIO_ENGINE_TIMEOUT_S') or 900)   # one Blender or MuJoCo request (w01 also uses 900 s)


def stop_engine(st):
    """Stop a resident engine and forget it: the next call starts a fresh one and shutdown() has nothing left over."""
    p, c = st['proc'], st['conn']
    st['proc'] = st['conn'] = None
    if c is not None:
        try:
            c.close()
        except Exception:  # noqa
            pass
    if p is not None and p.poll() is None:
        p.kill()
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass


def engine_call(st, name, connect, req):
    """One request to a resident engine, waiting at most ENGINE_TIMEOUT_S. A timeout or a broken connection stops the
    engine, so a runaway script can neither hold the tool's lock forever nor leave a process behind."""
    try:
        c = connect()
        c.send(req)
        if not c.poll(ENGINE_TIMEOUT_S):
            raise TimeoutError(f'no reply in {ENGINE_TIMEOUT_S:g} s (STUDIO_ENGINE_TIMEOUT_S); the {name} session was '
                               f'stopped and its scene state is lost; the next call starts a fresh session')
        return c.recv()
    except ToolError:
        raise
    except Exception as e:  # noqa
        stop_engine(st)
        raise ToolError(f'resident {name} error: {e!r}')


# ------------------------------------------------------------------------------------------------ blender
def blender_conn():
    p = _bl['proc']
    if p is None or p.poll() is not None:
        addr_file = os.path.join(TMP, 'blender.addr')
        if os.path.exists(addr_file):
            os.unlink(addr_file)
        key = secrets.token_hex(16)
        with open(os.path.join(EVDIR, 'blender_resident.log'), 'a') as logf:
            _bl['proc'] = subprocess.Popen([E.get('STUDIO_BLENDER') or 'blender', '-b', '--factory-startup', '--python',
                                            os.path.join(HERE, 'blender_server.py'), '--', addr_file, key],
                                           stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=WS,
                                           env=engine_env())
        log(event='engine_start', engine='blender', pid=_bl['proc'].pid)
        for _ in range(1800):
            if os.path.exists(addr_file):
                break
            if _bl['proc'].poll() is not None:
                raise ToolError('resident Blender exited during start (see blender_resident.log in the evidence dir)')
            time.sleep(0.05)
        else:
            stop_engine(_bl)
            raise ToolError('resident Blender did not start in 90 s (see blender_resident.log in the evidence dir)')
        host, port = open(addr_file).read().split(':')
        _bl['conn'] = Client((host, int(port)), authkey=bytes.fromhex(key))
    return _bl['conn']


def t_blender(a):
    code, file, look = a.get('code') or '', a.get('file'), a.get('look')
    req = {'cwd': WS, 'code': code or None}
    if file:
        req['open'] = wpath(file)
    pngs = []
    if look:
        cam = look.get('camera')
        if cam and cam.lower().endswith('.json'):
            req['camera_path'] = wpath(cam)
        else:
            req['camera'] = cam
        stamp = int(time.time() * 1000)
        pngs = [os.path.join(TMP, f'bl_{stamp}_{i}.png') for i in range(len(look['times']))]
        req['shots'] = [{'t': float(t), 'png': p} for t, p in zip(look['times'], pngs)]
        req['res'] = look.get('size')
    r = engine_call(_bl, 'Blender', blender_conn, req)
    info = r.get('info') or {}
    lines = list(r.get('notes') or []) + ([r['text'].rstrip()] if r.get('text') else []) + ([] if r.get('ok') else ['[error]'])
    lines.append(json.dumps({k: info.get(k) for k in ('file', 'unsaved_changes', 'cameras', 'camera', 'resolution', 'frames')
                             if k in info}))
    blocks = [text('\n'.join(lines))]
    meta = {'ok': bool(r.get('ok')), 'engine_secs': r.get('secs'), 'camera': info.get('camera')}
    if r.get('ok') and look:
        tiles = [(Image.open(p), f"{_fmt_t(s['t'])} | {info.get('camera')}") for s, p in zip(req['shots'], pngs) if os.path.exists(p)]
        if tiles:
            img, im = sheet(tiles)
            blocks.append(img)
            meta['image'] = im
            meta['frames'] = len(tiles)
    return blocks, meta


# ------------------------------------------------------------------------------------------------ web
browser = BrowserWorker(WS, TMP, EVDIR, engine_env(),
                        on_start=lambda pid: log(event='engine_start', engine='chromium', pid=pid))


def web_call(req):
    try:
        return browser.call(req)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ToolError(str(exc)) from exc


def t_web(a):
    path, look, size = a['path'], a.get('look', True), a.get('size')
    # html page
    times = crop = cam = None
    if isinstance(look, dict):
        times = [float(t) for t in look.get('times') or []]
        if not times:
            raise ToolError('look.times is required for a timed look (or pass look=true for a screenshot)')
        cam, crop = look.get('camera'), look.get('crop')
        if crop is not None and not (crop[2] > 0 and crop[3] > 0):
            raise ToolError('crop must be [x, y, w, h] with w, h > 0')
    req = {'id': time.time_ns() // 1000000, 'path': os.path.relpath(wpath(path), WS),
           'size': size or [960, 600], 'wait_for': a.get('wait_for'), 'js': a.get('js'),
           'look': ({'times': times, 'camera': cam} if times else bool(look)), 'timeout_s': 30}
    r = web_call(req)
    changed = r.get('changed', [])
    txt = {k: r.get(k) for k in ('ok', 'errors', 'console', 'js_result', 'camera_used', 'canvas') if r.get(k) not in (None, [], '')}
    txt['page'] = ('reloaded' + (f" (changed: {', '.join(changed[:6])}{' ...' if len(changed) > 6 else ''})" if changed else '')) \
        if r.get('reloaded') else 'kept (no source change)'
    tiles = []
    camlab = (r.get('camera_used') or '').split(' ')[0]
    items = [(f['png'], _fmt_t(f['t']) + (f' | {camlab}' if camlab else '')) for f in (r.get('frames') or [])] if times \
        else ([(r['png'], 'screenshot')] if r.get('png') else [])
    for p, lab in (items if r.get('ok') else []):
        im = Image.open(p).convert('RGB')
        if crop:
            x, y, w, h = (int(v) for v in crop)
            im = im.crop((x, y, x + w, y + h))
            k = max(1, math.ceil(240 / max(w, h)))
            if k > 1:
                im = im.resize((im.width * k, im.height * k), Image.NEAREST)
                lab += f' | crop x{k}'
        tiles.append((im, lab))
    blocks = [text(json.dumps(txt, ensure_ascii=False)[:6000])]
    meta = {'ok': bool(r.get('ok')), 'reloaded': bool(r.get('reloaded')), 'frames': len(tiles)}
    if tiles:
        img, im = sheet(tiles, pixel_art=bool(crop))
        blocks.append(img)
        meta['image'] = im
    return blocks, meta


# ------------------------------------------------------------------------------------------------ mujoco
def mj_conn():
    p = _mj['proc']
    if p is None or p.poll() is not None:
        addr_file = os.path.join(TMP, 'mujoco.addr')
        if os.path.exists(addr_file):
            os.unlink(addr_file)
        key = secrets.token_hex(16)
        with open(os.path.join(EVDIR, 'mujoco_resident.log'), 'a') as logf:
            _mj['proc'] = subprocess.Popen([E.get('STUDIO_MJ_PYTHON') or sys.executable, '-u', os.path.join(HERE, 'mujoco_server.py'), addr_file, key],
                                           stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=WS, env=engine_env())
        log(event='engine_start', engine='mujoco', pid=_mj['proc'].pid)
        for _ in range(1800):
            if os.path.exists(addr_file):
                break
            if _mj['proc'].poll() is not None:
                raise ToolError('resident MuJoCo process exited during start (see mujoco_resident.log in the evidence dir)')
            time.sleep(0.05)
        else:
            stop_engine(_mj)
            raise ToolError('resident MuJoCo process did not start in 90 s (see mujoco_resident.log in the evidence dir)')
        host, port = open(addr_file).read().split(':')
        _mj['conn'] = Client((host, int(port)), authkey=bytes.fromhex(key))
    return _mj['conn']


def t_mujoco(a):
    model, code, look = a.get('model'), a.get('code'), a.get('look')
    if model:
        wpath(model)
    r = engine_call(_mj, 'MuJoCo', mj_conn, {'cwd': WS, 'model': model, 'code': code, 'look': look, 'tmp': TMP})
    lines = []
    if r.get('loaded'):
        lines.append(r['loaded'] + ' ' + json.dumps(r.get('model_info')))
    elif model:
        lines.append(f'model unchanged ({model})')
    if r.get('text'):
        lines.append(r['text'].rstrip())
    if not r['ok']:
        lines.append(f"[error] {r.get('error')}")
    meta = {'ok': bool(r['ok']), 'engine_secs': r.get('secs'), 'camera': r.get('camera_used'), 'reloaded': bool(r.get('loaded')),
            'world': r.get('world_mode')}
    blocks = []
    if r['ok'] and r.get('frames'):
        lines.append(f"camera: {r['camera_used']}" + (' (default free camera)' if r['camera_used'] == 'free' else ''))
        if r.get('replay'):
            lines.append(r['replay'])
        lines += [f['line'] for f in r['frames']]
        shown = [(Image.open(f['file']), f"{_fmt_t(f['t'])} | {r['camera_used']}") for f in r['frames'] if f.get('file')]
        if shown:
            img, im = sheet(shown)
            blocks.append(img)
            meta['image'] = im
            meta['frames'] = len(shown)
    blocks.insert(0, text('\n'.join(lines) or 'ok'))
    return blocks, meta


DISPATCH = {'blender': t_blender, 'web': t_web, 'mujoco': t_mujoco}
assert set(DISPATCH) == set(TOOLS), 'dispatch table must equal the schema tools'
server = Server(SCHEMA.get('server', 'sol-studio'), version=VERSION)
SEQ = {'n': 0}


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return [types.Tool(name=t['name'], description=t['description'], inputSchema=t['inputSchema']) for t in SCHEMA['tools']]


def _run(name, a):
    with LOCKS[name]:
        return DISPATCH[name](a)


@server.call_tool(validate_input=False)   # validated below against the same schema file (one source of truth)
async def call_tool(name: str, arguments: dict):
    SEQ['n'] += 1
    n = SEQ['n']
    t0 = time.time()
    a = arguments or {}
    if name not in TOOLS:
        log(event='call_error', n=n, tool=name, error='unknown tool')
        raise ToolError(f'unknown tool {name}')
    errs = sorted(VALIDATORS[name].iter_errors(a), key=lambda e: list(e.path))
    if errs:
        msg = '; '.join(f"{'/'.join(map(str, e.path)) or '(arguments)'}: {e.message}" for e in errs[:4])
        log(event='call_rejected', n=n, tool=name, error=msg[:500])
        raise ToolError('invalid arguments: ' + msg)
    try:
        blocks, meta = await anyio.to_thread.run_sync(_run, name, a)
    except ToolError as e:
        log(event='call_error', n=n, tool=name, error=str(e)[:500], secs=round(time.time() - t0, 3))
        raise
    except Exception as e:  # noqa
        log(event='call_error', n=n, tool=name, error=repr(e)[:500], secs=round(time.time() - t0, 3))
        raise ToolError(f'{name} failed: {e!r}')
    n_img = sum(1 for b in blocks if getattr(b, 'type', None) == 'image')
    log(event='call_end', n=n, tool=name, secs=round(time.time() - t0, 3), n_images=n_img,
        look=bool(a.get('look')), args_keys=sorted(a), **{k: v for k, v in meta.items()})
    if not meta.get('ok'):
        raise ToolError('\n'.join(b.text for b in blocks if b.type == 'text'))
    return blocks


async def main():
    log(event='server_start', version=VERSION, workspace=WS, python=sys.executable, tools=list(TOOLS),
        schema_sha256=hashlib.sha256(SCHEMA_BYTES).hexdigest(), tmp=TMP)
    async with stdio_server() as (r, w):
        await server.run(r, w, server.create_initialization_options())


def shutdown():
    for st in (_bl, _mj):
        try:
            if st['conn'] is not None:
                st['conn'].send({'op': 'quit'})
        except Exception:  # noqa
            pass
    browser.close()
    for p in (_bl['proc'], _mj['proc']):
        if p is not None and p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=5)
            except Exception:  # noqa
                try:
                    p.kill()
                except Exception:  # noqa
                    pass
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == '__main__':
    import signal

    def _on_term(signum, frame):
        shutdown()
        log(event='server_exit', reason=f'signal_{signum}')
        os._exit(0)
    signal.signal(signal.SIGTERM, _on_term)
    signal.signal(signal.SIGHUP, _on_term)
    try:
        anyio.run(main)
    finally:
        shutdown()
        log(event='server_exit', reason='stdin_closed_or_returned')
