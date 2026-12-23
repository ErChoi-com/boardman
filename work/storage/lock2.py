import os,sys,tempfile,json; sys.path.insert(0,'/repo')
from pathlib import Path
from kicad_mcp import project,app,board,rules
import pcbnew
sm=pcbnew.GetSettingsManager()
def ls(d): return {p.name:p.stat().st_size for p in sorted(d.iterdir())}
def new(root):
    d=Path(tempfile.mkdtemp(dir=root)); r=project.create_project(str(d),'p'); return d,r['board'],r['project']
def fill():
    with open('/small/fill','wb',0) as f:
        try:
            while True: f.write(b'x'*4096)
        except OSError: pass
for how in ('LoadBoard','LoadProject','SaveBoard'):
    d,b,pro=new('/small'); 
    if how=='SaveBoard': x=app.load(b)
    fill()
    if how=='LoadBoard': x=pcbnew.LoadBoard(b)
    if how=='LoadProject': sm.LoadProject(pro,False)
    if how=='SaveBoard': print(pcbnew.SaveBoard(b,x))
    print(how,ls(d)); os.unlink('/small/fill')
# rename aside to a place that cannot exist: under the project file itself
for label,mk in (('normal',lambda pro:None),('lock',lambda pro:Path(pro).with_name('~p.kicad_pro.lck').write_text('{"hostname":"o","username":"o"}'))):
    d,b,pro=new('/tmp'); board.add_text(b,'x',5,5); app.drop_boards([b]); mk(pro)
    x=app.load(b); ns=x.GetDesignSettings().m_NetSettings; nc=pcbnew.NETCLASS('L'); nc.SetTrackWidth(700000); ns.SetNetclass('L',nc)
    a={p.name:p.read_bytes() for p in d.iterdir()}
    for i in range(3):
        old=sm.GetProject(pro); to=pro+f'/dropped{i}.kicad_pro'; sm.SaveProjectAs(to,old)
        print(label,'gone' if sm.GetProject(pro) is None else 'STILL','aside',sm.GetProject(to) is not None,'files same',a=={p.name:p.read_bytes() for p in d.iterdir()})
        x.ClearProject(); sm.LoadProject(pro,False); x.SetProject(sm.GetProject(pro))
    print(sorted(map(str,x.GetDesignSettings().m_NetSettings.GetNetclasses().keys())),nc.GetTrackWidth(),len(ns.GetNetclasses()))
print('END')
