import sys,tempfile,os,gc,faulthandler; faulthandler.enable(); sys.path.insert(0,'/repo')
from kicad_mcp import project,app
import pcbnew
keepmap,drop=sys.argv[1:3]; r=project.create_project(tempfile.mkdtemp(),'a'); b=app.load(r['board'])
ns=b.GetDesignSettings().m_NetSettings; nc=pcbnew.NETCLASS('L'); nc.SetTrackWidth(700000); ns.SetNetclass('L',nc)
m=ns.GetNetclasses(); v=list(dict(m).values())[0]
if keepmap=='nomap': del m
del ns,nc; gc.collect()
if drop=='drop': app.drop_boards([r['board']])
if drop=='gone':   # no project drop at all: just take the class away and reuse memory
    n2=b.GetDesignSettings().m_NetSettings; n2.ClearNetclasses() if hasattr(n2,'ClearNetclasses') else n2.SetNetclasses(pcbnew.netclasses_map())
j=[pcbnew.NETCLASS('j%d'%i) for i in range(200)]
print(keepmap,drop,v.thisown,v.GetTrackWidth(),'ok',flush=True); os._exit(0)
