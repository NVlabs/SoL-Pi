# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import hashlib,http.client,importlib.util,io,json,os,re,shutil,stat,subprocess,sys,tempfile,time
from typing import Annotated, Optional
# POST the documented stages to /engine in order. Stage receipts prevent duplicate writes.
# Recheck the source, workbook and live SQL ledger independently of the producer.
# The report is enabled by default. Return status and located mismatches to the caller
# and send the full verification receipt to the relay for auditing.
sys.dont_write_bytecode=True   # the verifier is loaded at import; never leave __pycache__ in the (normally read-only) tool tree
HERE=os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0,HERE)
for _p in os.environ.get('PYTHONPATH','').split(os.pathsep)+[os.path.join(os.path.dirname(sys.prefix),'libs')]:
    if _p and os.path.isdir(_p) and _p not in sys.path:sys.path.append(_p)
def _load_verifier():
    spec=importlib.util.spec_from_file_location('office_verify_c',os.path.join(HERE,'office_verify.py'))
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
V=_load_verifier()
VOLATILE=re.compile(r'\b(NOW|TODAY|RAND|RANDBETWEEN|RANDARRAY|OFFSET|INDIRECT|INFO|CELL)\s*\(',re.I)
MEMO={}                      # (workbook sha256, soffice path) -> recalculated xlsx bytes; this process (= this session) only
STATE=dict(n=0,files=None)   # previous call's file digests (change detection)
CUR=dict(hits=0,misses=0,bypass=0,reasons=[])
def _volatile(data):
    try:
        import openpyxl
        wb=openpyxl.load_workbook(io.BytesIO(data),data_only=False)
        if getattr(wb,'_external_links',None):return 'external links'
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for c in row:
                    if isinstance(c.value,str) and c.value.startswith('=') and VOLATILE.search(c.value):return 'volatile function at '+c.coordinate
        return None
    except Exception as e:return 'unreadable for reuse check: '+type(e).__name__
def _recalc_bytes(name,data):
    # same LibreOffice invocation as office_verify.lo_recalc (private scratch copy, throw-away profile); returns the output bytes
    from pathlib import Path
    tmp=tempfile.mkdtemp(prefix='vf-lo-')
    try:
        src=os.path.join(tmp,'in.xlsx');out=os.path.join(tmp,'out');os.mkdir(out)
        with open(src,'wb') as f:f.write(data)
        env=dict(os.environ,HOME=tmp,TMPDIR=tmp,XDG_CACHE_HOME=tmp,XDG_CONFIG_HOME=tmp)
        r=subprocess.run([V._which('soffice'),'-env:UserInstallation='+Path(tmp,'profile').as_uri(),'--headless','--convert-to','xlsx',
                          '--outdir',out,src],cwd=tmp,env=env,capture_output=True)
        res=os.path.join(out,'in.xlsx')
        if r.returncode or not os.path.isfile(res):raise V.Problem(name,f'LibreOffice recalculation produced no output (rc {r.returncode})')
        with open(res,'rb') as f:return f.read()
    finally:shutil.rmtree(tmp,ignore_errors=True)
def lo_recalc_reuse(path):
    import openpyxl
    name=os.path.basename(str(path))
    with open(path,'rb') as f:data=f.read()     # key and recalculation use the same bytes (no read/recalc race)
    why=_volatile(data)
    if why:
        CUR['bypass']+=1;CUR['reasons'].append(why);out=_recalc_bytes(name,data)
    else:
        key=(hashlib.sha256(data).hexdigest(),shutil.which('soffice'))
        if key in MEMO:CUR['hits']+=1;out=MEMO[key]
        else:
            out=_recalc_bytes(name,data);MEMO[key]=out;CUR['misses']+=1   # only successful recalculations are kept
    return openpyxl.load_workbook(io.BytesIO(out),data_only=True)
