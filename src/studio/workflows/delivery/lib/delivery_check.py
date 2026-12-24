# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""delivery_check: one batch of read-only checks on delivered files (.xlsx, .pdf, offline .html) -> one compact JSON.

Host-side adapter of the optional Studio tool `delivery_check` (no agent-visible command). Python stdlib only.
Engines (all existing installs, called as subprocesses; nothing is re-implemented here):
- .xlsx: the released, unchanged workbook-check-2 command (`--request JSON`), i.e. the same engine as the
  workbook_check tool: stored values from the file's XML, or a LibreOffice recalculation of a temporary copy.
- .pdf: poppler pdfinfo + pdftotext.
- .html/.htm: Chromium headless shell driven by Playwright (html_probe.cjs next to this file), offline.
Every check result carries the file, its sha256 (checked unchanged afterwards), the backend and a status; problems are
typed errors. No timestamps, temp paths, PIDs or hosts appear in the result, so repeated calls give identical text.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
import zipfile

VERSION = 'delivery-check-1'
WORKBOOK_CLI = os.path.realpath(os.path.join(os.path.dirname(__file__), '../../workbook/bin/workbook-check'))
PDFINFO = shutil.which('pdfinfo') or 'pdfinfo'
PDFTOTEXT = shutil.which('pdftotext') or 'pdftotext'
NODE = os.environ.get('STUDIO_NODE') or 'node'
PLAYWRIGHT = os.environ.get('STUDIO_PW_MODULE') or 'playwright'
CHROMIUM = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH')
CHROMIUM_LD = os.environ.get('LD_LIBRARY_PATH', '')
PROBE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'html_probe.cjs')

MAX_CHECKS = 20
MAX_BYTES = 50 << 20
MAX_PAGES_TEXT = 10
PAGE_TEXT_CHARS = 3000
MAX_MATCHES = 10
MAX_ACTIONS = 30
MAX_READS = 30
ID_RE = re.compile(r'^[A-Za-z0-9_.-]{1,32}$')
TYPES = {'.xlsx': 'xlsx', '.pdf': 'pdf', '.html': 'html', '.htm': 'html'}
FIELDS = {'xlsx': {'cells', 'set', 'recalc'}, 'pdf': {'find', 'match', 'pages'}, 'html': {'actions', 'read'}}
ACTIONS = {'click': (), 'fill': ('value',), 'select': ('value',), 'check': (), 'uncheck': (), 'press': ('key',),
           'hover': ()}
SECRET_WORDS = ('KEY', 'TOKEN', 'SECRET', 'PASSW', 'AUTH', 'COOKIE')

DOC = """Run several read-only checks on delivered files in ONE call (optional helper). Files are checked as they are
now: nothing is modified and no build is run.
checks: list of {"id": short name (optional; default c1, c2, ...), "file": workspace-relative path, + options}:
- .xlsx  (same engine as workbook_check) "cells": ["Sheet1!B2", "Sheet1!A1:C3"] -> formula and stored value;
  "recalc": true -> LibreOffice recalculates a temporary copy (also lists error cells); "set": {"Sheet1!B2": 5}
  -> what-if edits on the temporary copy, then recalc. File only: sheet overview.
- .pdf   always page count, page size, title; "find": ["text", ...] -> pages containing each text (case and spacing
  ignored); "match": "regex" -> matches (group 1 if any) with page; "pages": [1, 2] -> those pages' text.
- .html/.htm  opened offline in headless Chromium (internet blocked, only workspace files load). "actions": steps done
  in order like a user, on the first element matching a CSS/Playwright selector (e.g. "#id", "button:visible",
  "text=Next"): {"click": sel}, {"fill": sel,
  "value": "..."}, {"select": sel, "value": "..."}, {"check": sel}, {"uncheck": sel}, {"press": sel, "key": "Enter"},
  {"hover": sel}, {"wait": ms}; "read": [sel, ...] -> after the actions: count, visible count and the text (form
  fields: value) of the first matches. Title, script errors, missing local files and blocked requests always listed.
equal (optional): groups of "id:key" references that should hold the same value, e.g.
  [["c1:Sheet1!B2", "c2:match", "c3:#total"]]. key: a cell (xlsx), match / match.N / pages / title (pdf), a read
  selector / title (html). Compared as numbers when all parse as numbers ($ , % and spaces ignored; to the precision
  shown in text), else as text with spacing normalised. A reference that has no value gives error unresolved.
Result: compact JSON; per check: id, file, sha256, backend, status ok|error (error: {type, message}) and the values.
Error types: missing_file, outside_workspace, unsupported_type, corrupt_file, bad_request, selector_not_found,
not_interactable, engine_error, timeout."""


