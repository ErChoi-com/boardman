import sys,tempfile,os,gc,faulthandler; faulthandler.enable(); sys.path.insert(0,'/repo')
from kicad_mcp import project,app
import pcbnew
stop,keep=int(sys.argv[1]),sys.argv[2]; sm=pcbnew.GetSettingsManager(); r=project.create_project(tempfile.mkdtemp(),'a'); bp,pro=r['board'],r['project']; b=app.load(bp)
def grab():
    ns=b.GetDesignSettings().m_NetSettings; nc=pcbnew.NETCLASS('L'); nc.SetTrackWidth(700000); ns.SetNetclass('L',nc)
    m=ns.GetNetclasses(); v=list(m.values())[0]; print('map own',m.thisown,'val',v.this,'nc',nc.this,flush=True); return v
h=grab(); gc.collect(); K=[]
if keep=='keep': n=b.GetDesignSettings().m_NetSettings; K+=[n,n.GetNetclasses(),n.GetDefaultNetclass()]
p=sm.GetProject(pro)
steps=[lambda: None, lambda: sm.SaveProjectAs(tempfile.mkdtemp()+'/x.kicad_pro',p), lambda: b.ClearProject(), lambda: sm.LoadProject(pro,False), lambda: b.SetProject(sm.GetProject(pro)), lambda: K.append([pcbnew.NETCLASS('j%d'%i) for i in range(200)])]
for i,s in enumerate(steps[:stop+1]): s()
print('stop',stop,keep,'->',h.GetTrackWidth(),flush=True); os._exit(0)
