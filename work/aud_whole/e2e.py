import sys, json, shutil, time, traceback
from pathlib import Path
sys.path.insert(0,'/repo')
name, src, v = sys.argv[1:4]
d=Path('/tmp/p')/name
shutil.rmtree(d,ignore_errors=True); shutil.copytree(src,d)
from kicad_mcp import design_check as D, fab as F
def show(t,f):
    t0=time.time()
    try: r=f()
    except Exception as e: r={'EXC':f'{type(e).__name__}: {e}','tb':traceback.format_exc()[-600:]}
    Path(f'/w/out/{v}_{name}_{t}.json').write_text(json.dumps(r,indent=1,default=str)); print(t,round(time.time()-t0),flush=True); return r
Path('/w/out').mkdir(exist_ok=True)
pros=[p for p in d.glob('*.kicad_pro')]
b=str(pros[0].with_suffix('.kicad_pcb'))
show('cb',lambda:D.check_board(str(pros[0])))
show('fab',lambda:F.fab_package(b))
show('fabw',lambda:F.fab_package(b,waive=['all']))
show('cb2',lambda:D.check_board(str(pros[0])))
