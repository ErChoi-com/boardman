import json
from kicad_mcp import calculators as C
out=[]
for h in (.1,.2,1.5):
  for woh in (.5,1,2):
    for soh in (.1,.3,1):
      for t in (.0175,.035):
        w=woh*h;s=max(soh*h,.05); out.append(["us",[w,s,h,4.5,t],C.differential("microstrip",w,h,s,4.5,t)["zdiff_ohm"]])
for a,b in ((.2,.2),(.1,.5),(.21,1.065)):
  for w in (.1,.2):
    for s in (.05,.1,.3):
      out.append(["sl",[w,s,a,b,4.2,.035],C.differential("stripline",w,a+b+.035,s,4.2,.035,to_plane_mm=a)["zdiff_ohm"]])
json.dump(out,open("/n/tab.json","w"))
