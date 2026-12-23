# parked project: what does SaveProjectAs(elsewhere, project) do to the manager, the files and held objects
import sys,tempfile,os,json,gc,faulthandler; faulthandler.enable(); sys.path.insert(0,'/repo')
from pathlib import Path
from kicad_mcp import project,app,rules,board
import pcbnew
sm=pcbnew.GetSettingsManager(); d=Path(tempfile.mkdtemp()); r=project.create_project(str(d),'a'); bp=r['board']; pro=r['project']
if len(sys.argv)>1: app.drop_boards([bp]); (d/'~a.kicad_pro.lck').write_text('{"hostname":"o","username":"o"}')
b=app.load(bp); ns=b.GetDesignSettings().m_NetSettings; nc=pcbnew.NETCLASS('L'); nc.SetTrackWidth(700000); ns.SetNetclass('L',nc); dflt=ns.GetDefaultNetclass(); ds=b.GetDesignSettings(); all_=dict(ns.GetNetclasses())
before={p.name:p.read_bytes() for p in d.iterdir()}
old=sm.GetProject(pro); park=Path(tempfile.mkdtemp())/'parked.kicad_pro'; envb=os.popen('echo $KIPRJMOD').read()
print('SaveProjectAs',sm.SaveProjectAs(str(park),old)); print('old path',sm.GetProject(pro),'parked is same object',sm.GetProject(str(park))==old, 'files',sorted(os.listdir(park.parent)))
print('project files same',before=={p.name:p.read_bytes() for p in d.iterdir()}, 'env',envb.strip()==os.popen('echo $KIPRJMOD').read().strip())
for f in park.parent.iterdir(): f.unlink()
b.ClearProject(); sm.LoadProject(pro,False); b.SetProject(sm.GetProject(pro)); print('held board now',sorted(map(str,b.GetDesignSettings().m_NetSettings.GetNetclasses().keys())))
print('held objects',nc.GetTrackWidth(),dflt.GetTrackWidth(),sorted(map(str,ns.GetNetclasses().keys())),[x.GetTrackWidth() for x in all_.values()],ds.m_TrackMinWidth)
b2=pcbnew.LoadBoard(bp); print('fresh',sorted(map(str,b2.GetDesignSettings().m_NetSettings.GetNetclasses().keys())))
print('save held',pcbnew.SaveBoard(bp,b),'L' in json.dumps(json.loads(Path(pro).read_text())['net_settings']['classes'] ),sorted(os.listdir(park.parent)))
print('END')
