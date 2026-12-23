import sys; sys.path[:0]=['/repo','/repo/tests']
import kicad_mcp
from kicad_mcp import app
from quality import xref as X
r=X.Repo(__import__('pathlib').Path('/repo'))
a,b=r.families,app.FAMILIES
for f in set(a)|set(b):
    x,y=a.get(f,{}),b.get(f,{})
    if x!=y: print(f,{k:v for k,v in x.items() if y.get(k)!=v},{k:v for k,v in y.items() if x.get(k)!=v})
print(set(r.tools)^(set(app._ALL)-set(app.FAMILIES)))
