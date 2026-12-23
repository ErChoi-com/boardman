import sys,tempfile,os,gc,faulthandler; faulthandler.enable(); sys.path.insert(0,'/repo')
from kicad_mcp import project,app,rules
import pcbnew
r=project.create_project(tempfile.mkdtemp(),'a'); b=app.load(r['board'])
ns=b.GetDesignSettings().m_NetSettings; nc=pcbnew.NETCLASS('L'); nc.SetTrackWidth(700000); ns.SetNetclass('L',nc)
h=rules._classes(b); del ns,nc; gc.collect(); app.drop_boards([r['board']]); j=[pcbnew.NETCLASS('j%d'%i) for i in range(200)]
print({k:(v.this.own() if hasattr(v.this,'own') else '?',v.GetTrackWidth()) for k,v in h.items()}); del h; gc.collect(); print('ok',flush=True); os._exit(0)
