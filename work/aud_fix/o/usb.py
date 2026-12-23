import sys,time,collections,subprocess
sys.path.insert(0,sys.argv[1])
import kicad_mcp
from kicad_mcp import sch_project_more as M, schematic as SC, sexpr as S, hierarchy as H
from pathlib import Path
D='/usr/share/kicad/demos/'
f=D+'jetson-agx-thor-baseboard/usb.kicad_sch'
sch=M._sch(f); refs=M._kicad_refs(sch) if hasattr(M,'_kicad_refs') else None
print('refs',len(refs or {}), list((refs or {}).items())[:5], H.instance_paths(sch.path)[1])
c=M._Conn(sch,by_name=True,**({'refs':refs} if refs is not None else {}))
for p,nd,pw in c.pins:
    if p['pin'] in('C85.1','C93.1','C77.1'):
        r=c.find(nd); print(p['pin'],[ (x['pin'],w) for x,n,w in c.pins if c.find(n)==r][:12],{t for _,t,_,n in c.labels if c.find(n)==r}); print('  at',p, M.schematic_connections_at(f,p['x_mm'],p['y_mm']))
for f in ('vme-wren/vme_p1_p2.kicad_sch','tiny_tapeout/tinytapeout-demo.kicad_sch'):
  for n in ('at','un'):
    t=time.time(); sch=M._sch(D+f); t1=time.time()
    if hasattr(M,'_kicad_refs'): r=M._kicad_refs(sch); t2=time.time(); M._Conn(sch,refs=r)
    else: t2=time.time(); M._Conn(sch)
    print(f,'read',round(t1-t,2),'refs',round(t2-t1,2),'conn',round(time.time()-t2,2))
