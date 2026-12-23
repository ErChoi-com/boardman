import sys,tempfile,time; sys.path.insert(0,'/repo')
from kicad_mcp import project,app,board,schematic as SC
r=project.create_project(tempfile.mkdtemp(),'t'); b=r['board']; board.add_text(b,'x',5,5); x=app.load(b)
def t(f,n=60):
    a=[]
    for _ in range(n): s=time.perf_counter(); f(); a.append(time.perf_counter()-s)
    return round(sorted(a)[n//2]*1000,1)
print('board save ms',t(lambda: app.save(x,b)),'schematic save ms',t(lambda: SC.Sch(r['schematic']).save()))
