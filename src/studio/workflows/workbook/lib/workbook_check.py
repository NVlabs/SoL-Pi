#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""workbook-check: read-only inspection and recalculation of .xlsx workbooks.

The only implementation. Entry points: the `workbook-check` command (main() below). An optional MCP tool may run this
same command as a subprocess with the same arguments and return its stdout unchanged.
The source file is never written: edits and recalculation happen on a temporary copy that is deleted afterwards.
Only the Python standard library and the LibreOffice installation below are used.
"""
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
import xml.etree.ElementTree as ET

VERSION = 'workbook-check-2'
SOFFICE = os.environ.get('STUDIO_SOFFICE') or shutil.which('soffice') or 'soffice'
MAX_CELLS = 200          # cells returned per request
MAX_SET = 50             # cells set per request
MAX_LIST = 50            # errors / differences listed
MAX_GROUPS = 80          # formula groups listed per sheet
MAX_BYTES = 50 * 2 ** 20
ENGINE_TIMEOUT_S = 240
RECALC_MODES = {'always': 0, 'never': 1, 'prompt': 2}   # LibreOffice "recalculation on file load" (0 = always)
NOTE_STORED = 'values as stored in the file by the program that wrote it; not recalculated'
NOTE_RECALC = 'values recalculated by LibreOffice on a temporary copy; "stored" = the differing value saved in the file'
REL_ID = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'
CELL_RE = re.compile(r'^\$?([A-Za-z]{1,3})\$?([0-9]{1,7})$')
REF_TOKEN = re.compile(r'(?<![A-Za-z0-9_.\]])(\$?)([A-Z]{1,3})(\$?)([0-9]{1,7})(?![A-Za-z0-9_(!])')
QUOTED = re.compile(r'("(?:[^"]|"")*"|\'(?:[^\']|\'\')*\')')


class Fail(Exception):
    pass


# ------------------------------------------------------------------------------------------------ addresses
def col_num(letters):
    n = 0
    for ch in letters.upper():
        n = n * 26 + ord(ch) - 64
    return n


def col_name(n):
    s = ''
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def parse_cell(a):
    m = CELL_RE.match(a.strip())
    if not m:
        raise Fail(f'not a cell address: {a!r}')
    c, r = col_num(m.group(1)), int(m.group(2))
    if c > 16384 or r < 1 or r > 1048576:
        raise Fail(f'cell address out of range: {a!r}')
    return r, c


def addr(r, c):
    return f'{col_name(c)}{r}'


def split_ref(ref, sheets):
    """'Sheet'!A1:B2 | Sheet!A1 | A1 -> (sheet, (r1, c1), (r2, c2))."""
    if not isinstance(ref, str) or not ref.strip():
        raise Fail(f'empty cell reference: {ref!r}')
    ref = ref.strip()
    if '!' in ref:
        sh, rng = ref.rsplit('!', 1)
        if len(sh) >= 2 and sh[0] == sh[-1] == "'":
            sh = sh[1:-1].replace("''", "'")
        if sh not in sheets:
            low = [s for s in sheets if s.lower() == sh.lower()]
            if len(low) != 1:
                raise Fail(f'no sheet named {sh!r}; sheets: {", ".join(sheets)}')
            sh = low[0]
    else:
        sh, rng = sheets[0], ref
    a, _, b = rng.partition(':')
    p, q = parse_cell(a), parse_cell(b or a)
    return sh, (min(p[0], q[0]), min(p[1], q[1])), (max(p[0], q[0]), max(p[1], q[1]))


def qsheet(name):
    return name if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.]*', name) else "'" + name.replace("'", "''") + "'"


# ------------------------------------------------------------------------------------------------ formulas
def _map_refs(formula, fn):
    parts = QUOTED.split(formula)
    for i in range(0, len(parts), 2):
        parts[i] = REF_TOKEN.sub(fn, parts[i])
    return ''.join(parts)


def shift_formula(formula, dr, dc):
    """Shared-formula translation: move relative references by (dr, dc)."""
    def f(m):
        c, r = col_num(m.group(2)), int(m.group(4))
        if not m.group(1):
            c += dc
        if not m.group(3):
            r += dr
        if c < 1 or r < 1:
            return '#REF!'
        return f'{m.group(1)}{col_name(c)}{m.group(3)}{r}'
    return _map_refs(formula, f)


def r1c1_key(formula, r0, c0):
    def f(m):
        c, r = col_num(m.group(2)), int(m.group(4))
        cs = f'C{c}' if m.group(1) else f'C[{c - c0}]'
        rs = f'R{r}' if m.group(3) else f'R[{r - r0}]'
        return rs + cs
    return _map_refs(formula, f)


# ------------------------------------------------------------------------------------------------ reading
def _local(tag):
    return tag.rsplit('}', 1)[-1]


def _num(text):
    v = float(text)
    if v != v or v in (float('inf'), float('-inf')):
        return text
    if v.is_integer() and abs(v) < 1e15:
        return int(v)
    return v


def _text_of(el):
    """Text of a string item (<si> / <is>): its <t>, or the <t> of its rich-text runs; phonetic runs ignored."""
    out = []
    for x in el:
        t = _local(x.tag)
        if t == 't':
            out.append(x.text or '')
        elif t == 'r':
            out += [y.text or '' for y in x if _local(y.tag) == 't']
    return ''.join(out)


def _resolve(base_part, target):
    if target.startswith('/'):
        return target.lstrip('/')
    parts = (os.path.dirname(base_part) + '/' + target).split('/')
    out = []
    for p in parts:
        if p == '..':
            if out:
                out.pop()
        elif p and p != '.':
            out.append(p)
    return '/'.join(out)


def _rels(z, part):
    rp = os.path.dirname(part) + '/_rels/' + os.path.basename(part) + '.rels'
    rp = rp.lstrip('/')
    if rp not in z.namelist():
        return {}
    out = {}
    for el in ET.fromstring(z.read(rp)):
        if _local(el.tag) == 'Relationship' and el.get('TargetMode') != 'External':
            out[el.get('Id')] = (el.get('Type', ''), _resolve(part, el.get('Target', '')))
    return out


class Book:
    def __init__(self, path):
        try:
            self.z = zipfile.ZipFile(path)
        except zipfile.BadZipFile:
            raise Fail('not an .xlsx workbook (not a zip archive)')
        names = set(self.z.namelist())
        root = _rels(self.z, '')
        wb = next((t for ty, t in root.values() if ty.endswith('/officeDocument')), 'xl/workbook.xml')
        if wb not in names:
            raise Fail('not an .xlsx workbook (no workbook part)')
        self.wb_part = wb
        rels = _rels(self.z, wb)
        doc = ET.fromstring(self.z.read(wb))
        self.sheets, self.part, self.state, self.names = [], {}, {}, {}
        every = [el.get('name') for el in doc.iter() if _local(el.tag) == 'sheet']
        for el in doc.iter():
            t = _local(el.tag)
            if t == 'sheet':
                name = el.get('name')
                ty, target = rels.get(el.get(REL_ID), ('', ''))
                if not ty.endswith('/worksheet'):
                    continue            # chartsheets / dialog sheets have no cells
                self.sheets.append(name)
                self.part[name] = target
                if el.get('state') and el.get('state') != 'visible':
                    self.state[name] = el.get('state')
            elif t == 'definedName' and len(self.names) < MAX_LIST:
                key = el.get('name', '')
                lid = el.get('localSheetId')
                if lid is not None:
                    key = f'{qsheet(every[int(lid)]) if lid.isdigit() and int(lid) < len(every) else lid}!{key}'
                self.names[key] = el.text or ''
        if not self.sheets:
            raise Fail('the workbook has no worksheets')
        self.sst = []
        sst = next((t for ty, t in rels.values() if ty.endswith('/sharedStrings')), None)
        if sst and sst in names:
            self.sst = [_text_of(si) for si in ET.fromstring(self.z.read(sst)) if _local(si.tag) == 'si']
        self._cells = {}

    def cells(self, sheet):
        """{(r, c): {'f': '=...' or None, 'v': value or None, 'err': '#..' or None, 'has_v': bool}}"""
        if sheet in self._cells:
            return self._cells[sheet]
        part = self.part[sheet]
        if part not in self.z.namelist():
            raise Fail(f'sheet {sheet!r}: worksheet part {part} is missing')
        out, shared = {}, {}
        row = col = 0
        pending = []
        for ev, el in ET.iterparse(self.z.open(part), events=('start', 'end')):
            t = _local(el.tag)
            if ev == 'start':
                if t == 'row':                      # writers may omit r on rows/cells: count positions
                    row = int(el.get('r')) if el.get('r') else row + 1
                    col = 0
                continue
            if t == 'row':
                el.clear()
                continue
            if t != 'c':
                continue
            ref = el.get('r')
            r, c = parse_cell(ref) if ref else (max(row, 1), col + 1)
            col = c
            ty = el.get('t', 'n')
            f_el = v_el = is_el = None
            for ch in el:
                lt = _local(ch.tag)
                if lt == 'f':
                    f_el = ch
                elif lt == 'v':
                    v_el = ch
                elif lt == 'is':
                    is_el = ch
            cell = {'f': None, 'v': None, 'err': None, 'has_v': False}
            if f_el is not None:
                ftext = f_el.text or ''
                if f_el.get('t') == 'shared':
                    si = f_el.get('si')
                    if ftext:
                        shared[si] = (ftext, r, c)
                    else:
                        pending.append((r, c, si))
                if ftext:
                    cell['f'] = '=' + ftext
                elif f_el.get('t') != 'shared':
                    cell['f'] = '='
            raw = v_el.text if v_el is not None else None
            if ty == 'inlineStr' and is_el is not None:
                cell['v'], cell['has_v'] = _text_of(is_el), True
            elif raw is not None:
                cell['has_v'] = True
                if ty == 's':
                    try:
                        cell['v'] = self.sst[int(raw)]
                    except (ValueError, IndexError):
                        cell['v'] = None
                        cell['err'] = f'(bad shared-string index {raw})'
                elif ty == 'b':
                    cell['v'] = raw.strip() in ('1', 'true')
                elif ty == 'e':
                    cell['err'] = raw
                elif ty in ('str', 'd'):
                    cell['v'] = raw
                else:
                    try:
                        cell['v'] = _num(raw)
                    except ValueError:
                        cell['v'] = raw
            if f_el is not None or cell['has_v']:
                out[(r, c)] = cell
            el.clear()
        for r, c, si in pending:                    # shared-formula children: the master's formula, moved
            if si in shared:
                ftext, r0, c0 = shared[si]
                out[(r, c)]['f'] = '=' + shift_formula(ftext, r - r0, c - c0)
        self._cells[sheet] = out
        return out


def cell_json(sheet, r, c, cell, key='value'):
    o = {'cell': f'{qsheet(sheet)}!{addr(r, c)}'}
    if cell is None:
        return o
    if cell['f'] is not None:
        o['formula'] = cell['f']
    if cell['err'] is not None:
        o['error'] = cell['err']
    elif cell['has_v']:
        o[key] = cell['v']
    return o


def same_value(a, b):
    if a is None or b is None:
        return a is b
    if a.get('err') or b.get('err'):
        return a.get('err') == b.get('err')
    x, y = a.get('v'), b.get('v')
    if isinstance(x, bool) or isinstance(y, bool):
        return x == y
    if isinstance(x, (int, float)) and isinstance(y, (int, float)):
        return abs(x - y) <= 1e-9 * max(1.0, abs(x), abs(y))
    if x in (None, '') and y in (None, ''):
        return True
    return x == y


# ------------------------------------------------------------------------------------------------ overview
def used_range(cells):
    if not cells:
        return None
    rs = [k[0] for k in cells]
    cs = [k[1] for k in cells]
    return f'{addr(min(rs), min(cs))}:{addr(max(rs), max(cs))}'


def formula_groups(cells):
    """Formula cells grouped by column into runs of consecutive rows with the same relative formula."""
    groups = []
    cur = None
    for (r, c) in sorted((k for k, v in cells.items() if v['f'] is not None), key=lambda k: (k[1], k[0])):
        f = cells[(r, c)]['f']
        key = r1c1_key(f, r, c)
        if cur and cur['c'] == c and cur['r2'] == r - 1 and cur['key'] == key:
            cur['r2'] = r
        else:
            cur = {'c': c, 'r1': r, 'r2': r, 'key': key, 'f': f}
            groups.append(cur)
    out = []
    for g in groups:
        rng = addr(g['r1'], g['c']) if g['r1'] == g['r2'] else f"{addr(g['r1'], g['c'])}:{addr(g['r2'], g['c'])}"
        out.append([rng, g['f']])
    return out


def overview(book):
    sheets = []
    nf = nfv = 0
    for name in book.sheets:
        cells = book.cells(name)
        fcells = [v for v in cells.values() if v['f'] is not None]
        nf += len(fcells)
        nfv += sum(1 for v in fcells if v['has_v'] or v['err'])
        s = {'name': name}
        if name in book.state:
            s['state'] = book.state[name]
        s.update(used=used_range(cells), cells=len(cells), formulas=len(fcells),
                 stored_errors=sum(1 for v in cells.values() if v['err']))
        g = formula_groups(cells)
        s['formula_groups'] = g[:MAX_GROUPS]
        if len(g) > MAX_GROUPS:
            s['formula_groups_omitted'] = len(g) - MAX_GROUPS
        sheets.append(s)
    out = {'sheets': sheets}
    if book.names:
        out['defined_names'] = book.names
    out['formulas'] = nf
    out['formulas_with_stored_value'] = nfv
    return out


# ------------------------------------------------------------------------------------------------ editing a copy
def _esc(s):
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')


def _attr(attrs, name):
    m = re.search(r'\s%s\s*=\s*"([^"]*)"' % re.escape(name), attrs) or \
        re.search(r"\s%s\s*=\s*'([^']*)'" % re.escape(name), attrs)
    return m.group(1) if m else None


def _elements(xml, p, tag, start=0, end=None):
    """(start, end, attrs) of every <p:tag ...> element between start and end (no nesting of the same tag)."""
    end = len(xml) if end is None else end
    out = []
    for m in re.compile(r'<%s%s\b([^>]*?)(/?)>' % (p, tag)).finditer(xml, start, end):
        if m.group(2):
            out.append((m.start(), m.end(), m.group(1), m.end()))
        else:
            close = xml.find(f'</{p}{tag}>', m.end(), end)
            if close < 0:
                raise Fail(f'unexpected worksheet XML (unclosed <{tag}>)')
            out.append((m.start(), close + len(f'</{p}{tag}>'), m.group(1), m.end()))
    return out


def new_cell_xml(p, ref, style, value):
    s = f' s="{style}"' if style is not None else ''
    if value is None:
        return f'<{p}c r="{ref}"{s}/>'
    if isinstance(value, bool):
        return f'<{p}c r="{ref}"{s} t="b"><{p}v>{int(value)}</{p}v></{p}c>'
    if isinstance(value, (int, float)):
        if value != value or value in (float('inf'), float('-inf')):
            raise Fail(f'{ref}: value must be a finite number')
        return f'<{p}c r="{ref}"{s}><{p}v>{repr(value)}</{p}v></{p}c>'
    if isinstance(value, str) and value.startswith('=') and len(value) > 1:
        return f'<{p}c r="{ref}"{s}><{p}f>{_esc(value[1:])}</{p}f></{p}c>'
    if isinstance(value, str):
        return f'<{p}c r="{ref}"{s} t="inlineStr"><{p}is><{p}t xml:space="preserve">{_esc(value)}</{p}t></{p}is></{p}c>'
    raise Fail(f'{ref}: value must be a number, text, true/false, a "=formula" or null')


def set_cell(xml, r, c, value):
    m = re.search(r'<(\w+:)?sheetData\b', xml)
    if not m:
        raise Fail('unexpected worksheet XML (no sheetData)')
    p = m.group(1) or ''
    ref = addr(r, c)
    sd = _elements(xml, p, 'sheetData')[0]
    if xml[sd[3] - 2:sd[3]] == '/>':                      # <sheetData/>
        body = f'<{p}sheetData><{p}row r="{r}">{new_cell_xml(p, ref, None, value)}</{p}row></{p}sheetData>'
        return xml[:sd[0]] + body + xml[sd[1]:]
    rows = _elements(xml, p, 'row', sd[3], sd[1])
    for rs, re_, attrs, inner in rows:
        rn = _attr(attrs, 'r')
        if rn is None:
            raise Fail('rows without row numbers are not supported for set')
        rn = int(rn)
        if rn == r:
            attrs2 = re.sub(r'\sspans\s*=\s*"[^"]*"', '', attrs)
            if xml[inner - 2:inner] == '/>':
                return xml[:rs] + f'<{p}row{attrs2}>{new_cell_xml(p, ref, None, value)}</{p}row>' + xml[re_:]
            cells = _elements(xml, p, 'c', inner, re_)
            for cs, ce, cattrs, _ in cells:
                cr = _attr(cattrs, 'r')
                if cr is None:
                    raise Fail('cells without addresses are not supported for set')
                rr, cc = parse_cell(cr)
                if cc == c:
                    new = new_cell_xml(p, ref, _attr(cattrs, 's'), value)
                    return xml[:rs] + f'<{p}row{attrs2}>' + xml[inner:cs] + new + xml[ce:]
                if cc > c:
                    new = new_cell_xml(p, ref, None, value)
                    return xml[:rs] + f'<{p}row{attrs2}>' + xml[inner:cs] + new + xml[cs:]
            close = re_ - len(f'</{p}row>')
            return xml[:rs] + f'<{p}row{attrs2}>' + xml[inner:close] + new_cell_xml(p, ref, None, value) + xml[close:]
        if rn > r:
            return xml[:rs] + f'<{p}row r="{r}">{new_cell_xml(p, ref, None, value)}</{p}row>' + xml[rs:]
    close = sd[1] - len(f'</{p}sheetData>')
    return xml[:close] + f'<{p}row r="{r}">{new_cell_xml(p, ref, None, value)}</{p}row>' + xml[close:]


F_EL = re.compile(r'<(?:\w+:)?f\b([^>]*?)(?:/>|>([^<]*)</(?:\w+:)?f>)')


def unshare(xml, formulas, targets):
    """Before replacing cells: every shared formula whose master cell is in targets is written out as an explicit
    formula in each of its other cells (otherwise those cells would lose their formula with the master)."""
    m = re.search(r'<(\w+:)?sheetData\b', xml)
    p = (m.group(1) or '') if m else ''
    found = []
    for cs, ce, attrs, inner in _elements(xml, p, 'c'):
        f = F_EL.search(xml, inner, ce) if xml[inner - 2:inner] != '/>' else None
        ref = _attr(attrs, 'r')
        if f is None or ref is None or _attr(f.group(1), 't') != 'shared':
            continue
        found.append((f.start(), f.end(), parse_cell(ref), _attr(f.group(1), 'si'), bool((f.group(2) or '').strip())))
    sis = {si for _s, _e, rc, si, master in found if master and rc in targets}
    for s, e, rc, si, master in reversed(found):
        if si in sis and not master and (formulas.get(rc) or {}).get('f'):
            xml = xml[:s] + f'<{p}f>{_esc(formulas[rc]["f"][1:])}</{p}f>' + xml[e:]
    return xml


def write_edited_copy(src, dst, book, edits):
    """edits: [(sheet, r, c, value)] applied to the worksheet XML of a copy; everything else byte-identical."""
    by_part = {}
    for sh, r, c, v in edits:
        by_part.setdefault(book.part[sh], (sh, []))[1].append((r, c, v))
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zo:
        for info in zi.infolist():
            data = zi.read(info.filename)
            if info.filename in by_part:
                sh, todo = by_part[info.filename]
                xml = unshare(data.decode('utf-8'), book.cells(sh), {(r, c) for r, c, _v in todo})
                for r, c, v in todo:
                    xml = set_cell(xml, r, c, v)
                data = xml.encode('utf-8')
            zo.writestr(info, data)


# ------------------------------------------------------------------------------------------------ engine
XCU = ('<?xml version="1.0" encoding="UTF-8"?>\n'
       '<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" '
       'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
       '<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="OOXMLRecalcMode" oor:op="fuse">'
       '<value>{m}</value></prop></item>\n'
       '<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="ODFRecalcMode" oor:op="fuse">'
       '<value>{m}</value></prop></item>\n'
       '</oor:items>\n')


def engine_convert(xlsx, tmp, mode='always'):
    """Open xlsx in headless LibreOffice with a fresh profile and save it as xlsx (values recalculated on load when
    mode='always'). mode=None: the installation's default profile settings (measurement only). -> (path|None, info)"""
    prof = os.path.join(tmp, 'profile')
    os.makedirs(os.path.join(prof, 'user'), exist_ok=True)
    if mode is not None:
        with open(os.path.join(prof, 'user', 'registrymodifications.xcu'), 'w') as f:
            f.write(XCU.format(m=RECALC_MODES[mode]))
    outdir = os.path.join(tmp, 'out')
    os.makedirs(outdir, exist_ok=True)
    cmd = [SOFFICE, '--headless', '-env:UserInstallation=' + Path(prof).resolve().as_uri(), '--convert-to', 'xlsx:Calc MS Excel 2007 XML',
           '--outdir', outdir, xlsx]
    env = {k: v for k, v in os.environ.items() if not re.search('KEY|TOKEN|SECRET|PASSW|AUTH|COOKIE', k, re.I)}
    env.update(HOME=tmp, TMPDIR=tmp)
    info = {}
    try:
        proc = subprocess.Popen(cmd, cwd=tmp, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, start_new_session=True)
    except OSError as e:
        raise Fail(f'cannot start LibreOffice: {e}')
    try:
        _out, err = proc.communicate(timeout=ENGINE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        proc.communicate()
        raise Fail(f'LibreOffice did not finish within {ENGINE_TIMEOUT_S} s')
    info['rc'] = proc.returncode
    lines = [ln for ln in err.decode('utf-8', 'replace').replace(tmp, '<tmp>').splitlines()
             if ln.strip() and 'Could not find platform dependent libraries' not in ln]
    if lines:
        info['stderr'] = '\n'.join(lines)[-1500:]
    out = os.path.join(outdir, os.path.basename(xlsx))
    return (out if os.path.exists(out) else None), info


# ------------------------------------------------------------------------------------------------ request
def parse_value(text):
    """Command-line value: '=...' formula; JSON number/true/false/null; otherwise text ("\\"12\\"" = text 12)."""
    if text.startswith('='):
        return text
    try:
        v = json.loads(text)
    except ValueError:
        return text
    return v if isinstance(v, (int, float, bool, str)) or v is None else text


def check_request(a):
    if not isinstance(a, dict):
        raise Fail('the request must be a JSON object')
    extra = sorted(set(a) - {'file', 'cells', 'set', 'recalc'})
    if extra:
        raise Fail(f'unknown field(s): {", ".join(extra)} (allowed: file, cells, set, recalc)')
    if not isinstance(a.get('file'), str) or not a['file'].strip():
        raise Fail('file is required: a workspace-relative .xlsx path')
    cells = a.get('cells', [])
    if isinstance(cells, str):
        cells = [cells]
    if not isinstance(cells, list) or not all(isinstance(x, str) for x in cells):
        raise Fail('cells must be a list of cell references such as "Sheet!B2" or "Sheet!A1:C5"')
    st = a.get('set', {})
    if st is None:
        st = {}
    if not isinstance(st, dict):
        raise Fail('set must be an object {"Sheet!B2": value}')
    for k, v in st.items():
        if not (v is None or isinstance(v, (bool, int, float, str))):
            raise Fail(f'set {k}: value must be a number, text, true/false, a "=formula" or null')
    if len(st) > MAX_SET:
        raise Fail(f'at most {MAX_SET} cells can be set per request')
    rc = a.get('recalc', False)
    if not isinstance(rc, bool):
        raise Fail('recalc must be true or false')
    return a['file'], cells, st, rc or bool(st)


def source_path(ws, rel):
    p = os.path.realpath(os.path.join(ws, rel))
    if not p.startswith(ws + os.sep):
        raise Fail('file must be inside the workspace (the current directory)')
    if not os.path.isfile(p):
        raise Fail(f'no such file: {rel}')
    if os.path.getsize(p) > MAX_BYTES:
        raise Fail('file is larger than 50 MB')
    return p


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def expand(book, refs):
    out = []
    for ref in refs:
        sh, (r1, c1), (r2, c2) = split_ref(ref, book.sheets)
        n = (r2 - r1 + 1) * (c2 - c1 + 1)
        if len(out) + n > MAX_CELLS:
            raise Fail(f'at most {MAX_CELLS} cells per request (asked for more); use smaller ranges')
        out += [(sh, r, c) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)]
    return out


