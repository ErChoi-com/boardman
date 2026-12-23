import sys; sys.path[:0]=['/w','/w/tests']
import test_fab_limits as T, pcbnew, re
from pathlib import Path
from kicad_mcp import fab as F
from kicad_mcp.app import iu,forget
w=Path('/tmp/e'); w.mkdir(); pcb,b=T._bare(w)
for i,(ring,h) in enumerate([(.17,1.0),(.17999,.8),(.18,.65),(.1801,1.0),(.2,1.0),(.254,1.0)]):
    T._pads(b,f'J{i}',15+5*i,20,[(0,h+2*ring,h,0,'N')])
T._pads(b,'K',50,20,[(0,(1.36,2.36),(1.0,2.0),0,'N')]); T._pads(b,'L',55,20,[(0,(1.36,2.36),1.0,0,'N')])
b.Save(pcb); forget(pcb)

print(re.findall(r'\(size[^)]*\) \(drill[^)]*\)',Path(pcb).read_text())[:3])
for d in F.below_fab_limits(pcb,'jlcpcb'): print(d['type'],d['description'],d['items'])
