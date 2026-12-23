import sys,tempfile,json,os,faulthandler,time,gc,weakref,shutil
faulthandler.enable()
sys.path.insert(0,'/repo')
from pathlib import Path
import kicad_mcp.app as app, pcbnew
from kicad_mcp import project,board,rules
sm=pcbnew.GetSettingsManager()
def new():
    d=Path(tempfile.mkdtemp()); r=project.create_project(str(d),'a'); return d,r['board'],Path(r['project'])
def copy(pro):
    x=Path(tempfile.mkdtemp()); t=time.time(); sm.SaveProjectCopy(str(x/pro.name),sm.GetProject(str(pro))); f=x/pro.name; return (f.read_bytes() if f.exists() else None), sorted(os.listdir(x)), round((time.time()-t)*1000,1)
d,bp,pro=new(); b=app.load(bp)
print('ptr eq', b.GetProject()==sm.GetProject(str(pro)), b.GetProject()!=sm.GetProject(str(pro)), type(b).__hash__)
prl=(d/'a.kicad_prl').read_bytes(); app.save(b,bp); c=copy(pro); print('copy==file',c[0]==pro.read_bytes(),c[1:], (d/'a.kicad_prl').read_bytes()==prl)
rules.set_net_class(bp,'P',track_width_mm=.5,nets=['A']); c=copy(pro); print('after class',c[0]==pro.read_bytes()); j=pro.read_bytes(); board.add_text(bp,'x',1,1); print('stable',j==pro.read_bytes(), copy(pro)[0]==j)
# demos: copy equality after one save, and no .kicad_pro
for demo in ('pic_programmer','video','complex_hierarchy','kit-dev-coldfire-xilinx_5213'):
    x=Path(tempfile.mkdtemp())/'p'; shutil.copytree('/usr/share/kicad/demos/'+demo,x); p=next(x.rglob('*.kicad_pcb')); os.system('chmod -R u+w '+str(x)); q=p.with_suffix('.kicad_pro')
    bb=pcbnew.LoadBoard(str(p)); t=time.time(); ok=pcbnew.SaveBoard(str(p),bb); t=time.time()-t; c=copy(q); print(demo,ok,round(t*1000),c[0]==q.read_bytes(),c[1:])
x=Path(tempfile.mkdtemp()); p=x/'n.kicad_pcb'; shutil.copy(bp,p); bb=pcbnew.LoadBoard(str(p)); print(pcbnew.SaveBoard(str(p),bb), sorted(os.listdir(x)), copy(x/'n.kicad_pro')[0]==(x/'n.kicad_pro').read_bytes())
# stale project after an outside edit (restore_checkpoint)
from kicad_mcp import checkpoints
d,bp,pro=new(); cp=checkpoints.checkpoint(str(d)); rules.set_net_class(bp,'GONE',track_width_mm=.5); checkpoints.restore_checkpoint(str(d),cp['id']); print('restored: GONE in pro','GONE' in pro.read_text()); board.add_text(bp,'x',1,1); print('after next save','GONE' in pro.read_text())
# unload stress with several live and dead boards
for i in range(15):
    d,bp,pro=new(); bs=[pcbnew.LoadBoard(bp) for _ in range(3)]; keep=bs[:2]; bs=None; gc.collect()
    for k in keep: k.ClearProject()
    sm.UnloadProject(sm.GetProject(str(pro)),False); sm.LoadProject(str(pro),False)
    for k in keep: k.SetProject(sm.GetProject(str(pro)))
    n=pcbnew.LoadBoard(bp); n.GetDesignSettings().m_TrackMinWidth=app.iu(.41); keep[0].SynchronizeNetsAndNetClasses(True); keep[0].BuildConnectivity(); keep=None; gc.collect()
    assert pcbnew.SaveBoard(bp,n); v=json.loads(pro.read_text())['board']['design_settings']['rules']['min_track_width']; assert v==.41,v
print('stress ok')
# read-only project file loaded as non-root
d,bp,pro=new(); os.chmod(d,0o777); [os.chmod(f,0o666) for f in d.iterdir()]; os.chmod(pro,0o444); app.forget(); sm.UnloadProject(sm.GetProject(str(pro)),False); os.setuid(1000)
b=pcbnew.LoadBoard(bp); b.GetDesignSettings().m_TrackMinWidth=app.iu(.41); print('ro', pcbnew.SaveBoard(bp,b), '0.41' in pro.read_text())
