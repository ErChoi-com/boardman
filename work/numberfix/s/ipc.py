import math
from kicad_mcp import line_field as F, calculators as C
for kind in ("microstrip","stripline"):
  for soh in (.05,.1,.2,.3,.5,1,2,3):
    worst=[]
    for woh in (.1,.3,1,2):
      for er in (2.5,4.5,10):
        for t in (.0175,.035,.07):
          h=.3 if kind=="microstrip" else .6
          if t>h/3: continue
          a=(woh*h,h,er,t,None) if kind=="microstrip" else (woh*h,(h-t)/2,er,t,(h-t)/2)
          z=2*F.impedance(*a,soh*h)
          for meth in ("wadell","ipc2141"):
            try: r=C.differential(kind,woh*h,h,soh*h,er,t,meth)["zdiff_ohm"]/z-1
            except ValueError: continue
            worst.append((meth,round(r*100,1)))
    print(kind,soh,{m:(min(x for k,x in worst if k==m),max(x for k,x in worst if k==m)) for m in ("wadell","ipc2141") if any(k==m for k,_ in worst)},flush=True)
