import sys, json, shutil, re, time
from pathlib import Path
sys.path[:0]=['/repo','/w']
v=sys.argv[1]
from kicad_mcp import design_check as D, fab as F, cli_tools as C, pcb_models_stackup as ST, routing as RT, rules as RU
SRC='/usr/share/kicad/demos/ecc83'
def cp(n):
    d=Path('/tmp/p10')/n; shutil.rmtree(d,ignore_errors=True); shutil.copytree(SRC,d); return d
def run(t,f,show=lambda r:r):
    t0=time.time()
    try: r=show(f())
    except Exception as e: r='EXC '+type(e).__name__+': '+str(e)[:300]
    print(v,t,round(time.time()-t0),json.dumps(r,default=str)[:1300],flush=True)
fb=lambda r:{'ok':r['ok'],'b':[(b['code'],b['why'][:200]) for b in r.get('blocked_by',[])],'nc':r.get('not_checked'),'chk':r.get('board',{}).get('fab_limits'),'dir':r.get('dir')}
d=cp('a'); pcb=next(d.glob('*.kicad_pcb')); b=str(pcb); print([p.name for p in d.iterdir()])
run('plain',lambda:F.fab_package(b),fb)
run('fill',lambda:RT.fill_zones(b)); run('after fill',lambda:F.fab_package(b),fb)
run('stack2oz',lambda:ST.set_stackup(b,copper_thickness_mm=0.07),lambda r:r['copper_layers']); run('2oz',lambda:F.fab_package(b,waive=['parity','erc','silk_labels','silk_edge','drc','unsourced','zones','unrouted']),fb)
t=pcb.read_text(); i=t.index('(stackup'); t2=t[:i]+re.sub(r'\(thickness 0\.07\)','',t[i:]); pcb.write_text(t2)
run('no thickness',lambda:F.fab_package(b,waive=['all']),fb)
run('preset no thickness',lambda:RU.set_design_rules(b,preset='jlcpcb'))
# out_dir = a folder with other files
d=cp('o'); b=str(next(d.glob('*.kicad_pcb'))); o=Path('/tmp/p10/mydocs'); shutil.rmtree(o,ignore_errors=True); o.mkdir(); (o/'thesis.txt').write_text('x')
run('outdir',lambda:F.fab_package(b,waive=['all'],out_dir=str(o)),fb); print(v,'thesis there:',(o/'thesis.txt').exists())
