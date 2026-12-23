from com import *
from kicad_mcp import rules as RL
v=sys.argv[1]
if v=='mk':
    d=Path('/tmp/pp'); d.mkdir(); project.create_project(str(d),'p'); board.add_text(str(d/'p.kicad_pcb'),'x',5,5); (d/'~p.kicad_pro.lck').write_text('')
else:
    b='/tmp/pp/p.kicad_pcb'
    try: print(str(RL.set_net_class(b,'B',track_width_mm=.6))[:60])
    except Exception as e: print('FRESH PROCESS ERR',e)
    print(os.listdir('/tmp/pp'))
