import sys,tempfile,json; sys.path.insert(0,'/repo')
from kicad_mcp import project,rules,batch,board
from pathlib import Path
for ops in ([{"op":"rules","min_track_width_mm":0.55}],[{"op":"net_class","name":"Default","track_width_mm":0.61}],[{"op":"net_class","name":"L","patterns":["L*"]}]):
    r=project.create_project(tempfile.mkdtemp(),'a'); bp=r['board']; pro=Path(r['project']); board.add_text(bp,'x',1,1); a=pro.read_text()
    try: batch.pcb_apply(bp,ops+[{"op":"move","ref":"NOPE","x_mm":1,"y_mm":1}])
    except RuntimeError: pass
    for i in range(2): board.add_text(bp,'x',1,1); print(ops[0], 'save',i,'pro changed:',a!=pro.read_text())
