import sys,os,json,shutil,re,traceback
from pathlib import Path
sys.path.insert(0,sys.argv[1]); sys.path.insert(0,'/o')
import kicad_mcp, pcbnew
from val import good_board
from kicad_mcp import fab as F, design_check as D, copper_check as C, calculators as CA, exports as X
from kicad_mcp.app import forget
from kicad_mcp.pcb_models_stackup import set_stackup
W=Path('/tmp/g'); shutil.rmtree(W,ignore_errors=True)
def dnp(sch,ref):
    p=Path(sch);t=p.read_text();at=t.index(f'"Reference" "{ref}"');h=t.rindex('(dnp no)',0,at);p.write_text(t[:h]+'(dnp yes)'+t[h+8:])
def show(n,f):
    try: r=f()
    except Exception as e: print('##',n,'EXC',type(e).__name__,str(e)[:300],flush=True); return
    print('##',n,json.dumps(r,default=str)[:1500],flush=True); return r
def cb(s,it):
    r=D.check_board(s,it); return {'status':r['status'],'fail':r['failures'][:6],'nc':r['not_checked'][:6],'copper':{k:v for k,v in r['sections']['copper'].items()}}
pcb=good_board(W/'p'); sch=str(pcb.with_suffix('.kicad_sch'))
it={'loads':{'+3V3':{'R1':0.05,'C1':0.0}},'copper':{'feeds':{'+3V3':'J1','GND':'J1'}}}
show('copper fitted',lambda:cb(sch,it))
open(pcb.parent/'fab-note','w')
r=show('fab',lambda:{k:v for k,v in F.fab_package(str(pcb)).items() if k in('ok','blocked_by','not_checked')})
if (pcb.parent/'fab/jlcpcb').exists():
    (pcb.parent/'fab/jlcpcb/.DS_Store').write_text('x')
    show('real order again with .DS_Store',lambda:F.fab_package(str(pcb)))
    show('cb',lambda:cb(sch,it))
s2=Path(sch); t=s2.read_text()
dnp(sch,'R1'); show('load part DNP',lambda:cb(sch,it)); s2.write_text(t)
dnp(sch,'J1'); show('feed part DNP',lambda:cb(sch,it)); show('feed DNP no loads',lambda:cb(sch,{'loads':{'+3V3':0.05}})); s2.write_text(t)
dnp(sch,'C2'); show('DNP other',lambda:cb(sch,it)); s2.write_text(t)
# stackup without copper thickness
set_stackup(str(pcb),copper_layers=2); p=Path(pcb); x=p.read_text()
x,n=re.subn(r'(\(layer "[FB]\.Cu"\s*\(type "copper"\))\s*\(thickness [\d.]+\)',r'\1',x); print('n',n); p.write_text(x); forget(str(pcb))
from kicad_mcp import pcb_models_stackup as PS
show('stack',lambda:[(l['name'],l.get('thickness_mm')) for l in PS.get_stackup_layers(str(pcb))['layers']])
show('cb no thickness',lambda:cb(sch,it))
show('geom',lambda:CA.layer_geometry(str(pcb),'F.Cu'))
from kicad_mcp import rules as RU
show('fab no thickness',lambda:{k:v for k,v in F.fab_package(str(pcb),out_dir=str(W/'o1')).items() if k in('ok','blocked_by','not_checked','notes')})
show('set_design_rules',lambda:RU.set_design_rules(str(pcb),preset='jlcpcb'))
# only one layer lacking