def run(a, ws=None, mode='always'):
    """The whole tool: request object -> result object (never raises for tool-level problems)."""
    ws = os.path.realpath(ws or os.getcwd())
    res = {'ok': True, 'tool': VERSION}
    try:
        rel, refs, st, recalc = check_request(a)
        res['file'] = rel
        src = source_path(ws, rel)
        h0 = sha256(src)
        res['sha256'] = h0
        book = Book(src)
        if not refs and not recalc:
            res['mode'] = 'overview'
            res.update(overview(book))
        elif not recalc:
            res['mode'] = 'read'
            res['values'] = NOTE_STORED
            res['cells'] = [cell_json(sh, r, c, book.cells(sh).get((r, c))) for sh, r, c in expand(book, refs)]
        else:
            res['mode'] = 'recalc'
            res['values'] = NOTE_RECALC
            res.update(recalculate(src, book, refs, st, mode))
        if sha256(src) != h0:
            raise Fail('internal error: the source file changed during the call')
    except Fail as e:
        res['ok'] = False
        res['error'] = str(e)
    except (ET.ParseError, zipfile.BadZipFile, KeyError, ValueError, UnicodeDecodeError, OSError) as e:
        res['ok'] = False
        res['error'] = f'cannot process the workbook: {type(e).__name__}: {e}'.replace(ws, '<workspace>')
    return res


