mkdir -p /tmp/h/.config/kicad/10.0; cp /usr/share/kicad/template/*-lib-table /tmp/h/.config/kicad/10.0/
P=$(python3 -c 'import sysconfig;print(sysconfig.get_path("platlib"))'); mkdir -p $P; echo /py > $P/py.pth; echo /tmp/r >> $P/py.pth
cp -r /repo /tmp/r; cd /tmp/r; python3 - <<'P'
import json,inspect
from kicad_mcp import design_check as M
f=M.check_board if hasattr(M,'check_board') else M
print(inspect.signature(f))
d='/tmp/r/examples/NodeX-F407/NodeX-F407/'
r=f(d+'NodeX-F407.kicad_sch')
json.dump(r,open('/o/cb.json','w'),indent=1,default=str)
print(r.get('passed'),r.get('status'),list(r)[:20])
P
