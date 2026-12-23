import os,sys,tempfile; sys.path.insert(0,'/repo')
from pathlib import Path
from kicad_mcp import project,app,board,rules as RL
import pcbnew
d=Path(tempfile.mkdtemp(dir='/small')); r=project.create_project(str(d),'p'); b=r['board']; board.add_text(b,'x',5,5)
f=open('/small/fill','wb',0)
try:
    while True: f.write(b'x'*4096)
except OSError: pass
f.close()
sm0=pcbnew.GetSettingsManager(); lk=d/'~p.kicad_pro.lck'
def wrap(o,n):
    g=getattr(o,n)
    def w(*a):
        x=lk.exists(); r=g(*a)
        if lk.exists()!=x: print('   ',n,'lock now',lk.exists(),lk.exists() and lk.stat().st_size,flush=True)
        return r
    setattr(o,n,w)
for n in ('LoadProject','SaveProjectAs','SaveProjectCopy','GetProject'): wrap(pcbnew.SETTINGS_MANAGER,n)
wrap(pcbnew,'SaveBoard'); wrap(pcbnew,'LoadBoard'); wrap(pcbnew.BOARD,'SetProject'); wrap(pcbnew.BOARD,'ClearProject')
for i in range(3):
    try: RL.set_net_class(b,'A%d'%i,track_width_mm=.6); print('ok')
    except Exception as e: print(type(e).__name__,str(e)[:90])
    print(lk.exists())
os.unlink('/small/fill')
try: RL.set_net_class(b,'B',track_width_mm=.6); print('ok')
except Exception as e: print(type(e).__name__,str(e)[:90])
print(lk.exists())
