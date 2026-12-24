# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import http.client,json,os,sys,time
# Run the workflow stages in order, then independently read the source and finished products.
# The relay performs read-only ledger queries and stores the full receipt in vf_receipts.jsonl.
# Return a compact summary with the first located mismatch.
HERE=os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0,HERE)
for _p in os.environ.get('PYTHONPATH','').split(os.pathsep)+[os.path.join(os.path.dirname(sys.prefix),'libs')]:
    if _p and os.path.isdir(_p) and _p not in sys.path:sys.path.append(_p)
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
def readback(source,stages,final):
    t=time.time()
    try:
        import office_verify as V
        task=V.task_from_stages(stages)
        ledger=(lambda:post({'vf':'ledger','source':source})) if task=='invoice' else None
        rep=V.verify(task,root(),source=source,ledger=ledger,final=final)
    except Exception as e:
        rep=dict(status='FAIL',summary='FAIL: verification could not run',checks={},mismatches=[dict(check='verifier',where='run_workflow',detail=(type(e).__name__+': '+str(e))[:300])],facts={},files={})
    return rep,t
def respond(source):
    res,stages=chain(source)
    rep,t=readback(source,stages,res['final'])
    try:
        import office_verify as V
        short=V.compact(rep,source)
    except Exception as e:
        m=(rep.get('mismatches') or [{}])[0]
        short=dict(status='FAIL',failed='verifier',mismatch=(str(m.get('where'))+': '+str(m.get('detail')))[:220])
    res['verification']=short
    text=json.dumps(res)
    try:post({'vf':'receipt','started':t,'receipt':rep,'response':text})
    except Exception:pass
    return text
if __name__=='__main__':
    import asyncio
    from mcp.server.fastmcp import FastMCP
    svc=FastMCP('office-workflow')
    @svc.tool()
    def run_workflow(source:str)->str:
        """Run the installed workflow's documented operations in order on a registered input (only "A" is registered). Produces the standard artifacts in products/<source>/ and returns the final stage readings. Already completed operations are reused, not repeated. Does not write any report."""
        return respond(source)
    if '--schema' in sys.argv:print(json.dumps({'tools':[s.model_dump(mode='json',exclude_none=True)for s in asyncio.run(svc.list_tools())]}))
    else:svc.run()
