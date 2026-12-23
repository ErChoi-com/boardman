import sys,time; sys.path.insert(0,'/repo')
from pathlib import Path
from kicad_mcp.sch_labels import labels_sharing_a_point as L
r=[]
for d in ('/usr/share/kicad','/repo/examples'):
    for f in Path(d).rglob('*.kicad_sch'):
        t=f.read_text(encoding='utf-8'); a=time.time(); n=L(t); r.append((time.time()-a,len(t),f.name,len(n)))
r.sort(reverse=True); print(r[:6]); print('with pairs',[(x[2],x[3]) for x in r if x[3]], len(r))
