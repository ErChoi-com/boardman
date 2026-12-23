import sys,shutil,tempfile,json
from pathlib import Path
sys.path.insert(0,'/repo')
from kicad_mcp import fab,board
src=Path('/repo/examples/gamepad-two-stick/board')
def go(name,mut):
    d=Path(tempfile.mkdtemp())/'b'; shutil.copytree(src,d); b=next(d.glob('*.kicad_pcb')); mut(d,b)
    try:
        r=fab.fab_package(str(b),waive=['unsourced']); print('##',name,'ok=',r.get('ok'), json.dumps(r,default=str)[:700])
    except Exception as e: print('##',name,'EXC',type(e).__name__,str(e)[:300])
C={'del':lambda d,b:print(board.delete_footprint(str(b),'C11')),'nosch':lambda d,b:[x.unlink() for x in d.glob('*.kicad_sch')]}
import os
go(os.environ['CASE'],C[os.environ['CASE']])
