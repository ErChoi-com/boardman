import sys,glob;sys.path.insert(0,'/w')
import pcbnew,kicad_mcp,math
from pathlib import Path
from kicad_mcp import fab as F
from kicad_mcp.app import FOOTPRINT_DIR
o=[];n=0;L=[]
for f in [x for l in ("Package_TO_SOT_SMD","Connector_USB","Package_DFN_QFN","Diode_SMD","Package_LGA","Connector_JST","Button_Switch_SMD") for x in glob.glob(str(FOOTPRINT_DIR)+"/"+l+".pretty/*.kicad_mod")]:
    p=Path(f);fp=pcbnew.FootprintLoad(str(p.parent),p.stem)
    ps=[q for q in fp.Pads() if q.GetAttribute()!=pcbnew.PAD_ATTRIB_NPTH]
    if not ps: continue
    n+=1
    bb=None
    for q in ps:
        if not q.IsOnCopperLayer(): continue
        x=q.GetBoundingBox()
        if bb is None:bb=pcbnew.BOX2I(x.GetPosition(),x.GetSize())
        else: bb.Merge(x)
    if bb is None: continue
    c=bb.GetCenter();a=F._pads_center(fp)
    d=math.dist((c.x/1e6,c.y/1e6),a)
    k=[q.GetPosition() for q in ps if q.IsOnCopperLayer()]
    m=((min(v.x for v in k)+max(v.x for v in k))/2e6,(min(v.y for v in k)+max(v.y for v in k))/2e6)
    smd=fp.GetAttributes()&pcbnew.FP_SMD
    o.append((round(d,2),round(math.dist(a,m),2),bool(smd),p.parent.stem+':'+p.stem))
s=[x for x in o if x[2]]
print(n,'all; SMD',len(s),'anchor-mid vs copper extent >0.1mm',sum(x[0]>.1 for x in s),'>0.5',sum(x[0]>.5 for x in s))
print('paste-only pads move middle >0.05mm (SMD)',sum(x[1]>.05 for x in s))
for pre in('Package_TO_SOT_SMD','Package_DFN_QFN','Package_SO','Connector_USB','Diode_SMD','LED_SMD','Package_LGA','RF_Module'):
    print(pre,[x for x in sorted(s,reverse=True) if x[3].startswith(pre)][:5])
print(sorted([x for x in s if x[1]>.05],key=lambda x:-x[1])[:25])
