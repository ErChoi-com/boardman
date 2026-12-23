import tempfile,sys; sys.path[:0]=['/repo']
import kicad_mcp
from kicad_mcp import board as B, pcb_extra as X
from kicad_mcp.project import create_project
b=create_project(tempfile.mkdtemp(),'t')['board']
for i,(x,y) in enumerate(((110,120),(113,130),(140,170))): B.place_footprint(b,'Resistor_SMD:R_0603_1608Metric',f'R{i+1}','1k',x,y)
pos=lambda r:[(f['ref'],f['x_mm'],f['y_mm']) for f in r]
for to in ('first','center','max'): print('align',to,pos(B.align_footprints(b,['R1','R1','R2'],'x',to)))
print('grid',pos(B.arrange_grid(b,['R1','R1','R2'],100,100,10,10,3)))
print(X.group_footprints(b,['R1','R1','R2'],'g')); t=open(b).read(); i=t.index('(group'); print(t[i:i+300])
