import sys, json, shutil, re, time
from pathlib import Path
sys.path[:0]=['/repo','/w']
v=sys.argv[1]
from kicad_mcp import design_check as D, fab as F, cli_tools as C, hierarchy as H
G='/repo/examples/gamepad-two-stick/board'
def cp(n,src=G):
    d=Path('/tmp/p2')/n; shutil.rmtree(d,ignore_errors=True); shutil.copytree(src,d); return d
def run(t,f,show=lambda r:r):
    t0=time.time()
    try: r=show(f())
    except Exception as e: r='EXC '+type(e).__name__+': '+str(e)[:300]
    print(v,t,round(time.time()-t0),json.dumps(r,default=str)[:1500],flush=True)
drc=lambda r:{k:(x if not isinstance(x,list) else len(x)) for k,x in r.items()}
cb=lambda r:{'p':r['passed'],'s':r.get('status'),'pcb':{k:r['sections']['pcb'].get(k) for k in('status','passed','why','failures')},'erc':{k:r['sections']['erc'].get(k) for k in('status','passed','why','failures')}}
fb=lambda r:{'ok':r['ok'],'b':[(b['code'],b['why'][:220]) for b in r.get('blocked_by',[])],'nc':r.get('not_checked')}
Q=['voltages','design','worst_case','stress','signals','analog','drawing','copper']
# corrupt schematic
d=cp('corrupt'); s=d/'gamepad.kicad_sch'; b=str(d/'gamepad.kicad_pcb'); t=s.read_text()
s.write_text(t[:len(t)//2])
run('corrupt drc',lambda:C.run_drc(b),drc); run('corrupt fab',lambda:F.fab_package(b,waive=['unsourced']),fb); run('corrupt cb',lambda:D.check_board(str(d),skip=Q),cb)
s.write_text('garbage 5'); run('garbage drc',lambda:C.run_drc(b),drc)
# a schematic from the future
s.write_text(re.sub(r'\(version \d+\)','(version 20990101)',t)); run('future drc',lambda:C.run_drc(b),drc); run('future fab',lambda:F.fab_package(b,waive=['unsourced']),fb)
# board only
d=cp('nosch'); (d/'gamepad.kicad_sch').unlink(); b=str(d/'gamepad.kicad_pcb')
run('nosch fab',lambda:F.fab_package(b,waive=['unsourced']),fb); run('nosch cb',lambda:D.check_board(str(d),skip=Q),cb)
# missing subsheet
d=cp('miss','/usr/share/kicad/demos/complex_hierarchy'); print([p.name for p in d.iterdir()])
sub=[p for p in d.glob('*.kicad_sch') if p.stem!='complex_hierarchy'][0]; b=str(d/'complex_hierarchy.kicad_pcb')
t=sub.read_text(); sub.write_text(t[:len(t)//2]); run('halfsub drc',lambda:C.run_drc(b),drc); run('halfsub cb',lambda:D.check_board(str(d),skip=Q),cb); run('halfsub fab',lambda:F.fab_package(b,waive=['unsourced']),fb)
sub.unlink(); run('missub drc',lambda:C.run_drc(b),drc); run('missub cb',lambda:D.check_board(str(d),skip=Q),cb); run('missub fab',lambda:F.fab_package(b,waive=['unsourced']),fb)
