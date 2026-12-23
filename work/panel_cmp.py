import sys,shutil
from pathlib import Path
import kicad_mcp
from kicad_mcp import fab as F
from kicad_mcp.panelize import panelize
d=Path('/tmp/pc'); shutil.rmtree(d,ignore_errors=True)
shutil.copytree('/tmp/r/examples/gamepad-two-stick',d/'g')
src=next((d/'g').rglob('*.kicad_pcb'))
panelize(str(src),str(d/'p/panel.kicad_pcb'),rows=1,cols=2)
r=F.fab_package(str(d/'p/panel.kicad_pcb'))
print('PANEL ok=',r['ok'],[(x['code'],x['why'][:300]) for x in r.get('blocked_by',[])],r.get('not_checked'),r.get('bom_lines'),r.get('placed_parts'))
