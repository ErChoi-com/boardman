import sys,tempfile,json,os,gc,weakref,faulthandler
faulthandler.enable()
sys.path.insert(0,'/repo')
from pathlib import Path
import kicad_mcp.app as app, pcbnew
from kicad_mcp import project, rules
sm=pcbnew.GetSettingsManager()
d=tempfile.mkdtemp(); r=project.create_project(d,'a'); bp=r['board']; pro=r['project']
print(sorted(os.listdir(d)))
b=app.load(bp); print('thisown',b.thisown, 'cached new board?')
app.forget(); b=app.load(bp); print('LoadBoard thisown',b.thisown); weakref.ref(b)
base=Path(pro).read_text()
ds=b.GetDesignSettings()
def st(b):
    ds=b.GetDesignSettings(); return sorted(map(str,ds.m_NetSettings.GetNetclasses().keys())), app.mm(ds.m_TrackMinWidth), app.mm(ds.m_NetSettings.GetDefaultNetclass().GetTrackWidth())
def mut(b,n,w):
    ns=b.GetDesignSettings().m_NetSettings
    ns.SetNetclass(n,pcbnew.NETCLASS(n)); ns.GetDefaultNetclass().SetTrackWidth(app.iu(w)); b.GetDesignSettings().m_TrackMinWidth=app.iu(w)
    b.GetDesignSettings().m_NetSettings.SetNetclassPatternAssignment('x',n)
print('0',st(b))
mut(b,'LEAK',0.7); print('mutated',st(b))
app.forget(); b2=app.load(bp); print('forget+load:',st(b2))
print('LoadProject again ->', sm.LoadProject(pro,False)); app.forget(); b3=app.load(bp); print('after LoadProject:',st(b3))
p=sm.GetProject(pro); print('p',p, sm.IsProjectOpen())
for x in (b3,b2,b): x.ClearProject()
print('KIPRJMOD', os.popen('echo [$KIPRJMOD]').read().strip())
print('Unload', sm.UnloadProject(sm.GetProject(pro),False)); print('getproject', sm.GetProject(pro))
print('KIPRJMOD', os.popen('echo [$KIPRJMOD]').read().strip(), sorted(os.listdir(d)), Path(pro).read_text()==base)
b4=app.load(bp) if not app.forget() else 0; print('after unload:',st(b4))
# reattach
print('Load', sm.LoadProject(pro,False)); 
b.SetProject(sm.GetProject(pro)); print('reattached',st(b))
b.SynchronizeNetsAndNetClasses(True)
del b,b2,b3; gc.collect(); print(st(b4))
print(pcbnew.SaveBoard(bp,b4), sorted(os.listdir(d)), 'LEAK' in Path(pro).read_text())
