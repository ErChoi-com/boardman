# which held object is dangling?  args: what to hold, how to drop the project
import sys,tempfile,os,gc,faulthandler; faulthandler.enable(); sys.path.insert(0,'/repo')
from pathlib import Path
from kicad_mcp import project,app
import pcbnew
what,how=sys.argv[1:3]; sm=pcbnew.GetSettingsManager(); r=project.create_project(tempfile.mkdtemp(),'a'); bp,pro=r['board'],r['project']
b=app.load(bp)
def grab():
    ns=b.GetDesignSettings().m_NetSettings; d=ns.GetDefaultNetclass(); 
    if what in('new','newdflt','map','mapval'):
        nc=pcbnew.NETCLASS('L'); nc.SetTrackWidth(700000); ns.SetNetclass('L',nc)
    if what=='map': return ns.GetNetclasses()
    if what=='mapval': return list(dict(ns.GetNetclasses()).values())[0]
    return {'ns':ns,'dflt':d,'new':locals().get('nc'),'newdflt':d,'ds':b.GetDesignSettings()}[what]
h=grab(); gc.collect()
def use(o):
    if what in('ns','map'): return len(o.GetNetclasses() if what=='ns' else o)
    return o.m_TrackMinWidth if what=='ds' else o.GetTrackWidth()
u0=use(h)
p=sm.GetProject(pro)
if how=='unload': b.ClearProject(); sm.UnloadProject(p,False)
if how=='park': sm.SaveProjectAs(tempfile.mkdtemp()+'/x.kicad_pro',p); b.ClearProject()
if how!='none': sm.LoadProject(pro,False); b.SetProject(sm.GetProject(pro))
junk=[pcbnew.NETCLASS('j%d'%i) for i in range(200)]
u1=use(h); own=getattr(h,'thisown',None); del h; gc.collect(); print(what,how,'own',own,u0,u1,'ok'); sys.stdout.flush(); os._exit(0)