V.lo_recalc=lo_recalc_reuse
def post(obj):
    c=http.client.HTTPConnection('127.0.0.1',int(os.environ['CX_PORT']))
    c.request('POST','/engine',json.dumps(obj))
    r=c.getresponse();out=json.loads(r.read());c.close()
    return out
def chain(source):
    if source!='A':raise ValueError('Only the registered input "A" exists.')
    stages=os.environ['CX_OPERATIONS'].split(',');done=[]
    for action in stages:
        c=http.client.HTTPConnection('127.0.0.1',int(os.environ['CX_PORT']))
        c.request('POST','/engine',json.dumps([action,source]))
        r=c.getresponse();obj=json.loads(r.read());c.close()
        if not obj['ok']:raise RuntimeError(action+': '+obj['error'])
        done.append(action)
    return dict(source=source,stages=done,products='products/'+source+'/',final=obj['data']),stages
def root():
    cwd=os.getcwd()
    if os.path.isdir(os.path.join(cwd,'products')):return cwd
    alt=os.path.join(os.path.dirname(os.environ.get('STUDIO_NATIVE_DIR','/nonexistent')),'ws')
    return alt if os.path.isdir(os.path.join(alt,'products')) else cwd
def readback(source,stages,final,post_fn,root_fn):
    t=time.time()
    try:
        task=V.task_from_stages(stages)
        ledger=(lambda:post_fn({'vf':'ledger','source':source})) if task=='invoice' else None
        rep=V.verify(task,root_fn(),source=source,ledger=ledger,final=final)
    except Exception as e:
        rep=dict(status='FAIL',summary='FAIL: verification could not run',checks={},mismatches=[dict(check='verifier',where='run_workflow',detail=(type(e).__name__+': '+str(e))[:300])],facts={},files={})
    return rep,t
def verification(rep,short,changed,reuse_note,where):
    """Verification evidence (office_verify.compact) + checks count; on FAIL every located mismatch instead of the first + count."""
    ch=rep.get('checks') or {}
    out=dict(short)
    out['checks']=f"{sum(1 for v in ch.values() if v)}/{len(ch)} agree"
    if out.get('status')!='PASS':
        mm=rep.get('mismatches') or []
        out.pop('mismatch',None);out.pop('more_mismatches',None)
        out['mismatches']=[(f"{m.get('where')}: {m.get('detail')}")[:220] for m in mm] or [short.get('mismatch','no located mismatch reported')]
    if changed:out['changed_since_last']=changed
    if reuse_note:out['reused']=reuse_note
    out['full_readback']=where
    return out
# ------------------------------------------------------------------ report=true: Markdown reconciliation report from PASS evidence
def _money(c):
    try:c=int(c)
    except Exception:return str(c)
    s='-' if c<0 else '';a=abs(c)
    return f"{c} cents ({s}${a//100:,}.{a%100:02d})"
def _cell(v):return str(v).replace('|','\\|').replace('\n',' ')
def _human(k):return k.replace('_',' ')
def _tot(t):
    return ', '.join(f"{k} {_money(v) if k!='units' else v}" for k,v in (t or {}).items()) if isinstance(t,dict) else _cell(t)
