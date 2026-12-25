# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Independent, read-only verification of finished office workflow products against their real source (portable module).

No producer code is imported and no expected figure is stored here: the figures are recomputed from the source file
in <root>/inputs/, and every finished product in <root>/products/<source>/ is re-read from its own bytes:
  formula workbooks  -> formula structure checked, then recalculated by LibreOffice in a private scratch copy
  Word / PowerPoint  -> opened as editable documents (python-docx / python-pptx)
  PDFs               -> page count + text read by two independent extractors (poppler pdftotext -layout, pypdf)
  SQL ledger         -> live read-only read-back supplied by the caller (ledger() -> dict(ok, exists, table, columns, rows))
Fails closed: anything missing, unparseable or discrepant sets status FAIL and is listed with its file / row / cell location.
Nothing under root is modified. Requirements: openpyxl, pypdf, python-docx, python-pptx; `soffice` and `pdftotext` on PATH.

    verify(task, root, source='A', ledger=None, final=None) -> dict   (full receipt: checks, located mismatches, facts, file hashes)
    compact(receipt, source='A') -> dict                               (short evidence for a tool response; keep the full receipt elsewhere)
task: 'pg' (CSV with invoice revisions -> recalculated formula workbook), 'invoice' (PDF -> workbook + SQL ledger),
'doc' (XLSX -> Word quotation + 1-page PDF), 'slides' (XLSX -> 2-slide PowerPoint + 2-page PDF).

