import sys; sys.path.insert(0,'/repo/tests/outside')
import check_package as cp
from pathlib import Path
r=cp.Reference(Path('/usr/share/kicad/demos/complex_hierarchy'),'kicad-cli')
pts=r.points
bp={(p.ref,p.pin):p for p in r.board.pads}
sh={(a,b):(n,x,y) for s in 'FB' for a,b,n,x,y,_ in r.pad_shapes(s)}
for q in pts:
    if q.ref in('Q201','D202','Q202'): print(q.net,q.name,q.kind,q.access,q.x,q.y,'| gerber',sh.get((q.ref,q.pin)),'| board',(lambda b:(b.x,b.y) if b else None)(bp.get((q.ref,q.pin))))
print([p for p in r.schematic[0].values()][:1])
import re
t=(r.tmp/'net.xml').read_text(); print(set(re.findall(r'<property name="([^"]+)"',t)))