TOP=('source_file','lines','line_count','totals','final_stage_readings','workbook_totals','ledger')
def render_report(rep,source):
    """Markdown built only from a PASS verify() receipt (no other input). Deterministic: same evidence -> same bytes."""
    task=rep.get('task');f=rep.get('facts') or {};ch=rep.get('checks') or {};t=f.get('totals') or {}
    lab=V._labels(task,source);src=rep.get('source') or f.get('source_file');n=len(ch)
    o=[];L=o.append
    L(f"# Reconciliation report: input {source}");L('')
    L(f"**Status: PASS** ({n}/{n} independent checks agree; no discrepancies found).");L('')
    L(f"Saved by the `run_workflow` tool (automatically on PASS; report=false opts out) from its own independent, read-only verification of the current workspace state. "
      f"The verification is separate from the producing workflow stages: it re-read the source file `{src}`, recomputed every line and the totals from it, "
      f"and compared the finished products in `products/{source}/` with that recomputation. The figures below are that automated verification's readings; "
      f"they are not a manual review.");L('')
    L('## Verified readings');L('');L('| Reading | Value |');L('|---|---|')
    L(f"| Source file | `{src}` |")
    if 'line_count' in f:L(f"| Lines ({_cell(f.get('line_key') or 'line key')}) | {f['line_count']} |")
    if 'units' in t:L(f"| Total units | {t['units']} |")
    if 'discount' in t:L(f"| Total discount | {_money(t['discount'])} |")
    if 'net' in t:L(f"| Net amount (after discounts) | {_money(t['net'])} |")
    led=f.get('ledger') if isinstance(f.get('ledger'),dict) else None
    if led:L(f"| SQL ledger rows read live (read-only query) | {led.get('rows')} rows, {led.get('distinct_lines')} distinct lines |")
    for k,v in f.items():
        if k in TOP or k=='line_key' or isinstance(v,(dict,list)):continue
        L(f"| {_cell(_human(k)).capitalize()} | {_cell(v)} |")
    for k,v in f.items():
        if k not in TOP and isinstance(v,list):L(f"| {_cell(_human(k)).capitalize()} | {_cell(', '.join(map(str,v)) or 'none')} |")
    L('');L('## Independent checks');L('');L('| Check | Compared against the recomputation from the source | Result |');L('|---|---|---|')
    for k,v in ch.items():L(f"| {_cell(lab.get(k,k))} (`{k}`) | {_cell(_detail(k,f,source))} | {'matched' if v else 'MISMATCH'} |")
    wt=f.get('workbook_totals') or {}
    if wt or 'final_stage_readings' in f or led:
        L('');L('## Readings taken from the finished products');L('')
        if 'final_stage_readings' in f:L(f"- workflow final stage readings: {_tot(f['final_stage_readings'])}")
        for w,x in wt.items():L(f"- {w}: {_tot(x)}")
        if led:L(f"- live SQL ledger `{led.get('table')}` (columns {', '.join(map(str,led.get('columns') or []))}; read-only {led.get('read_only')}): "
                 f"{led.get('rows')} rows, {led.get('distinct_lines')} distinct lines, sums {_tot(led.get('sums'))}")
        for k in ('docx_totals','pptx_totals','pdf_totals'):
            if k in f:L(f"- {_human(k)}: {_tot(f[k])}")
    rows=f.get('lines') or []
    if rows:
        cols=list(rows[0].keys())
        L('');L(f"## Line detail (recomputed from `{src}`; amounts in integer cents)");L('')
        L('| '+' | '.join(_human(c) for c in cols)+' |');L('|'+'---|'*len(cols))
        for r in rows:L('| '+' | '.join(_cell(r.get(c)) for c in cols)+' |')
    L('');L('## Discrepancies');L('');L(f"None. All {n} checks agree with the recomputation from `{src}`.")
    fl=rep.get('files') or {}
    if fl:
        L('');L('## Files read (sha256 prefix)');L('')
        for k,v in fl.items():L(f"- `{k}`: {v}")
    return '\n'.join(o)+'\n'
def _detail(k,f,source):
    p=f'products/{source}/'
    return dict(source_recomputed=f"{f.get('source_file')} re-read and every line recomputed",
                final_stage_readings='workflow final stage readings vs recomputed totals',
                items_csv=f'{p}items.csv rows (line, units, unit price, discount)',
                workbook_formulas=f'{p}report.xlsx line rows and formula cells',
                workbook_recalculated=f'{p}report.xlsx recalculated now by LibreOffice: every line and the totals',
                verified_workbook_values=f'{p}verified/report.xlsx stored values: every line and the totals',
                ledger_json=f'{p}ledger.json rows and metrics',
                ledger_live_sql='posted SQL ledger read live (read-only query): rows, distinct lines and sums',
                recalculated_source_workbook=f'{p}verified/{source}.xlsx values',
                word_editable=f'{p}quote.docx table rows and totals', powerpoint_editable=f'{p}overview.pptx slides, totals and table',
                pdf_pages_values='verified PDF page count, totals and line values').get(k,k)
