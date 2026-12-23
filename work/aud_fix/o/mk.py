# mk.py tree tag : make real packages with that tree for several boards
import sys,shutil,json
from pathlib import Path
sys.path.insert(0,sys.argv[1]); sys.path.insert(0,'/o')
import kicad_mcp,pcbnew
from kicad_mcp import fab as F
O=Path('/tmp/pk')/sys.argv[2]
for b in sorted(Path('/tmp/boards').glob('*/*.kicad_pcb')):
    for asm in (True,False):
        try: r=F.fab_package(str(b),out_dir=str(O/b.parent.name/str(asm)),assembly=asm,waive=['all'])
        except Exception as e: print('MK FAIL',sys.argv[2],b.name,type(e).__name__,str(e)[:200])
print('made',sys.argv[2],len(list(O.glob('*/*'))))