def recalculate(src, book, refs, st, mode):
    edits, echo = [], []
    for ref, v in st.items():
        sh, p, q = split_ref(ref, book.sheets)
        if p != q:
            raise Fail(f'set {ref}: one cell per key (no ranges)')
        old = book.cells(sh).get(p)
        e = {'cell': f'{qsheet(sh)}!{addr(*p)}', 'to': v}
        if old is not None and old['f'] is not None:
            e['was_formula'] = old['f']
        edits.append((sh, p[0], p[1], v))
        echo.append(e)
    want = expand(book, refs)
    tmp = tempfile.mkdtemp(prefix='wbc_')
    try:
        work = os.path.join(tmp, 'in', 'book.xlsx')
        os.makedirs(os.path.dirname(work))
        if edits:
            write_edited_copy(src, work, book, edits)
        else:
            shutil.copyfile(src, work)
        out, info = engine_convert(work, tmp, mode)
        if out is None:
            hint = ''
            if not info.get('stderr') and not os.access('/tmp', os.W_OK):
                hint = ' (/tmp is not writable here; LibreOffice needs it for its instance pipe)'
            raise Fail('LibreOffice produced no recalculated workbook (rc %s)%s%s' % (
                info.get('rc'), ': ' + info['stderr'] if info.get('stderr') else '', hint))
        new = Book(out)
        res = {}
        if echo:
            res['set'] = echo
        res['cells'] = []
        for sh, r, c in want:
            cur = new.cells(sh).get((r, c)) if sh in new.part else None
            o = cell_json(sh, r, c, cur)
            old = book.cells(sh).get((r, c))
            if not same_value(cur, old) and not any(e[:3] == (sh, r, c) for e in edits):
                o['stored'] = (old['err'] or old['v']) if old else None
            res['cells'].append(o)
        errors, diffs = [], []
        n_err = n_diff = n_f = 0
        for sh in new.sheets:
            ocells = book.cells(sh) if sh in book.part else {}
            for (r, c), cur in sorted(new.cells(sh).items(), key=lambda kv: (kv[0][0], kv[0][1])):
                if cur['err']:
                    n_err += 1
                    if len(errors) < MAX_LIST:
                        errors.append(cell_json(sh, r, c, cur))
                old = ocells.get((r, c))
                if cur['f'] is not None:
                    n_f += 1
                    if not edits and old is not None and (old['has_v'] or old['err']) and not same_value(cur, old):
                        n_diff += 1
                        if len(diffs) < MAX_LIST:
                            d = cell_json(sh, r, c, cur)
                            d['stored'] = old['err'] or old['v']
                            diffs.append(d)
        res['formulas'] = n_f
        res['errors_total'] = n_err
        res['errors'] = errors
        if not edits:
            res['differs_from_stored_total'] = n_diff
            res['differs_from_stored'] = diffs
        if info.get('stderr'):
            res['engine_stderr'] = info['stderr']
        return res
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def dumps(res):
    return json.dumps(res, ensure_ascii=False, separators=(',', ':'))


