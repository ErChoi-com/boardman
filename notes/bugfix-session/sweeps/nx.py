import sys,json,shutil,csv; sys.path.insert(0,'/w'); from pathlib import Path
import time
from kicad_mcp import fab as F
for src,pcb in (('/w/examples/NodeX-F407/NodeX-F407','NodeX-F407.kicad_pcb'),('/w/examples/gamepad-two-stick/board','gamepad.kicad_pcb')):
    d=Path('/tmp/x')/Path(src).name; shutil.copytree(src,d); t=time.time()
    print('##',pcb,'zones',F._outdated_zones(str(d/pcb)),round(time.time()-t,1),'s')
    r=F.fab_package(str(d/pcb),out_dir='/tmp/o_'+Path(src).name)
    print('blocked',[(x['code'],x['why'][:200]) for x in r.get('blocked_by',[])])
    r=F.fab_package(str(d/pcb),waive=['all'],out_dir='/tmp/o_'+Path(src).name)
    print(open(Path(r['dir'])/F.PLACEMENT_NOTE).read()[:3800]); print(r['notes'])
