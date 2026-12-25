# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Portable regression test for the deployed office_verify.py (verify/compact) and service.py (response assembly), doc workflow.

Place beside office_verify.py and service.py (or set VF_TOOL_DIR to their folder). Needs only what office_verify needs for the doc
workflow: openpyxl, python-docx, pypdf and poppler `pdftotext` on PATH (no LibreOffice, network, database or credentials).
Optional real producer output: VF_QUOTE_FIXTURE=<folder with inputs/A.xlsx, products/A/quote.docx, products/A/verified/A.xlsx,
products/A/verified/quote.pdf> (default ./fixture_doc_ws beside this file; that class is skipped only if neither is present).
Every expected figure is computed by this test from its own fixture data; nothing is taken from office_verify."""
import hashlib, http.server, json, os, shutil, sys, tempfile, threading, unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, os.environ.get('VF_TOOL_DIR') or str(HERE))
import service              # noqa: E402  (first: adds the deployment's library folder to sys.path exactly as at run time)
import office_verify as OV  # noqa: E402

LABELS = ('Units', 'Discount', 'Net')
HEAD = ('Line', 'Units', 'Unit cents', 'Discount cents', 'Net cents')
ROWS = [[1, 12, 1450, 300], [2, 5, 2299, 0], [3, 40, 125, 75], [4, 7, 9900, 1250]]
EXPECTED = [64, 1625, 101570]                                    # units, discount cents, net cents of ROWS (hand-checked)
OPS = ['recalc', 'document', 'export']
NEED = ('inputs/A.xlsx', 'products/A/quote.docx', 'products/A/verified/A.xlsx', 'products/A/verified/quote.pdf')


def with_net(rows): return [list(r[:4]) + [r[1] * r[2] - r[3]] for r in rows]
def sums(rows): f = with_net(rows); return [sum(r[1] for r in f), sum(r[3] for r in f), sum(r[4] for r in f)]
def tree(root): return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(root).rglob('*')) if p.is_file()}


def make_pdf(path, lines):
    content = 'BT /F1 11 Tf 72 740 Td 16 TL\n' + ''.join('(' + s.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)') + ') Tj T*\n' for s in lines) + 'ET'
    objs = ['<< /Type /Catalog /Pages 2 0 R >>', '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
            '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
            '<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>', f'<< /Length {len(content)} >>\nstream\n{content}\nendstream']
    out = b'%PDF-1.4\n'; offs = []
    for i, o in enumerate(objs, 1): offs.append(len(out)); out += f'{i} 0 obj\n{o}\nendobj\n'.encode()
    x = len(out)
    out += f'xref\n0 {len(objs) + 1}\n0000000000 65535 f \n'.encode() + ''.join(f'{o:010d} 00000 n \n' for o in offs).encode()
    out += f'trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n'.encode()
    Path(path).write_bytes(out)


def build(root, src=ROWS, prod=None, docx_rows=None, pdf_totals=None):
    """Source workbook (constants + formulas) and the three finished doc products, generated fresh. -> product totals."""
    import openpyxl
    from docx import Document
    root = Path(root); prod = prod or src; full = with_net(prod); tot = sums(prod)
    for d in ('inputs', 'products/A/verified'): (root / d).mkdir(parents=True, exist_ok=True)
    for path, formulas, rows in ((root / 'inputs/A.xlsx', True, src), (root / 'products/A/verified/A.xlsx', False, prod)):
        wb = openpyxl.Workbook(); ws = wb.active; ws.title = 'Detail'; ws['A1'] = 'Quote lines (amounts in cents)'; last = 8 + len(rows)
        for r, (lab, col, v) in enumerate(zip(LABELS, 'BDE', sums(rows)), 4):
            ws[f'A{r}'] = lab; ws[f'B{r}'] = f'=SUM({col}9:{col}{last})' if formulas else v
        for c, h in enumerate(HEAD, 1): ws.cell(8, c, h)
        for i, r in enumerate(with_net(rows), 9):
            for c, v in enumerate(r[:4], 1): ws.cell(i, c, v)
            ws.cell(i, 5, f'=B{i}*C{i}-D{i}' if formulas else r[4])
        wb.save(path)
    doc = Document(); doc.add_paragraph('Quotation')
    for lab, v in zip(LABELS, tot): doc.add_paragraph(f'{lab} {v}')
    tb = doc.add_table(rows=1, cols=5)
    for c, h in zip(tb.rows[0].cells, HEAD): c.text = h
    for r in (docx_rows or full):
        for c, v in zip(tb.add_row().cells, r): c.text = str(v)
    doc.save(str(root / 'products/A/quote.docx'))
    make_pdf(root / 'products/A/verified/quote.pdf', ['Quotation'] + [f'{l} {v}' for l, v in zip(LABELS, pdf_totals or tot)]
             + ['', ' '.join(HEAD)] + [' '.join(map(str, r)) for r in full])
    return tot


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='vf-unit-')); self.addCleanup(shutil.rmtree, self.root, True)

    def assert_fail(self, rep, check, where=''):
        """FAIL everywhere, the failed check named, first mismatch located and copied verbatim into the compact form; no PASS leaks."""
        c = OV.compact(rep)
        self.assertEqual(rep['status'], 'FAIL'); self.assertTrue(rep['summary'].startswith('FAIL'), rep['summary'])
        self.assertIs(rep['checks'].get(check), False, rep['checks'])
        m0 = rep['mismatches'][0]; self.assertTrue(str(m0['where']).startswith(where), m0)
        self.assertEqual(c['status'], 'FAIL'); self.assertTrue(c['failed'])
        self.assertEqual(c['mismatch'], f"{m0['where']}: {m0['detail']}"[:220])
        self.assertNotIn('PASS', json.dumps(c))
        return c


class VerifyDoc(Base):
    def test_valid_generated_quote_passes_with_exact_compact_and_no_writes(self):
        tot = build(self.root); self.assertEqual(tot, EXPECTED)
        before = tree(self.root)
        rep = OV.verify('doc', self.root, final=dict(metrics=tot))
        self.assertEqual(tree(self.root), before)                                    # read-only
        self.assertEqual(rep['status'], 'PASS', rep['mismatches']); self.assertEqual(rep['mismatches'], [])
        self.assertEqual(rep['checks'], dict(source_recomputed=True, final_stage_readings=True, recalculated_source_workbook=True,
                                             word_editable=True, pdf_pages_values=True))
        c = OV.compact(rep)
        self.assertEqual(c, dict(status='PASS', recomputed_from='inputs/A.xlsx',
                                 matched='products/A/: final readings, verified/A.xlsx, quote.docx table+totals, verified/quote.pdf pages+values',
                                 lines=4, units=64, discount_cents=1625, net_cents=101570, pdf_pages=1))
        self.assertLessEqual(len(json.dumps(c)), 550)

    def test_missing_or_tampered_deliverables_fail_closed(self):
        changed = [list(r) for r in ROWS]; changed[2][1] += 1
        docx_bad = with_net(ROWS); docx_bad[1][4] += 100
        cases = [  # name, build kwargs, post-build action, final metrics, failed check, first mismatch location
            ('pdf_missing', {}, lambda r: (r / 'products/A/verified/quote.pdf').unlink(), EXPECTED, 'pdf_pages_values', 'products/A/verified/quote.pdf'),
            ('docx_missing', {}, lambda r: (r / 'products/A/quote.docx').unlink(), EXPECTED, 'word_editable', 'products/A/quote.docx'),
            ('docx_line_net_changed', dict(docx_rows=docx_bad), None, EXPECTED, 'word_editable', 'products/A/quote.docx table 1 line 2'),
            ('pdf_total_changed', dict(pdf_totals=[64, 1625, 101571]), None, EXPECTED, 'pdf_pages_values', 'products/A/verified/quote.pdf page 1 net'),
            ('pdf_truncated', {}, lambda r: (r / 'products/A/verified/quote.pdf').write_bytes((r / 'products/A/verified/quote.pdf').read_bytes()[:200]),
             EXPECTED, 'pdf_pages_values', ''),
            ('products_from_stale_source', dict(src=changed, prod=ROWS), None, EXPECTED, 'recalculated_source_workbook', 'run_workflow final'),
            ('no_final_readings', {}, None, None, 'final_stage_readings', 'run_workflow final'),
        ]
        for name, kw, act, final, check, where in cases:
            with self.subTest(name):
                root = self.root / name; build(root, **kw)
                if act: act(root)
                rep = OV.verify('doc', root, final=dict(metrics=final) if final else None)
                c = self.assert_fail(rep, check, where)
                self.assertEqual(c['net_cents'], sums(kw.get('src', ROWS))[2])           # totals always recomputed from the source


class Engine(http.server.BaseHTTPRequestHandler):
    """Stand-in for the session relay: acknowledges each stage once and records the receipt POST."""
    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers['Content-Length']))); s = self.server
        if isinstance(req, list): s.stages.append(req); out = dict(ok=True, data=dict(metrics=s.metrics))
        else: s.posts.append(req); out = dict(ok=True)
        b = json.dumps(out).encode(); self.send_response(200); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass


class ServiceResponse(Base):
    def setUp(self):
        super().setUp()
        self.srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Engine); self.srv.stages, self.srv.posts, self.srv.metrics = [], [], EXPECTED
        threading.Thread(target=self.srv.serve_forever, daemon=True).start(); self.addCleanup(self.srv.server_close); self.addCleanup(self.srv.shutdown)
        cwd = os.getcwd(); os.chdir(self.root); self.addCleanup(os.chdir, cwd)

    def respond(self, ops=OPS):
        with mock.patch.dict(os.environ, CX_PORT=str(self.srv.server_address[1]), CX_OPERATIONS=','.join(ops)):
            text = service.respond('A')
        self.assertEqual(self.srv.stages, [[s, 'A'] for s in ops])                      # each stage once, in order
        self.assertEqual(len(self.srv.posts), 1); post = self.srv.posts[0]
        self.assertEqual(post['vf'], 'receipt'); self.assertEqual(post['response'], text)  # exact model-visible text kept
        res = json.loads(text); self.assertEqual(res['final'], dict(metrics=EXPECTED))
        return text, res['verification'], post['receipt']

    def test_valid_response_carries_only_compact_pass(self):
        build(self.root); text, v, full = self.respond()
        self.assertEqual(full['status'], 'PASS'); self.assertEqual(v, OV.compact(full))
        self.assertEqual((v['status'], v['units'], v['discount_cents'], v['net_cents'], v['pdf_pages']), ('PASS', 64, 1625, 101570, 1))
        self.assertFalse({'checks', 'mismatches', 'facts', 'files', 'summary'} & set(v))

    def test_tampered_or_unverifiable_response_never_says_pass(self):
        build(self.root); (self.root / 'products/A/quote.docx').unlink()
        text, v, full = self.respond()
        self.assertEqual((full['status'], v['status']), ('FAIL', 'FAIL')); self.assertEqual(v['mismatch'], 'products/A/quote.docx: file missing')
        self.assertNotIn('PASS', text)
        self.srv.stages.clear(); self.srv.posts.clear()
        text, v, full = self.respond(['recalc', 'export'])                                # workflow not identifiable -> verifier error
        self.assertEqual((full['status'], v['status'], v['failed']), ('FAIL', 'FAIL', 'verifier'))
        self.assertTrue(v['mismatch'].startswith('run_workflow: ValueError'), v); self.assertNotIn('PASS', text)

    def test_unregistered_source_rejected_without_engine_call(self):
        with mock.patch.dict(os.environ, CX_PORT=str(self.srv.server_address[1]), CX_OPERATIONS=','.join(OPS)):
            self.assertRaises(ValueError, service.respond, 'B')
        self.assertEqual((self.srv.stages, self.srv.posts), ([], []))


FIX = os.environ.get('VF_QUOTE_FIXTURE') or str(HERE / 'fixture_doc_ws')


@unittest.skipUnless(os.environ.get('VF_QUOTE_FIXTURE') or Path(FIX).is_dir(), 'no tested quote fixture supplied')
class TestedQuoteFixture(Base):
    """Exercise the verifier on an optional producer-generated quote fixture."""
    def copy(self, name):
        dst = self.root / name
        for n in NEED: (dst / n).parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(Path(FIX) / n, dst / n)
        return dst

    def test_real_quote_pass_then_tamper(self):
        import openpyxl
        ws = openpyxl.load_workbook(Path(FIX) / 'inputs/A.xlsx').worksheets[0]       # independent read of the source constants
        hdr = next(r for r in range(1, ws.max_row + 1) if str(ws.cell(r, 1).value).strip() == 'Line'); rows = []; r = hdr + 1
        while ws.cell(r, 2).value is not None: rows.append([int(ws.cell(r, c).value) for c in range(1, 5)]); r += 1
        tot = sums(rows); root = self.copy('ok'); before = tree(root)
        rep = OV.verify('doc', root, final=dict(metrics=tot)); c = OV.compact(rep)
        self.assertEqual(tree(root), before)
        self.assertEqual(rep['status'], 'PASS', rep['mismatches'])
        self.assertEqual((c['status'], c['lines'], c['units'], c['discount_cents'], c['net_cents'], c['pdf_pages']), ('PASS', len(rows), *tot, 1))
        self.assertNotIn('mismatch', c)
        root = self.copy('nodocx'); (root / 'products/A/quote.docx').unlink()
        c = self.assert_fail(OV.verify('doc', root, final=dict(metrics=tot)), 'word_editable', 'products/A/quote.docx')
        self.assertEqual(c['mismatch'], 'products/A/quote.docx: file missing')
        root = self.copy('badpdf')                                                    # PDF swapped for a totals-only page (line rows gone)
        make_pdf(root / 'products/A/verified/quote.pdf', ['Quotation'] + [f'{l} {v}' for l, v in zip(LABELS, tot)])
        self.assert_fail(OV.verify('doc', root, final=dict(metrics=tot)), 'pdf_pages_values', 'products/A/verified/quote.pdf page 1 line')
        root = self.copy('wrongfinal')
        self.assert_fail(OV.verify('doc', root, final=dict(metrics=[tot[0], tot[1], tot[2] + 1])), 'final_stage_readings', 'run_workflow final stage readings net')


if __name__ == '__main__':
    unittest.main(verbosity=2)