class CheckError(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind, self.message = kind, message


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(',', ':'))


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def clean_env(extra=None):
    env = {k: v for k, v in os.environ.items() if not any(w in k.upper() for w in SECRET_WORDS)}
    env.update(extra or {})
    return env


def scrub(text, ws, limit=300):
    text = (text or '').replace(ws, '<workspace>')
    return text.strip()[:limit]


def err(kind, message):
    return {'type': kind, 'message': message}


# ------------------------------------------------------------------------------------------------ request parsing
def parse_checks(ws, checks):
    """Validate the call; returns (list of check dicts with resolved paths, None) or (None, top-level error)."""
    if not isinstance(checks, list) or not checks:
        return None, err('bad_request', 'checks must be a non-empty list of {"file": ..., ...} objects')
    if len(checks) > MAX_CHECKS:
        return None, err('bad_request', f'at most {MAX_CHECKS} checks per call')
    out, seen = [], set()
    for i, c in enumerate(checks, 1):
        cid = c.get('id', f'c{i}') if isinstance(c, dict) else f'c{i}'
        if not isinstance(cid, str) or not ID_RE.match(cid):
            return None, err('bad_request', f'check {i}: id must be 1-32 letters, digits, _ . -')
        if cid in seen:
            return None, err('bad_request', f'duplicate check id: {cid}')
        seen.add(cid)
        out.append(prepare(ws, cid, c))
    return out, None


def prepare(ws, cid, c):
    r = {'id': cid}
    if not isinstance(c, dict):
        r['error'] = err('bad_request', 'each check must be an object {"file": ..., ...}')
        return r
    f = c.get('file')
    if not isinstance(f, str) or not f.strip():
        r['error'] = err('bad_request', 'file is required (a workspace-relative path)')
        return r
    r['file'] = f
    kind = TYPES.get(os.path.splitext(f)[1].lower())
    if kind:
        r['type'] = kind
    p = os.path.realpath(os.path.join(ws, f))
    if not p.startswith(ws + os.sep):
        r['error'] = err('outside_workspace', 'file must be inside the workspace')
        return r
    if not os.path.isfile(p):
        r['error'] = err('missing_file', f'no such file: {f}')
        return r
    r['_path'] = p
    r['sha256'] = sha256(p)
    if not kind:
        r['error'] = err('unsupported_type', 'supported: .xlsx, .pdf, .html, .htm')
        return r
    if os.path.getsize(p) > MAX_BYTES:
        r['error'] = err('bad_request', 'file is larger than 50 MB')
        return r
    opts = {k: v for k, v in c.items() if k not in ('id', 'file')}
    extra = sorted(set(opts) - FIELDS[kind])
    if extra:
        r['error'] = err('bad_request', f'unknown option(s) for .{kind}: {", ".join(extra)} '
                                        f'(allowed: {", ".join(sorted(FIELDS[kind]))})')
        return r
    try:
        r['_opts'] = {'xlsx': opts_xlsx, 'pdf': opts_pdf, 'html': opts_html}[kind](opts)
    except CheckError as e:
        r['error'] = err(e.kind, e.message)
    return r


def opts_xlsx(o):
    return o   # validated by workbook-check itself (its errors come back as bad_request)


def opts_pdf(o):
    find = o.get('find', [])
    if isinstance(find, str):
        find = [find]
    if not isinstance(find, list) or not all(isinstance(t, str) and t.strip() for t in find) or len(find) > 30:
        raise CheckError('bad_request', 'find must be a list of (at most 30) non-empty texts')
    rx = o.get('match')
    if rx is not None:
        if not isinstance(rx, str) or not rx:
            raise CheckError('bad_request', 'match must be a regular expression string')
        try:
            rx = re.compile(rx)
        except re.error as e:
            raise CheckError('bad_request', f'match is not a valid regular expression: {e}')
    pages = o.get('pages', [])
    if isinstance(pages, int):
        pages = [pages]
    if (not isinstance(pages, list) or len(pages) > MAX_PAGES_TEXT
            or not all(isinstance(n, int) and not isinstance(n, bool) and n >= 1 for n in pages)):
        raise CheckError('bad_request', f'pages must be a list of (at most {MAX_PAGES_TEXT}) page numbers >= 1')
    return {'find': find, 'match': rx, 'pages': pages}