# ------------------------------------------------------------------------------------------------ command line
# DOC is the one description of the function: the skill text and the optional MCP tool description are built from it.
DOC = """Inspect an .xlsx workbook without modifying it (optional helper; read-only).
- file: path of the .xlsx relative to the workspace (required).
- file only: overview - every sheet with its used range, cell and formula counts, stored error values, the formula
  cells grouped into ranges with one formula each (e.g. ["D2:D40", "=B2*C2"]), and defined names.
- cells: cell references or small ranges, e.g. "Sheet1!B2", "'My sheet'!A1:C5", "B2" (= first sheet); at most 200
  cells. Returns each cell's formula and the value stored in the file by the program that saved it (not recalculated).
- recalc: true - LibreOffice opens a temporary copy, recalculates every formula and saves it; returns the requested
  cells with recalculated values ("stored" = a different value saved in the file), every error cell (#DIV/0!, #REF!,
  #NAME?, ...) and the formula cells whose recalculated value differs from the stored one.
- set: {"Sheet1!B2": 5, "Sheet1!C2": "=B2*2", ...} - first change these cells on the temporary copy (a number,
  true/false, text, "=formula", or null to clear), then recalculate as with recalc; for checking how formulas respond
  to inputs. The file itself is never changed.
Result: one line of compact JSON with "ok": true, or "ok": false and "error"."""

