import faulthandler; faulthandler.enable()
from com import *
from kicad_mcp import rules as RL
v=sys.argv[1]; d=new('a'); s,b=files(d); b=str(b)
board.add_text(b,'x',5,5)
if v=='clear':
    real=storage._ON_ROLLBACK[0]
    def f(p):
        e=sys.exc_info()[1]
        while e: traceback.clear_frames(e.__traceback__); e=e.__cause__ or e.__context__
        real(p)
    storage._ON_ROLLBACK[0]=f
try:
    if v in('plain','clear'): batch.pcb_apply(b,[{"op":"net_class","name":"New","track_width_mm":0.7,"clearance_mm":1e9}])
    if v=='rules': batch.pcb_apply(b,[{"op":"rules","min_track_width_mm":0.7},{"op":"rules","min_clearance_mm":1e9}])
    if v=='savefail': 
        real=pcbnew.SaveBoard; pcbnew.SaveBoard=lambda *a:False
        RL.set_net_class(b,'New',track_width_mm=0.7)
except (RuntimeError,OSError) as e: msg=str(e)[-60:]
if v=='savefail': pcbnew.SaveBoard=real
print('refused:',msg,flush=True)
board.add_text(b,'y',5,5); print('END',flush=True); os._exit(0)
