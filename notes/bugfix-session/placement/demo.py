import sys,shutil,subprocess,glob,time;sys.path[:0]=['/w']
import pcbnew,kicad_mcp;from pathlib import Path
from kicad_mcp import fab as F
from kicad_mcp.app import load,forget,KICAD_CLI
fp_=getattr(F.fab_package,'fn',F.fab_package)
def chk(tag,p):
    t=time.time()
    try:
        r=F._outdated_zones(p);print('  ',tag,len(r),r[:4],f'{time.time()-t:.1f}s',flush=True)
    except Exception as e: print('  ',tag,'CRASH',type(e).__name__,str(e)[:120],f'{time.time()-t:.1f}s',flush=True)
td=None
for i,p in enumerate(sorted(glob.glob('/usr/share/kicad/demos/**/*.kicad_pcb',recursive=True),key=lambda p:Path(p).stat().st_size)):
    if Path(p).stat().st_size>1.5e6: print('skip big',p);continue
    d=Path('/tmp/d')/str(i);shutil.copytree(Path(p).parent,d);q=str(d/Path(p).name)
    b=load(q);z=list(b.Zones());t=sum(x.IsTeardropArea() for x in z)
    fz=[y for f in b.GetFootprints() for y in f.Zones() if not y.GetIsRuleArea()]
    nc=[x for x in z if not x.GetIsRuleArea() and not list(x.GetLayerSet().CuStack())]
    print(Path(p).name,'zones',len(z),'teardrops',t,'footprint copper zones',len(fz),'non-copper',len(nc))
    if not z: continue
    chk('as shipped',q)
    r=subprocess.run([str(KICAD_CLI),'pcb','drc','--refill-zones','--save-board','-o','/tmp/x.rpt',q],capture_output=True,text=True)
    forget(q);chk(f'kicad-cli refilled ({r.returncode})',q)
    if t and not td: td=q
if td:
    try: r=fp_(td,waive=['all']);print('fab_package waive all',r['ok'])
    except Exception as e: print('fab_package waive=all on',td,'->',type(e).__name__,e)