def opts_html(o):
    acts = o.get('actions', [])
    if not isinstance(acts, list) or len(acts) > MAX_ACTIONS:
        raise CheckError('bad_request', f'actions must be a list of at most {MAX_ACTIONS} steps')
    steps = []
    for j, a in enumerate(acts, 1):
        if not isinstance(a, dict):
            raise CheckError('bad_request', f'action {j}: must be an object such as {{"click": "#id"}}')
        verbs = [k for k in a if k in ACTIONS or k == 'wait']
        if len(verbs) != 1:
            raise CheckError('bad_request', f'action {j}: exactly one of {", ".join(list(ACTIONS) + ["wait"])}')
        v = verbs[0]
        allowed = {v} | set(ACTIONS.get(v, ()))
        if set(a) - allowed:
            raise CheckError('bad_request', f'action {j}: unexpected field(s) {", ".join(sorted(set(a) - allowed))}')
        if v == 'wait':
            if not isinstance(a[v], (int, float)) or isinstance(a[v], bool) or not 0 <= a[v] <= 5000:
                raise CheckError('bad_request', f'action {j}: wait is milliseconds (0-5000)')
            steps.append({'wait': a[v]})
            continue
        if not isinstance(a[v], str) or not a[v].strip():
            raise CheckError('bad_request', f'action {j}: {v} needs a selector string')
        s = {'do': v, 'sel': a[v]}
        for k in ACTIONS[v]:
            if k not in a or not isinstance(a[k], (str, int, float)) or isinstance(a[k], bool):
                raise CheckError('bad_request', f'action {j}: {v} needs "{k}" (text)')
            s[k] = str(a[k])
        steps.append(s)
    reads = o.get('read', [])
    if isinstance(reads, str):
        reads = [reads]
    if (not isinstance(reads, list) or len(reads) > MAX_READS
            or not all(isinstance(s, str) and s.strip() for s in reads)):
        raise CheckError('bad_request', f'read must be a list of (at most {MAX_READS}) selectors')
    return {'actions': steps, 'read': reads}


# ------------------------------------------------------------------------------------------------ xlsx
_LO = None


def lo_backend():
    global _LO
    if _LO is None:
        _LO = 'LibreOffice headless'
        try:
            exe = os.environ.get('STUDIO_SOFFICE') or 'soffice'
            version = subprocess.run([exe, '--headless', '--version'], capture_output=True, text=True, env=clean_env(),
                                     stdin=subprocess.DEVNULL, timeout=30)
            match = re.search(r'LibreOffice(?:Dev)? [0-9.a-zA-Z]+', version.stdout)
            if match:
                _LO = match.group() + ' headless'
        except (OSError, subprocess.SubprocessError):
            pass
    return _LO


def run_xlsx(ws, r):
    req = {'file': r['file']}
    req.update(r['_opts'])
    try:
        p = subprocess.run([WORKBOOK_CLI, '--request', dumps(req)], cwd=ws, env=clean_env(), capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=600)
    except subprocess.TimeoutExpired:
        raise CheckError('timeout', 'workbook-check did not finish within 600 s')
    try:
        res = json.loads(p.stdout.decode('utf-8'))
    except ValueError:
        tail = [l for l in p.stderr.decode('utf-8', 'replace').splitlines() if l.strip()]
        raise CheckError('engine_error', 'workbook-check gave no result: ' +
                         scrub(tail[-1] if tail else f'exit {p.returncode}', ws))
    mode = res.get('mode')
    engine = mode in ('recalc', 'set') or (mode is None and ('set' in req or req.get('recalc')))
    r['backend'] = res.get('tool', 'workbook-check') + (' + ' + lo_backend() if engine else '')
    if not res.get('ok'):
        msg = res.get('error', '')
        if msg.startswith(('cannot process the workbook', 'not an .xlsx workbook', 'the workbook has no worksheets',
                           'unexpected worksheet XML')) or re.match(r"sheet .*: worksheet part .* is missing", msg):
            kind = 'corrupt_file'
        elif msg.startswith('LibreOffice'):
            kind = 'engine_error'
        else:
            kind = 'bad_request'
        raise CheckError(kind, scrub(msg, ws, 600))
    if res.get('sha256') and res['sha256'] != r['sha256']:
        raise CheckError('engine_error', 'workbook-check read different bytes than this check')
    r['mode'] = mode
    if mode != 'overview':
        r['values'] = 'stored' if mode == 'read' else 'recalculated'
    for k, v in res.items():
        if k not in ('ok', 'tool', 'file', 'sha256', 'mode', 'values'):
            r[k] = v


