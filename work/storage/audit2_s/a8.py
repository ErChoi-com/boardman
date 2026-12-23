import faulthandler; faulthandler.enable()
from com import *
from kicad_mcp import rules as RL
v=sys.argv[1]; d=new('a'); s,b=files(d); b=str(b)
if v in 'AC': RL.set_net_class(b,'P',track_width_mm=0.3)
board.add_text(b,'x',5,5)
name='P' if v=='C' else 'Default' if v in 'AB' else 'New'
try: batch.pcb_apply(b,[{"op":"net_class","name":name,"track_width_mm":0.7,"clearance_mm":1e9}])
except RuntimeError as e: msg=str(e)[-60:]
print('refused:',msg,flush=True)
board.add_text(b,'y',5,5); print('END',flush=True); sys.stdout.flush(); os._exit(0)