Supported layouts are deliberately limited to the tested workflow contracts; anything else FAILS (never a guessed PASS):
  pg CSV       columns invoice, revision, voided, sku, units, price, discount (header names; a few aliases). One row per invoice
               revision: several rows at an invoice's latest revision are ambiguous and rejected. Lines = (sku, unit price).
  invoice PDF  item lines 'CODE-<n> <units> <price> <discount>' read identically by pdftotext and pypdf; codes unique.
  workbooks    first sheet; header 'Line' in column A; labels Units / Discount / Net (each once) in column A above it with
               totals in column B; line rows A..E directly below the header, contiguous (a numeric row after a gap is rejected).
  Word         table 1 = header + line rows; labelled totals in body paragraphs.   PowerPoint: exactly 2 slides, labelled totals
               on slide 1, one line table on slide 2.   PDFs: doc 1 page (totals + rows), slides 2 pages (totals p1, rows p2)."""
import csv, hashlib, json, os, re, shutil, subprocess, tempfile, time
from pathlib import Path

TASK_BY_STAGE = {'query': 'pg', 'extract': 'invoice', 'document': 'doc', 'deck': 'slides'}
TASKS = ('pg', 'invoice', 'doc', 'slides')
LABELS = ('Units', 'Discount', 'Net')
MAX_LISTED = 12


class Problem(Exception):
    """A located failure: where (file:row/cell) + what."""
    def __init__(self, where, detail): super().__init__(f'{where}: {detail}'); self.where, self.detail = where, detail


def task_from_stages(stages):
    hit = {TASK_BY_STAGE[s] for s in stages if s in TASK_BY_STAGE}
    if len(hit) != 1: raise ValueError('cannot identify workflow from stages ' + ','.join(stages))
    return hit.pop()


def as_int(v, where):
    if isinstance(v, bool) or v is None: raise Problem(where, f'{v!r} is not an integer')
    if isinstance(v, int): return v
    if isinstance(v, float) and v.is_integer(): return int(v)
    if isinstance(v, str) and re.fullmatch(r'\s*-?\d{1,3}(,\d{3})+\s*|\s*-?\d+\s*', v): return int(v.replace(',', '').strip())
    raise Problem(where, f'{v!r} is not an integer')


def totals(rows): return dict(units=sum(r[1] for r in rows), discount=sum(r[3] for r in rows), net=sum(r[4] for r in rows))


def fmt_row(r): return '/'.join(str(x) for x in r)


def compare_rows(where, got, exp, key, ordered=False):
    """Row-level comparison keyed by key(row): duplicates, missing, extra and value differences are each located."""
    out = []; gk = [key(r) for r in got]; seen = set()
    for k in gk:
        if gk.count(k) > 1 and k not in seen: seen.add(k); out.append((f'{where} line {k}', f'duplicate line ({gk.count(k)} rows)'))
    gm = {key(r): r for r in got}; em = {key(r): r for r in exp}
    for k in sorted(set(em) - set(gm)): out.append((f'{where} line {k}', 'missing; source gives ' + fmt_row(em[k])))
    for k in sorted(set(gm) - set(em)): out.append((f'{where} line {k}', 'extra line not in source: ' + fmt_row(gm[k])))
    for k in sorted(set(gm) & set(em)):
        if list(gm[k]) != list(em[k]): out.append((f'{where} line {k}', f'has {fmt_row(gm[k])}, source gives {fmt_row(em[k])}'))
    if ordered and not out and gk != [key(r) for r in exp]: out.append((where, 'line order differs from source order'))
    return out


def compare_totals(where, got, exp):
    return [(f'{where} {k}', f'has {got.get(k)!r}, source gives {exp[k]}') for k in ('units', 'discount', 'net') if got.get(k) != exp[k]]


# ------------------------------------------------------------------------------------------------ readers of real bytes
def _which(name):
    p = shutil.which(name)
    if not p: raise Problem(name, 'tool not found on PATH')
    return p


def pdf_text(path):
    """-> (pages, layout_pages, pypdf_pages) from two independent extractors of the same bytes."""
    from pypdf import PdfReader
    rd = PdfReader(str(path))
    py = [(p.extract_text() or '') for p in rd.pages]
    raw = subprocess.run([_which('pdftotext'), '-layout', str(path), '-'], capture_output=True, check=True).stdout.decode(errors='replace')
    lay = raw.split('\f')
    if lay and not lay[-1].strip(): lay = lay[:-1]
    return len(rd.pages), lay, py


def lo_recalc(path):
    """Recalculate a private scratch copy with LibreOffice (headless, throw-away profile); -> openpyxl workbook of values."""
    import openpyxl
    tmp = Path(tempfile.mkdtemp(prefix='vf-lo-'))
    try:
        src = tmp / 'in.xlsx'; out = tmp / 'out'; out.mkdir(); shutil.copyfile(path, src)
        env = dict(os.environ, HOME=str(tmp), TMPDIR=str(tmp), XDG_CACHE_HOME=str(tmp), XDG_CONFIG_HOME=str(tmp))
        r = subprocess.run([_which('soffice'), '-env:UserInstallation=' + (tmp / 'profile').as_uri(), '--headless', '--convert-to', 'xlsx',
                            '--outdir', str(out), str(src)], cwd=tmp, env=env, capture_output=True)
        if r.returncode or not (out / 'in.xlsx').is_file():
            raise Problem(Path(path).name, f'LibreOffice recalculation produced no output (rc {r.returncode})')
        return openpyxl.load_workbook(out / 'in.xlsx', data_only=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def layout(ws, where):
    """Locate the 'Line' header row, the labelled total rows above it and the line rows below it."""
    hdr = None
    for r in range(1, min(ws.max_row, 80) + 1):
        v = ws.cell(r, 1).value
        if isinstance(v, str) and v.strip().lower() == 'line': hdr = r; break
    if hdr is None: raise Problem(where, 'no "Line" header row in column A')
    tot = {}
    for r in range(1, hdr):
        v = ws.cell(r, 1).value
        if isinstance(v, str) and v.strip() in LABELS:
            k = v.strip().lower()
            if k in tot: raise Problem(f'{where}!A{r}', f'total label "{v.strip()}" also in row {tot[k]}; ambiguous')
            tot[k] = r
    miss = [k for k in LABELS if k.lower() not in tot]
    if miss: raise Problem(where, 'total label row(s) missing: ' + ','.join(miss))
    r = hdr + 1; body = []
    while any(ws.cell(r, c).value not in (None, '') for c in range(1, 6)): body.append(r); r += 1
    if not body: raise Problem(where, f'no line rows below header row {hdr}')
    for q in range(r + 1, (ws.max_row or r) + 1):          # a numeric row after a gap would be a separated (silently dropped) line
        vals = [ws.cell(q, c).value for c in range(1, 6)]
        if any(isinstance(x, (int, float)) and not isinstance(x, bool) for x in vals) or any(isinstance(x, str) and x.startswith('=') for x in vals[1:]):
            raise Problem(f'{where}!A{q}', f'numeric row separated from the line rows (block ends at row {r - 1}); ambiguous')
    return hdr, tot, body


def values_book(wb, where):
    """Rows A..E and labelled totals (column B) as integers from a workbook of values."""
    ws = wb.worksheets[0]; _, tot, body = layout(ws, where)
    rows = [[as_int(ws.cell(r, c).value, f'{where}!{"ABCDE"[c - 1]}{r}') for c in range(1, 6)] for r in body]
    return rows, {k: as_int(ws.cell(r, 2).value, f'{where}!B{r}') for k, r in tot.items()}


def formula_problems(ws, where):
    _, tot, body = layout(ws, where); out = []
    for r in body:
        if not str(ws.cell(r, 5).value or '').startswith('='): out.append((f'{where}!E{r}', 'net is not a formula'))
    for k, r in tot.items():
        if not str(ws.cell(r, 2).value or '').startswith('='): out.append((f'{where}!B{r}', f'total {k} is not a formula'))
    return out


def labelled_totals(text, where):
    """'Units 1234' / 'Discount: 56' / 'Net = 789' -> dict; a missing label or a label with conflicting values is a located problem."""
    found = {}
    for m in re.finditer(r'\b(Units|Discount|Net)\b[ \t]*[:=]?[ \t]*(\d{1,3}(?:,\d{3})+|\d+)(?![\d.,]*\d)', text):
        found.setdefault(m.group(1).lower(), set()).add(int(m.group(2).replace(',', '')))
    out = {}
    for k in ('units', 'discount', 'net'):
        v = found.get(k)
        if not v: raise Problem(where, f'labelled total "{k.capitalize()}" not found')
        if len(v) > 1: raise Problem(where, f'conflicting "{k.capitalize()}" values {sorted(v)}')
        out[k] = v.pop()
    return out


def int_lines(text, width=5):
    """Rendered text lines consisting of exactly `width` integers (table rows)."""
    rows = []
    for line in text.splitlines():
        t = line.split()
        if len(t) == width and all(re.fullmatch(r'\d{1,3}(,\d{3})+|\d+', x) for x in t): rows.append([int(x.replace(',', '')) for x in t])
    return rows


def numbers(text): return {int(x.replace(',', '')) for x in re.findall(r'(?<![\w.])\d{1,3}(?:,\d{3})+(?![\w.])|(?<![\w.])\d+(?!\w)', text)}


def table_rows(cells, where):
    """Editable-table rows (cell strings) -> integer rows; a non-numeric first row is the header, every other row must parse."""
    rows = []
    for i, row in enumerate(cells):
        txt = [c.strip() for c in row]
        if i == 0 and not all(re.fullmatch(r'-?\d+', x) for x in txt): continue
        if len(txt) != 5: raise Problem(f'{where} row {i + 1}', f'{len(txt)} cells, expected 5')
        rows.append([as_int(x, f'{where} row {i + 1}') for x in txt])
    return rows


# ------------------------------------------------------------------------------------------------ sources (independent recomputation)
_TRUE = {'true', 't', '1', 'yes', 'y'}; _FALSE = {'false', 'f', '0', 'no', 'n', ''}


def _idsort(x):
    try: return (0, int(x), '')
    except ValueError: return (1, 0, x)


def source_pg(path, rel):
    with open(path, newline='') as f: data = list(csv.DictReader(f))
    if not data: raise Problem(rel, 'no data rows')
    cols = {c.strip().lower(): c for c in data[0].keys() if c}
    def col(*names):
        for n in names:
            if n in cols: return cols[n]
        raise Problem(rel, 'missing column ' + '/'.join(names))
    ci, cr, cv, cs = col('invoice'), col('revision', 'rev'), col('voided', 'cancelled', 'canceled'), col('sku', 'line')
    cu, cp, cd = col('units'), col('price', 'unit_price'), col('discount')
    recs = []
    for i, r in enumerate(data, 2):
        w = f'{rel} row {i}'; v = str(r[cv]).strip().lower()
        if v not in _TRUE | _FALSE: raise Problem(w, f'unparseable cancelled flag {r[cv]!r}')
        recs.append(dict(inv=str(r[ci]).strip(), rev=as_int(r[cr], w + ' revision'), void=v in _TRUE, sku=as_int(r[cs], w + ' sku'),
                         units=as_int(r[cu], w + ' units'), price=as_int(r[cp], w + ' price'), disc=as_int(r[cd], w + ' discount')))
    by = {}
    for r in recs: by.setdefault(r['inv'], []).append(r)
    kept, cancelled, ties, superseded = [], [], [], 0
    for inv, rs in by.items():
        top = max(r['rev'] for r in rs); last = [r for r in rs if r['rev'] == top]; superseded += len(rs) - len(last)
        if len(last) > 1: ties.append(f'{inv} (revision {top}, {len(last)} rows)'); continue
        if last[0]['void']: cancelled.append(inv)
        else: kept += last
    if ties:
        raise Problem(rel, f'ambiguous latest revision: {len(ties)} invoice(s) with several rows at their latest revision, e.g. ' + '; '.join(sorted(ties, key=_idsort)[:3]))
    g = {}
    for r in kept:
        k = (r['sku'], r['price']); u, d = g.get(k, (0, 0)); g[k] = (u + r['units'], d + r['disc'])
    rows = sorted([s, u, p, d, u * p - d] for (s, p), (u, d) in g.items())
    facts = dict(csv_rows=len(recs), invoices=len(by), invoices_with_several_revisions=sum(len({r['rev'] for r in rs}) > 1 for rs in by.values()),
                 superseded_rows_ignored=superseded, cancelled_invoices=len(cancelled), cancelled_invoice_ids=sorted(cancelled, key=_idsort),
                 kept_invoices=len(by) - len(cancelled), kept_rows=len(kept), line_key='sku + unit price')
    return rows, facts


_ITEM = re.compile(r'\s*([A-Z]{1,8})-(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*')
def _invoice_rows(text, where):
    rows = []
    for line in text.splitlines():
        if not re.match(r'\s*[A-Z]{1,8}-\d+\b', line): continue
        m = _ITEM.fullmatch(line)
        if not m: raise Problem(where, f'unparseable line item {line.strip()[:70]!r}')
        rows.append([int(x) for x in m.groups()[1:]])
    return rows


def source_invoice(path, rel):
    n, lay, py = pdf_text(path)
    a = _invoice_rows('\n'.join(lay), rel + ' (pdftotext)'); b = _invoice_rows('\n'.join(py), rel + ' (pypdf)')
    if not a: raise Problem(rel, 'no line items found')
    if a != b:
        i = next((i for i in range(max(len(a), len(b))) if a[i:i + 1] != b[i:i + 1]), None)
        raise Problem(rel, f'text extractors disagree at item {i}: pdftotext {len(a)} items, pypdf {len(b)} items')
    codes = [r[0] for r in a]; dup = sorted({c for c in codes if codes.count(c) > 1})
    if dup: raise Problem(rel, f'duplicate item codes {dup}')
    return [r + [r[1] * r[2] - r[3]] for r in a], dict(pdf_pages=n, line_items=len(a), item_text_extractors_agree=True, line_key='item code number')


def source_xlsx(path, rel):
    import openpyxl
    ws = openpyxl.load_workbook(path, data_only=False).worksheets[0]; _, tot, body = layout(ws, rel)
    rows = []
    for r in body:
        v = []
        for c in range(1, 5):
            x = ws.cell(r, c).value
            if isinstance(x, str) and x.startswith('='): raise Problem(f'{rel}!{"ABCD"[c - 1]}{r}', 'source line value is a formula; cannot recompute independently')
            v.append(as_int(x, f'{rel}!{"ABCD"[c - 1]}{r}'))
        rows.append(v + [v[1] * v[2] - v[3]])
    cache = openpyxl.load_workbook(path, data_only=True).worksheets[0]
    stored = {k: cache.cell(r, 2).value for k, r in tot.items()}
    return rows, dict(lines=len(rows), stored_cell_totals=stored, stored_cells_differ_from_recalculation=[k for k in ('units', 'discount', 'net') if stored.get(k) != totals(rows)[k]],
                      line_key='Line')


# ------------------------------------------------------------------------------------------------ main
def verify(task, root, source='A', ledger=None, final=None):
    t0 = time.monotonic(); root = Path(root); prod = f'products/{source}'
    rep = dict(status='FAIL', task=task, source=None, summary='', checks={}, mismatches=[], facts={}, files={})
    def rel_file(rel):
        p = root / rel
        if not p.is_file(): raise Problem(rel, 'file missing')
        rep['files'][rel] = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
        return p
    def check(name, fn):
        try: probs = fn() or []
        except Problem as e: probs = [(e.where, e.detail)]
        except Exception as e: probs = [(name, f'unreadable: {type(e).__name__}: {str(e)[:200]}')]
        rep['checks'][name] = not probs
        for w, d in probs[:MAX_LISTED]: rep['mismatches'].append(dict(check=name, where=w, detail=d))
        if len(probs) > MAX_LISTED: rep['mismatches'].append(dict(check=name, where='...', detail=f'{len(probs) - MAX_LISTED} more'))
        return not probs
    if task not in TASKS:
        rep['mismatches'].append(dict(check='task', where=str(task), detail='unknown workflow')); rep['summary'] = 'FAIL: unknown workflow'; return rep
    src_rel = f'inputs/{source}.' + dict(pg='csv', invoice='pdf', doc='xlsx', slides='xlsx')[task]; rep['source'] = src_rel
    S = {}
    def src():
        rows, facts = dict(pg=source_pg, invoice=source_invoice, doc=source_xlsx, slides=source_xlsx)[task](rel_file(src_rel), src_rel)
        S['rows'] = rows; rep['facts'].update(source_file=src_rel, **facts)
    if not check('source_recomputed', src):
        rep['summary'] = f'FAIL: {src_rel} could not be recomputed; no product was accepted'; rep['seconds'] = round(time.monotonic() - t0, 2); return rep
    rows = S['rows']; tot = totals(rows)
    key = (lambda r: (r[0], r[2])) if task == 'pg' else (lambda r: r[0])
    ordered = task != 'pg'
    rep['facts'].update(lines=[dict(zip(('line', 'units', 'unit_price', 'discount', 'net'), r)) for r in rows], line_count=len(rows), totals=tot)

    def final_stage():
        m = final.get('metrics') if isinstance(final, dict) else final
        if not isinstance(m, (list, tuple)) or len(m) != 3: raise Problem('run_workflow final', f'no final stage readings ({final!r:.80})')
        got = dict(zip(('units', 'discount', 'net'), [as_int(x, 'run_workflow final') for x in m])); rep['facts']['final_stage_readings'] = got
        return compare_totals('run_workflow final stage readings', got, tot)
    check('final_stage_readings', final_stage)

    def items():
        rel = f'{prod}/items.csv'
        with open(rel_file(rel), newline='') as f: rr = list(csv.reader(f))
        if len(rr) < 2: raise Problem(rel, 'no item rows')
        got = [[as_int(x, f'{rel} row {i}') for x in r] for i, r in enumerate(rr[1:], 2)]
        return compare_rows(rel, got, [r[:4] for r in rows], key=key, ordered=ordered)
    def formula_book(rel):
        def f():
            import openpyxl
            ws = openpyxl.load_workbook(rel_file(rel), data_only=False).worksheets[0]; _, _, body = layout(ws, rel)
            got = [[as_int(ws.cell(r, c).value, f'{rel}!{"ABCD"[c - 1]}{r}') for c in range(1, 5)] for r in body]
            return formula_problems(ws, rel) + compare_rows(rel, got, [r[:4] for r in rows], key=key, ordered=ordered)
        return f
    def recalculated(rel, fresh):
        def f():
            p = rel_file(rel)
            if fresh: wb = lo_recalc(p); where = rel + ' (recalculated now)'
            else:
                import openpyxl
                wb = openpyxl.load_workbook(p, data_only=True); where = rel + ' (stored values)'
            got, t = values_book(wb, where)
            rep['facts'].setdefault('workbook_totals', {})[where] = t
            return compare_rows(where, got, rows, key=key, ordered=ordered) + compare_totals(where + ' totals', t, tot)
        return f
    if task in ('pg', 'invoice'):
        check('items_csv', items)
        check('workbook_formulas', formula_book(f'{prod}/report.xlsx'))
        check('workbook_recalculated', recalculated(f'{prod}/report.xlsx', True))
        check('verified_workbook_values', recalculated(f'{prod}/verified/report.xlsx', False))
    if task == 'invoice':
        def ledger_json():
            rel = f'{prod}/ledger.json'; j = json.loads(rel_file(rel).read_text())
            got = [[as_int(x, rel) for x in r] for r in j.get('rows') or []]
            m = list(j.get('metrics') or [])
            return compare_rows(rel, got, rows, key=key) + compare_totals(rel + ' metrics', dict(zip(('units', 'discount', 'net'), m)), tot)
        check('ledger_json', ledger_json)
        def live():
            if ledger is None: raise Problem('SQL ledger', 'no live read-back available')
            try: r = ledger()
            except Exception as e: raise Problem('SQL ledger', f'read-back failed: {type(e).__name__}: {str(e)[:160]}')
            if not isinstance(r, dict) or not r.get('ok'): raise Problem('SQL ledger', 'read-back failed: ' + str((r or {}).get('error') if isinstance(r, dict) else r)[:160])
            tbl = 'SQL table ' + str(r.get('table'))
            if not r.get('exists'): raise Problem(tbl, 'ledger table does not exist (nothing committed)')
            cols = list(r.get('columns') or [])
            if len(cols) != 5: raise Problem(tbl, f'unexpected columns {cols}')
            got = [[as_int(x, f'{tbl} row {i}') for x in row] for i, row in enumerate(r.get('rows') or [], 1)]
            st = totals(got)
            rep['facts']['ledger'] = dict(table=r.get('table'), columns=cols, rows=len(got), distinct_lines=len({x[0] for x in got}), sums=st, read_only=r.get('read_only'))
            return compare_rows(tbl, got, rows, key=key) + compare_totals(tbl + ' sums', st, tot)
        check('ledger_live_sql', live)
    if task in ('doc', 'slides'):
        check('recalculated_source_workbook', recalculated(f'{prod}/verified/{source}.xlsx', False))
    if task == 'doc':
        def docx():
            from docx import Document
            rel = f'{prod}/quote.docx'; f = Document(str(rel_file(rel)))
            if not f.tables: raise Problem(rel, 'no editable table')
            got = table_rows([[c.text for c in r.cells] for r in f.tables[0].rows], rel + ' table 1')
            t = labelled_totals('\n'.join(p.text for p in f.paragraphs), rel + ' paragraphs'); rep['facts']['docx_totals'] = t
            return compare_rows(rel + ' table 1', got, rows, key=key, ordered=True) + compare_totals(rel + ' totals', t, tot)
        check('word_editable', docx)
    if task == 'slides':
        def pptx():
            from pptx import Presentation
            rel = f'{prod}/overview.pptx'; sl = list(Presentation(str(rel_file(rel))).slides); rep['facts']['slides'] = len(sl)
            if len(sl) != 2: raise Problem(rel, f'{len(sl)} slides; expected a summary slide and a channel detail slide')
            t = labelled_totals('\n'.join(sh.text_frame.text for sh in sl[0].shapes if sh.has_text_frame), rel + ' slide 1'); rep['facts']['pptx_totals'] = t
            tabs = [sh.table for sh in sl[1].shapes if getattr(sh, 'has_table', False)]
            if len(tabs) != 1: raise Problem(rel + ' slide 2', f'{len(tabs)} tables; expected 1 channel table')
            got = table_rows([[c.text for c in r.cells] for r in tabs[0].rows], rel + ' slide 2 table')
            return compare_totals(rel + ' slide 1', t, tot) + compare_rows(rel + ' slide 2 table', got, rows, key=key, ordered=True)
        check('powerpoint_editable', pptx)
    if task in ('doc', 'slides'):
        def pdf():
            rel = f'{prod}/verified/' + ('quote.pdf' if task == 'doc' else 'overview.pdf'); n, lay, py = pdf_text(rel_file(rel))
            want = 1 if task == 'doc' else 2; rep['facts']['pdf_pages'] = n
            if not n == want == len(lay): return [(rel, f'{n} pages (text pages {len(lay)}); expected {want}')]
            tp, rp = 0, (0 if task == 'doc' else 1)
            t = labelled_totals(lay[tp], f'{rel} page {tp + 1}'); rep['facts']['pdf_totals'] = t
            out = compare_totals(f'{rel} page {tp + 1}', t, tot) + compare_rows(f'{rel} page {rp + 1}', int_lines(lay[rp]), rows, key=key, ordered=True)
            for pg, need in ((tp, list(tot.values())), (rp, [r[4] for r in rows])):
                miss = [v for v in need if v not in numbers(py[pg])]
                if miss: out.append((f'{rel} page {pg + 1} (second extractor)', f'values not found: {miss[:8]}'))
            return out
        check('pdf_pages_values', pdf)
    ok = bool(rep['checks']) and all(rep['checks'].values()) and not rep['mismatches']
    rep['status'] = 'PASS' if ok else 'FAIL'
    f = rep['facts']; bits = [f'{len(rows)} lines', f"units {tot['units']}", f"discount {tot['discount']}", f"net {tot['net']}"]
    if task == 'pg': bits.append(f"invoices left out as cancelled {f.get('cancelled_invoices')}")
    if task == 'invoice' and 'ledger' in f: bits.append(f"ledger rows {f['ledger']['rows']} (distinct lines {f['ledger']['distinct_lines']})")
    if task in ('doc', 'slides') and 'pdf_pages' in f: bits.append(f"PDF pages {f['pdf_pages']}")
    bad = sorted({m['check'] for m in rep['mismatches']})
    rep['summary'] = f"{rep['status']}: recomputed from {src_rel}: " + ', '.join(bits) + (f"; failed: {', '.join(bad)}" if bad else f"; {len(rep['checks'])} checks agree")
    rep['seconds'] = round(time.monotonic() - t0, 2)
    return rep


# ------------------------------------------------------------------------------------------------ compact evidence
def _labels(task, source):
    pdf = 'quote.pdf' if task == 'doc' else 'overview.pdf'
    return dict(final_stage_readings='final readings', items_csv='items.csv', workbook_formulas='report.xlsx formulas',
                workbook_recalculated='report.xlsx LibreOffice recalc', verified_workbook_values='verified/report.xlsx', ledger_json='ledger.json',
                ledger_live_sql='live SQL ledger (read-only)', recalculated_source_workbook=f'verified/{source}.xlsx',
                word_editable='quote.docx table+totals', powerpoint_editable='overview.pptx 2 slides+table', pdf_pages_values=f'verified/{pdf} pages+values',
                source_recomputed='source file')


def compact(rep, source='A'):
    """Short, precise evidence from a full verify() receipt: status, recomputed source, which finished products matched,
    recomputed totals (units; discount and net in integer cents), task facts; on failure the first located mismatch."""
    rep = rep if isinstance(rep, dict) else {}
    task = rep.get('task'); f = rep.get('facts') or {}; ch = rep.get('checks') or {}; lab = _labels(task, source)
    out = dict(status='PASS' if rep.get('status') == 'PASS' else 'FAIL', recomputed_from=rep.get('source') or 'unknown')
    good = [lab.get(k, k) for k, v in ch.items() if v and k != 'source_recomputed']
    bad = [lab.get(k, k) for k, v in ch.items() if not v]
    if good: out['matched'] = f'products/{source}/: ' + ', '.join(good)
    mm = rep.get('mismatches') or []
    if out['status'] != 'PASS':
        out['failed'] = ', '.join(bad) or ', '.join(sorted({str(m.get('check')) for m in mm})) or 'verifier'
        m = mm[0] if mm else {}
        out['mismatch'] = (f"{m.get('where')}: {m.get('detail')}" if m else 'no located mismatch reported')[:220]
        if len(mm) > 1: out['more_mismatches'] = len(mm) - 1
    t = f.get('totals')
    if isinstance(t, dict):
        out.update(lines=f.get('line_count'), units=t.get('units'), discount_cents=t.get('discount'), net_cents=t.get('net'))
    if task == 'pg' and 'cancelled_invoices' in f: out['cancelled_invoices'] = f['cancelled_invoices']
    if task == 'invoice' and isinstance(f.get('ledger'), dict):
        out['sql_rows_read_live'] = f['ledger'].get('rows'); out['sql_unique_lines'] = f['ledger'].get('distinct_lines')
    if task in ('doc', 'slides') and 'pdf_pages' in f: out['pdf_pages'] = f['pdf_pages']
    if task == 'slides' and f.get('lines'): out['channel_net_cents'] = ' '.join(f"{x['line']}:{x['net']}" for x in f['lines'])
    return out