def _known_path(nd):return os.path.join(nd,'compact','reports-written.json')
def _known(nd):
    try:
        with open(_known_path(nd)) as fh:return set(json.load(fh))
    except Exception:return set()
def _remember(nd,sha):
    k=_known(nd)|{sha};os.makedirs(os.path.join(nd,'compact'),exist_ok=True)
    tmp=_known_path(nd)+f'.{os.getpid()}.tmp'
    with open(tmp,'w') as fh:json.dump(sorted(k),fh)
    os.replace(tmp,_known_path(nd))
def _sha_nofollow(path):
    fd=os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
    try:
        h=hashlib.sha256()
        while True:
            b=os.read(fd,1<<16)
            if not b:break
            h.update(b)
        return h.hexdigest()
    finally:os.close(fd)
def save_report(root,text,nd):
    """report.md in the workspace root: created no-clobber, or replaced only if the current file is one this tool wrote."""
    path=os.path.join(root,'report.md');data=text.encode();sha=hashlib.sha256(data).hexdigest()
    out=dict(path='report.md',bytes=len(data),sha256=sha[:16])
    try:st=os.lstat(path)
    except FileNotFoundError:st=None
    if st is not None:
        if not stat.S_ISREG(st.st_mode):return dict(path='report.md',status='not_written',reason='report.md exists and is not a regular file (e.g. a symlink); left unchanged')
        cur=_sha_nofollow(path)
        if cur==sha:return dict(out,status='unchanged',reason='identical report already saved for this verified state')
        if cur not in _known(nd):return dict(path='report.md',status='not_written',reason='report.md already exists and was not written by run_workflow; left unchanged')
    tmp=os.path.join(root,f'.report.md.{os.getpid()}.{STATE["n"]}.tmp')
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o644)
    try:
        with os.fdopen(fd,'wb') as fh:fh.write(data);fh.flush();os.fsync(fh.fileno())
        if st is None:
            try:os.link(tmp,path)                       # atomic no-clobber: fails if report.md appeared meanwhile
            except FileExistsError:return dict(path='report.md',status='not_written',reason='report.md appeared while saving; left unchanged')
            except OSError:                             # filesystem without hard links: exclusive create
                fd2=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o644)
                with os.fdopen(fd2,'wb') as fh:fh.write(data);fh.flush();os.fsync(fh.fileno())
        else:
            st2=os.lstat(path)
            if not stat.S_ISREG(st2.st_mode) or (st2.st_ino,st2.st_dev)!=(st.st_ino,st.st_dev) or _sha_nofollow(path) not in _known(nd):
                return dict(path='report.md',status='not_written',reason='report.md changed while saving; left unchanged')
            os.replace(tmp,path)                         # replaces the directory entry itself; never writes through a link
    finally:
        try:os.unlink(tmp)
        except FileNotFoundError:pass
    _remember(nd,sha)
    return dict(out,status='written' if st is None else 'replaced',replaced='earlier report.md saved by run_workflow' if st is not None else None)
def report_step(rep,short,source,root_dir,nd):
    if short.get('status')!='PASS' or rep.get('status')!='PASS':
        r=dict(path='report.md',status='not_written',reason='verification did not PASS; no report is written on FAIL')
        try:
            if os.path.isfile(os.path.join(root_dir,'report.md')) and not os.path.islink(os.path.join(root_dir,'report.md')) \
               and _sha_nofollow(os.path.join(root_dir,'report.md')) in _known(nd):
                r['existing']='report.md saved by an earlier PASS call does not reflect this state'
        except OSError:pass
        return r,None
    try:text=render_report(rep,source)
    except Exception as e:return dict(path='report.md',status='not_written',reason='report could not be built: '+type(e).__name__),None
    try:r=save_report(root_dir,text,nd)
    except Exception as e:r=dict(path='report.md',status='not_written',reason='could not save: '+type(e).__name__+': '+str(e)[:120])
    return {k:v for k,v in r.items() if v is not None},text
