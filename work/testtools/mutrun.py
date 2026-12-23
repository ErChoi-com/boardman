"""mutation.py with kicad-cli's and the simulator's answers remembered by input (same input, same answer)."""
import sys, os, uuid, hashlib, json, re, subprocess, shutil
from pathlib import Path
sys.path[:0]=['/repo','/repo/tests']
CACHE=Path('/out/cache'); CACHE.mkdir(exist_ok=True)
import kicad_mcp
from kicad_mcp import app
import run_tests
real_cli=app.run_cli; real_run=subprocess.run; real_one=run_tests.run_one
def run_one(fn):
    n=[0]
    def u4():
        n[0]+=1; return uuid.UUID(int=(0xabc<<96)|(4<<76)|(8<<60)|n[0])
    uuid.uuid4=u4
    return real_one(fn)
run_tests.run_one=run_one
def key(*parts): return hashlib.sha1(json.dumps(parts,default=str).encode()).hexdigest()
def tmpless(s): return re.sub(r'/tmp/[\w./-]*?(?=/[^/]*$)','',s)
def run_cli(*args,timeout=300):
    a=[str(x) for x in args]
    if '-o' in a and a[:3]==['sch','export','netlist'] or a[:2]==['sch','erc']:
        o=a.index('-o'); out=Path(a[o+1]); src=Path(a[-1])
        files={p.name:p.read_bytes().decode('latin1') for p in sorted(src.parent.glob('*')) if p.suffix in('.kicad_sch','.kicad_pro','.kicad_sym') or 'lib-table' in p.name}
        d=CACHE/key(a[:o]+a[o+2:-1],src.name,files)
        if d.exists():
            shutil.copy(d,out); return subprocess.CompletedProcess(a,0,'','')
        r=real_cli(*args,timeout=timeout)
        if r.returncode==0 and out.exists():
            t=d.with_suffix(f'.{os.getpid()}'); shutil.copy(out,t); os.replace(t,d)
        return r
    return real_cli(*args,timeout=timeout)
app.run_cli=run_cli
from kicad_mcp import simulate as SIM
real_w=SIM._run_worker
def worker(netlist,cmd,work,timeout):
    d=CACHE/('w'+key(netlist,cmd))
    if d.exists(): return json.loads(d.read_text())
    r=real_w(netlist,cmd,work,timeout)
    t=d.with_suffix(f'.{os.getpid()}'); t.write_text(json.dumps(r)); os.replace(t,d)
    return r
for m in list(sys.modules.values()):
    if getattr(m,'_run_worker',None) is real_w: m._run_worker=worker
from quality import mutation
sys.exit(mutation.main(sys.argv[1:]))
