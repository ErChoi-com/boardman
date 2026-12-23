import sys,tempfile
sys.path.insert(0,'/repo')
import kicad_mcp.app as app, pcbnew
print(pcbnew.Version(), pcbnew.GetBuildVersion())
print([n for n in dir(pcbnew) if 'ettings' in n or 'roject' in n or 'ROJECT' in n])
sm=pcbnew.GetSettingsManager(); print(type(sm)); print([a for a in dir(sm) if a[0]!='_'])
from kicad_mcp import project
d=tempfile.mkdtemp(); r=project.create_project(d,'a'); b=app.load(r['board'])
print([a for a in dir(b) if 'roject' in a or 'etting' in a])
p=b.GetProject(); print(type(p), [a for a in dir(p) if a[0]!='_'])
import inspect
print(inspect.getsource(pcbnew.LoadBoard)); print(inspect.getsource(pcbnew.SaveBoard)); 
for n in('NewBoard','CreateEmptyBoard'): print(inspect.getsource(getattr(pcbnew,n)))
