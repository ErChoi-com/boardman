import sys,tempfile,json,difflib; sys.path.insert(0,'/repo')
from pathlib import Path
from kicad_mcp import project,app,board
import pcbnew
sm=pcbnew.GetSettingsManager()
r=project.create_project(tempfile.mkdtemp(),'a'); bp=r['board']; pro=Path(r['project']); b=app.load(bp)
for key,val in (('net_colors',{'/A':'rgb(1, 2, 3)'}),):
    j=json.loads(pro.read_text()); j['net_settings'][key]=val; pro.write_text(json.dumps(j,indent=2)+"\n"); before=pro.read_text()
    print('SaveBoard',pcbnew.SaveBoard(bp,b)); now=pro.read_text(); print('file unchanged',now==before)
    c=Path(tempfile.mkdtemp())/pro.name; sm.SaveProjectCopy(str(c),sm.GetProject(str(pro))); cp=c.read_text()
    print('file->copy'); print(''.join(difflib.unified_diff(now.splitlines(1),cp.splitlines(1),n=1)))
    pcbnew.SaveBoard(bp,b); print('2nd save: file==copy',pro.read_text()==cp, 'colour kept','/A' in pro.read_text())
