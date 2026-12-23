import sys,tempfile,json,difflib,shutil; sys.path.insert(0,'/repo')
from pathlib import Path
from kicad_mcp import project,app,board, pcb_more as PM
import pcbnew
sm=pcbnew.GetSettingsManager()
d=Path(tempfile.mkdtemp()); r=project.create_project(str(d),'t'); b=app.load(r['board']); b.Add(pcbnew.NETINFO_ITEM(b,'/A')); app.save(b,r['board'])
def go(name,edit):
    c=Path(tempfile.mkdtemp())/'c'; shutil.copytree(d,c); bp=str(c/'t.kicad_pcb'); pro=c/'t.kicad_pro'
    edit(bp,pro); before=pro.read_text(); b=pcbnew.LoadBoard(bp)
    for i in range(3):
        ok=pcbnew.SaveBoard(bp,b); f=pro.read_text(); x=Path(tempfile.mkdtemp())/'t.kicad_pro'; sm.SaveProjectCopy(str(x),sm.GetProject(str(pro))); cp=x.read_text()
        print(name,'save',i,ok,'file untouched',f==before,'same',f==cp); 
        if f!=cp and i==0: print(''.join(difflib.unified_diff(f.splitlines(1),cp.splitlines(1),'file','copy',n=1)))
        if i==0: b.GetDesignSettings().m_TrackMinWidth=app.iu(.3)
def col(bp,pro): j=json.loads(pro.read_text()); j['net_settings']['net_colors']={'/A':'rgb(1, 2, 3)'}; pro.write_text(json.dumps(j,indent=2)+'\n')
go('colour',col)
def ext(bp,pro): j=json.loads(pro.read_text()); j['text_variables']={'B':'2','A':'1'}; j['zzz']=1; pro.write_text(json.dumps(j))
go('compact json',ext)
