import sys; sys.path.insert(0,'/repo/tests/outside')
import check_package as cp
from pathlib import Path
r=cp.Reference(Path('/usr/share/kicad/demos/royalblue54L_feather/RoyalBlue54L-Feather.kicad_pcb'),'kicad-cli')
print([ (h.d,h.length,h.span,h.file,h.x,h.y) for h in r.holes if h.shape.buffer(.02).difference(h.shape).area<=1e-9][:5], len(r.holes), {h.span for h in r.holes})
import re
for f in (r.tmp/'drill').glob('*'): t=f.read_text(); print(f.name, len(t), re.findall(r'^T\d+C.*',t,re.M)[:9])
g=r.layer(('Cu',1)).shape; 