USAGE = """workbook-check FILE [--cells REF [REF ...]] [--recalc] [--set REF VALUE]... | --request JSON | --version
  FILE                       overview
  --cells REF [REF ...]      read cells (formula and stored value)
  --recalc                   recalculate a temporary copy with LibreOffice
  --set REF VALUE            change a cell on the temporary copy, then recalculate (repeatable). VALUE: =formula,
                             a number, true, false, null (clear); anything else is text ('"12"' = the text 12)
  --request JSON             the arguments as one JSON object {"file":..,"cells":[..],"set":{..},"recalc":..}
exit status: 0 ok, 1 error reported in the JSON ("ok": false), 2 usage error"""


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog='workbook-check', usage=USAGE, description=DOC,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('file', nargs='?', help=argparse.SUPPRESS)
    ap.add_argument('--cells', nargs='+', action='extend', default=[], help=argparse.SUPPRESS)
    ap.add_argument('--set', nargs=2, action='append', default=[], help=argparse.SUPPRESS)
    ap.add_argument('--recalc', action='store_true', help=argparse.SUPPRESS)
    ap.add_argument('--request', help=argparse.SUPPRESS)
    ap.add_argument('--version', action='version', version=VERSION, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.request is not None:
        if a.file or a.cells or a.set or a.recalc:
            ap.error('--request cannot be combined with other arguments')
        try:
            req = json.loads(a.request)
        except ValueError as e:
            ap.error(f'--request is not valid JSON: {e}')
    else:
        if not a.file:
            ap.error('FILE is required')
        req = {'file': a.file}
        if a.cells:
            req['cells'] = a.cells
        if a.set:
            req['set'] = {k: parse_value(v) for k, v in a.set}
        if a.recalc:
            req['recalc'] = True
    res = run(req)
    sys.stdout.write(dumps(res) + '\n')
    return 0 if res['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
