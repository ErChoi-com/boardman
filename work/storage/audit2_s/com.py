import sys,os,json,tempfile,shutil,resource,signal,time,traceback
from pathlib import Path
sys.path.insert(0,'/repo')
import kicad_mcp.app as app
from kicad_mcp import project,batch,board,rules,schematic,hierarchy
from kicad_mcp import *
import pcbnew
try:
    from kicad_mcp import storage
except ImportError: storage=None
def new(n):
    d=Path(tempfile.mkdtemp())/n; d.mkdir(); project.create_project(str(d),n); return d
def snap(d): return {p.relative_to(d).as_posix():p.read_bytes() for p in d.rglob('*') if p.is_file()}
def diff(a,b): return {'added':sorted(set(b)-set(a)),'removed':sorted(set(a)-set(b)),'changed':sorted(k for k in a.keys()&b.keys() if a[k]!=b[k])}
def files(d): return next(d.rglob('*.kicad_sch')),next(d.rglob('*.kicad_pcb'))
def T(f):
    t=time.time()
    try: r=f()
    except BaseException as e: r='EXC '+type(e).__name__+' '+str(e)[:500]
    print('##',f.__name__,round(time.time()-t,1),'->',r,flush=True)
def lim(fn,n,sig=signal.SIG_IGN):
    sys.stdout.flush(); pid=os.fork()
    if pid==0:
        signal.signal(signal.SIGXFSZ,sig); resource.setrlimit(resource.RLIMIT_FSIZE,(n,n))
        try: r=fn(); msg='RETURNED OK '+str(r)[:150]
        except BaseException as e: msg='raised '+type(e).__name__+': '+str(e)[:250]
        os.write(1,('   child '+msg+'\n').encode()); os._exit(0)
    return os.waitpid(pid,0)[1]
def go(g):
    for n,f in list(g.items()):
        if n[0]=='t' and n[1:2].isdigit() and (len(sys.argv)<2 or n in sys.argv[1:]): T(f)
