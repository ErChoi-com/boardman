import sys,tempfile,json,os,shutil
os.environ['HOME']=tempfile.mkdtemp(); os.setuid(1000) if False else None
sys.path.insert(0,'/repo')
from pathlib import Path
def rule(p): return json.loads(p.read_text())['board']['design_settings']['rules']['min_track_width']
case=sys.argv[1]
os.chmod(os.environ['HOME'],0o777); os.setuid(1000)
from kicad_mcp import project,rules,batch,board,app
d=Path(tempfile.mkdtemp())
if 'old' in case:
    shutil.copytree('/usr/share/kicad/demos/pic_programmer',d/'p'); os.system(f'chmod -R a+rwX {d}'); bp=str(next((d/'p').glob('*.kicad_pcb'))); pro=Path(bp).with_suffix('.kicad_pro')
else:
    r=project.create_project(str(d),'a'); bp=r['board']; pro=Path(r['project']); app.pcbnew.GetSettingsManager().UnloadProject(app.pcbnew.GetSettingsManager().GetProject(str(pro)),False); app.forget()
if 'lock' in case: (pro.parent/f'~{pro.name}.lck').write_text('{"hostname":"other","username":"other"}')
else: os.chmod(pro,0o444)
for n,f in (('add_text',lambda: board.add_text(bp,'x',1,1)),('rules',lambda: rules.set_design_rules(bp,min_track_width_mm=.41))):
    a=pro.read_bytes()
    try: f(); r='ok'
    except Exception as e: r=repr(e)[:110]
    print(case,'|',n,'|',r,'| pro changed',a!=pro.read_bytes(),rule(pro),flush=True)