# terse current completion status (verification.completion), derived only from THIS call's checks and report outcome.
# verified = checks that agree now; failed = checks that disagree now; unknown = what this call did not or could not verify.
# Never claims the task is done; a later change is only covered by a later call.
REPORT_TOOL=('written','replaced','unchanged')
def completion(rep,short,rr,report_on,root_dir):
    ch=rep.get('checks') or {};ok_=short.get('status')=='PASS' and rep.get('status')=='PASS'
    out=dict(state='verified now' if ok_ and ch else 'failed now' if ch else 'unknown: verification could not run',
             verified=[k for k,v in ch.items() if v],failed=[k for k,v in ch.items() if not v],unknown=[])
    if not ch:out['unknown'].append('all checks (verifier error; see mismatches)')
    try:present=os.path.lexists(os.path.join(root_dir,'report.md'))
    except Exception:present=False
    st=(rr or {}).get('status');why=str((rr or {}).get('reason') or '')
    if not report_on:
        out['report']='off (report=false): not written or checked by this call'
        if present:out['unknown'].append('report.md (present; not checked: report=false)')
    elif st in REPORT_TOOL:out['report']=f'report.md {st}: matches this verified state'
    elif 'did not PASS' in why:
        out['report']='not saved (verification failed)'+('; the earlier tool report.md does not reflect this state' if (rr or {}).get('existing') else '')
        if present and not (rr or {}).get('existing'):out['unknown'].append('report.md (not written by this tool; not checked)')
    else:
        out['report']='not saved: '+why[:120]
        if present:out['unknown'].append('report.md (not written by this tool; not checked)')
    if not ch:out['next']='nothing is verified for this state; resolve the verifier error, then call again'
    elif not ok_:out['next']='fix only the failed items (located in mismatches), keep the verified ones, then call again to recheck'
    elif report_on and st in REPORT_TOOL:out['next']='reuse the verified products and report.md as they are; checks not listed here are not covered; call again after any change'
    elif present:out['next']='reuse the verified products as they are; report.md was not checked here, keep it consistent with the readings above; call again after any change'
    else:out['next']='reuse the verified products as they are; no report.md was saved by this call; call again after any change'
    return out