# ------------------------------------------------------------------------------------------------ pdf
_POPPLER = None


def poppler_backend():
    global _POPPLER
    if _POPPLER is None:
        try:
            p = subprocess.run([PDFINFO, '-v'], capture_output=True, timeout=30, env=clean_env())
            m = re.search(r'version (\S+)', (p.stderr + p.stdout).decode('utf-8', 'replace'))
            _POPPLER = f'poppler {m.group(1)} pdfinfo+pdftotext' if m else 'poppler pdfinfo+pdftotext'
        except (OSError, subprocess.TimeoutExpired):
            _POPPLER = 'poppler pdfinfo+pdftotext'
    return _POPPLER


def norm(s):
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', s)).strip()


def run_pdf(ws, r):
    r['backend'] = poppler_backend()
    path, o = r['_path'], r['_opts']
    with open(path, 'rb') as f:
        head = f.read(1024)
    if b'%PDF-' not in head:
        raise CheckError('corrupt_file', 'not a PDF (no %PDF- header)')
    try:
        p = subprocess.run([PDFINFO, path], capture_output=True, timeout=60, env=clean_env(),
                           stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise CheckError('timeout', 'pdfinfo did not finish within 60 s')
    out = p.stdout.decode('utf-8', 'replace')
    info = dict(re.findall(r'^([A-Za-z ]+):\s*(.*?)\s*$', out, re.M))
    if p.returncode != 0 or 'Pages' not in info:
        e = [l for l in p.stderr.decode('utf-8', 'replace').splitlines() if l.strip()]
        raise CheckError('corrupt_file', 'pdfinfo cannot read it: ' + scrub(e[0] if e else f'exit {p.returncode}', ws))
    n = int(info['Pages'])
    r['pages'] = n
    if info.get('Page size'):
        r['page_size'] = info['Page size']
    r['title'] = info.get('Title', '')
    try:
        p = subprocess.run([PDFTOTEXT, '-enc', 'UTF-8', path, '-'], capture_output=True, timeout=120,
                           env=clean_env(), stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise CheckError('timeout', 'pdftotext did not finish within 120 s')
    if p.returncode != 0:
        e = [l for l in p.stderr.decode('utf-8', 'replace').splitlines() if l.strip()]
        raise CheckError('corrupt_file', 'pdftotext cannot read it: ' + scrub(e[0] if e else f'exit {p.returncode}', ws))
    pages = [norm(t) for t in p.stdout.decode('utf-8', 'replace').split('\f')][:n]
    pages += [''] * (n - len(pages))
    r['text_chars'] = sum(len(t) for t in pages)
    if o['find']:
        low = [t.casefold() for t in pages]
        r['found'] = {t: [i + 1 for i, x in enumerate(low) if norm(t).casefold() in x] for t in o['find']}
    if o['match'] is not None:
        ms = []
        for i, t in enumerate(pages):
            for m in o['match'].finditer(t):
                ms.append({'page': i + 1, 'text': m.group(1) if o['match'].groups else m.group(0)})
                if len(ms) >= MAX_MATCHES:
                    break
            if len(ms) >= MAX_MATCHES:
                break
        r['matches'] = ms
    if o['pages']:
        r['text'] = {}
        for k in o['pages']:
            if k <= n:
                t = pages[k - 1]
                r['text'][str(k)] = t[:PAGE_TEXT_CHARS] + (' [...]' if len(t) > PAGE_TEXT_CHARS else '')
        bad = [k for k in o['pages'] if k > n]
        if bad:
            raise CheckError('bad_request', f'page(s) {", ".join(map(str, bad))} out of range (the PDF has {n})')


# ------------------------------------------------------------------------------------------------ html
def probe_error(stderr, rc):
    """The error line of a crashed node process (not its trailing 'Node.js vX' line)."""
    lines = [l.strip() for l in stderr.splitlines() if l.strip() and not l.strip().startswith(('at ', 'Node.js v'))]
    err = [l for l in lines if re.match(r'^\w*(Error|Exception)\b|^Error:', l)]
    return (err or lines or [f'exit {rc}'])[0]


def run_html_batch(ws, items):
    """All html checks of one call in one Chromium (fresh context each). Fills each item's result in place."""
    req = {'ws': ws, 'playwright': PLAYWRIGHT, 'exe': CHROMIUM, 'ld': CHROMIUM_LD,
           'checks': [{'id': r['id'], 'path': r['_path'], **r['_opts']} for r in items]}
    tmp = tempfile.mkdtemp(prefix='dck_')
    budget = 60 + 30 * len(items)
    try:
        p = subprocess.run([NODE, PROBE], input=dumps(req).encode(), capture_output=True, timeout=budget, cwd=tmp,
                           env=clean_env({'TMPDIR': tmp, 'HOME': tmp, 'XDG_CONFIG_HOME': tmp, 'XDG_CACHE_HOME': tmp}))
        rc, out, se = p.returncode, p.stdout.decode('utf-8', 'replace'), p.stderr.decode('utf-8', 'replace')
    except subprocess.TimeoutExpired:
        rc, out, se = 'timeout', '', ''
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    try:
        res = json.loads(out)
    except ValueError:
        res = {'fatal': {'type': 'timeout' if rc == 'timeout' else 'engine_error',
                         'message': (f'browser check did not finish within {budget} s' if rc == 'timeout' else
                                     'browser probe failed: ' + scrub(probe_error(se, rc), ws, 300))}}
    backend = 'Chromium headless shell' + (f' {res["browser"]}' if res.get('browser') else '') + \
        (f' via Playwright {res["playwright"]}' if res.get('playwright') else '')
    for r in items:
        r['backend'] = backend
        got = (res.get('results') or {}).get(r['id'])
        if got is None:
            f = res.get('fatal') or {'type': 'engine_error', 'message': 'no result from the browser probe'}
            r['error'] = {'type': f['type'], 'message': scrub(f['message'], ws)}
            continue
        e = got.pop('error', None)
        r.update(got)
        if e:
            r['error'] = {'type': e['type'], 'message': scrub(e['message'], ws)}


# ------------------------------------------------------------------------------------------------ equality
SEP = '[,   ]'          # thousands separators: comma, (no-break / narrow no-break) space
CUR = '[$€£¥]'     # $ EUR GBP YEN
MINUS = ('-', '−')
NUM = re.compile(r'^(\()?([-+−]?)\s*(?:' + CUR + r'\s*)?([-+−]?)(\d{1,3}(?:' + SEP + r'\d{3})+|\d+)?'
                 r'(\.\d+)?\s*(%)?\s*(?:' + CUR + r')?(\))?$')


def as_number(v):
    """-> (value, decimals shown in the text, or None for a stored number) or None if v is not a number.
    Accepts e.g. 1234, "1,234.50", "$1,234", "-$5", "(5.00)", "12.5%" (= 0.125), "3 EUR-sign"."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v), None
    m = NUM.match(str(v).strip())
    if (not m or not (m.group(4) or m.group(5)) or bool(m.group(1)) != bool(m.group(7))
            or (m.group(2) and m.group(3))):
        return None
    x = float(re.sub(SEP, '', m.group(4) or '0') + (m.group(5) or ''))
    d = len(m.group(5)) - 1 if m.group(5) else 0
    if m.group(1) or (m.group(2) or m.group(3)) in MINUS:
        x = -x
    if m.group(6):
        x, d = x / 100, d + 2
    return x, d


def lookup(results, ref):
    if not isinstance(ref, str) or ':' not in ref:
        raise CheckError('bad_request', f'{ref!r}: references are "id:key"')
    cid, key = ref.split(':', 1)
    r = results.get(cid)
    if r is None:
        raise CheckError('bad_request', f'{ref}: no check with id {cid}')
    if r.get('status') != 'ok':
        raise CheckError('unresolved', f'{ref}: check {cid} has an error')
    t = r.get('type')
    if t == 'xlsx':
        def canon(x):
            x = x.replace('$', '').strip()
            if '!' in x:
                sh, a = x.rsplit('!', 1)
                return sh.strip("'").replace("''", "'").casefold(), a.upper()
            return None, x.upper()
        ks, ka = canon(key)
        hits = []
        for c in r.get('cells', []):
            cs, ca = canon(c['cell'])
            if ca == ka and (ks is None or cs == ks):
                hits.append(c)
        if len(hits) != 1:
            raise CheckError('unresolved', f'{ref}: ' + ('cell not among the requested cells' if not hits else
                                                         'ambiguous cell; add the sheet name'))
        c = hits[0]
        return c.get('error', c.get('value'))
    if t == 'pdf':
        if key == 'pages':
            return r.get('pages')
        if key == 'title':
            return r.get('title')
        m = re.fullmatch(r'match(?:\.(\d+))?', key)
        if m:
            k = int(m.group(1) or 1)
            ms = r.get('matches')
            if ms is None:
                raise CheckError('unresolved', f'{ref}: check {cid} has no "match"')
            if not 1 <= k <= len(ms):
                raise CheckError('unresolved', f'{ref}: only {len(ms)} match(es)')
            return ms[k - 1]['text']
        raise CheckError('unresolved', f'{ref}: pdf keys are match, match.N, pages, title')
    if t == 'html':
        if key == 'title':
            return r.get('title')
        rd = (r.get('read') or {}).get(key)
        if rd is None:
            raise CheckError('unresolved', f'{ref}: selector not in this check\'s "read" list')
        if not rd.get('values'):
            raise CheckError('unresolved', f'{ref}: selector matched nothing')
        return rd['values'][0]
    raise CheckError('unresolved', f'{ref}: no values')


def compare(results, group):
    out = {'refs': group}
    if not isinstance(group, list) or len(group) < 2:
        out['error'] = err('bad_request', 'each equal group is a list of at least two "id:key" references')
        return out
    vals = []
    for ref in group:
        try:
            vals.append(lookup(results, ref))
        except CheckError as e:
            out['error'] = err(e.kind, e.message)
            return out
    out['values'] = vals
    nums = [as_number(v) for v in vals]
    if all(n is not None for n in nums):
        shown = [d for _x, d in nums if d is not None]
        tol = 0.5 * 10 ** -min(shown) if shown else 0.0
        xs = [x for x, _d in nums]
        ok = all(abs(x - xs[0]) <= tol + 1e-9 * max(1.0, abs(x), abs(xs[0])) for x in xs)
        out['compared'] = 'number' + (f' (to {min(shown)} decimals)' if shown else '')
    else:
        txt = [norm(str(v)).casefold() if v is not None else '' for v in vals]
        ok = all(x == txt[0] for x in txt)
        out['compared'] = 'text'
    out['equal'] = ok
    return out


# ------------------------------------------------------------------------------------------------ the tool
def run(ws, checks, equal=None):
    """The whole tool: workspace + call arguments -> result object (never raises for check-level problems)."""
    ws = os.path.realpath(ws)
    items, top = parse_checks(ws, checks)
    if top:
        return {'tool': VERSION, 'error': top}
    if equal is not None and not isinstance(equal, list):
        return {'tool': VERSION, 'error': err('bad_request', 'equal must be a list of groups of "id:key" references')}
    html = [r for r in items if 'error' not in r and r.get('type') == 'html']
    if html:
        run_html_batch(ws, html)
    for r in items:
        if 'error' in r or r.get('type') == 'html':
            continue
        try:
            (run_xlsx if r['type'] == 'xlsx' else run_pdf)(ws, r)
        except CheckError as e:
            r['error'] = err(e.kind, e.message)
        except (OSError, ValueError, UnicodeError, zipfile.BadZipFile) as e:
            r['error'] = err('engine_error', scrub(f'{type(e).__name__}: {e}', ws))
    results = []
    for r in items:
        if '_path' in r:
            try:
                after = sha256(r['_path'])
            except OSError:
                after = None
            if after != r['sha256']:
                r['error'] = err('engine_error', 'the file changed while it was being checked')
                r['sha256_after'] = after
        status = 'error' if 'error' in r else 'ok'
        o = {k: r[k] for k in ('id', 'file', 'type', 'sha256', 'backend') if k in r}
        o['status'] = status
        if status == 'error':
            o['error'] = r['error']
        o.update({k: v for k, v in r.items() if k not in o and not k.startswith('_')})
        results.append(o)
    res = {'tool': VERSION, 'checks': results}
    if equal:
        byid = {o['id']: o for o in results}
        res['equal'] = [compare(byid, g) for g in equal]
    return res