def respond(source,report=None,chain_fn=chain,post_fn=post,root_fn=root):
    t0=time.monotonic()
    arg='omitted' if report is None else bool(report)   # what the caller passed (trace audit)
    report=report is not False                          # effective: omitted or true -> save on PASS; false -> opt out
    res,stages=chain_fn(source)
    for k in ('hits','misses','bypass'):CUR[k]=0
    CUR['reasons']=[]
    rep,t=readback(source,stages,res['final'],post_fn,root_fn)
    try:short=V.compact(rep,source)
    except Exception as e:
        m=(rep.get('mismatches') or [{}])[0]
        short=dict(status='FAIL',failed='verifier',mismatch=(str(m.get('where'))+': '+str(m.get('detail')))[:220])
    v_text=json.dumps(dict(res,verification=short))           # what the verification server would have returned for the same state
    STATE['n']+=1;n=STATE['n']
    files=dict(rep.get('files') or {});prev=STATE['files']
    changed=None if prev is None else sorted(k for k in set(prev)|set(files) if prev.get(k)!=files.get(k))[:8]
    STATE['files']=files
    rd=root_fn()
    nd=os.environ.get('STUDIO_NATIVE_DIR') or os.path.join(os.path.dirname(rd),'evidence')
    path=os.path.join(nd,'compact',f'readback-{n:03d}.json')
    try:where=os.path.relpath(path,rd)
    except ValueError:where=path
    note=(f"recalc x{CUR['hits']}, same sha256") if CUR['hits'] else None   # terse; details in the read-back/relay 'c' record
    res['verification']=verification(rep,short,changed,note,where)
    rtext=None
    if report:
        rr,rtext=report_step(rep,short,source,rd,nd);res['verification']['report']=rr
    c0_text=json.dumps(res)                                   # Serialize without completion for response-size accounting.
    try:comp=completion(rep,short,res['verification'].get('report'),report,rd)
    except Exception as e:comp=dict(state='unknown: completion status could not be built',error=type(e).__name__)
    res['verification']['completion']=comp
    text=json.dumps(res)
    rr=res['verification'].get('report') or {}
    c=dict(n=n,v_equiv_bytes=len(v_text.encode()),c_bytes=len(text.encode()),reuse_hits=CUR['hits'],reuse_misses=CUR['misses'],
           reuse_bypass=CUR['bypass'],bypass_reasons=CUR['reasons'][:4],changed=changed,files=files,status=short.get('status'),
           report_requested=bool(report),report_arg=arg,report_mode='auto' if report else 'off',
           report_status=rr.get('status'),report_reason=rr.get('reason'),
           report_bytes=len(rtext.encode()) if rtext is not None else None,
           report_sha256=hashlib.sha256(rtext.encode()).hexdigest() if rtext is not None else None,
           seconds=round(time.monotonic()-t0,2),readback=path,
           completion=comp,c0_equiv_bytes=len(c0_text.encode()),c0_equiv_sha256=hashlib.sha256(c0_text.encode()).hexdigest())
    try:
        os.makedirs(os.path.dirname(path),exist_ok=True)
        with open(path,'w') as f:json.dump(dict(n=n,receipt=rep,response=text,c=c,report_text=rtext),f,indent=1,default=str)
    except Exception as e:c['readback_error']=type(e).__name__
    try:post_fn({'vf':'receipt','started':t,'receipt':rep,'response':text,'c':c})
    except Exception:pass
    return text
DESCRIPTION=("Run the installed workflow's documented operations in order on a registered input (only \"A\" is registered). Produces the "
    "standard artifacts in products/<source>/ and returns the final stage readings. Already completed operations are reused, not repeated. "
    "Every call then runs an independent read-only verification, separate from the producing stages: it re-reads the source file, "
    "recomputes every line and the totals, and checks the finished products against them (e.g. items.csv, report.xlsx formulas plus a fresh "
    "LibreOffice recalculation, verified/ copies; for ledger workflows also ledger.json and a live read-only SQL query of the posted rows). "
    "Returned under \"verification\": PASS/FAIL, what matched, the verified readings (line count, units, discount and net in integer cents, "
    "task facts such as cancelled invoices or SQL rows read live) and every located discrepancy. "
    "Automatic report: when that verification PASSes, the same call saves it as a Markdown reconciliation report, report.md in the "
    "workspace root (the folder holding products/): only the independently verified readings (counts, units, discount, net cents, task facts), "
    "every check and what it compared, and discrepancies. \"verification\".\"report\" says written/replaced/unchanged/not_written and why. "
    "Nothing is written on FAIL; a report.md this tool did not write (your own or edited file, or a symlink) is never replaced or followed; "
    "calling again on the same state leaves it unchanged. report=false: no report (your own implementation).")
REPORT_HELP=("Omit (default) or true: on a PASS, save the verification as report.md in the workspace root. false: opt out, nothing saved. "
    "Not written on FAIL; never replaces a report.md not written by this tool.")
if __name__=='__main__':
    import asyncio
    from mcp.server.fastmcp import FastMCP
    from pydantic import Field
    svc=FastMCP('office-workflow')
    @svc.tool(description=DESCRIPTION)
    def run_workflow(source:str,report:Annotated[Optional[bool],Field(description=REPORT_HELP)]=None)->str:
        return respond(source,report)
    if '--schema' in sys.argv:print(json.dumps({'tools':[s.model_dump(mode='json',exclude_none=True)for s in asyncio.run(svc.list_tools())]}))
    else:svc.run()
