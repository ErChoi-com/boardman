import sys,tempfile,shutil,os,hashlib,json; sys.path.insert(0,'/repo')
from pathlib import Path
from kicad_mcp import app,project
for q in sorted(Path('/usr/share/kicad/demos').rglob('*.kicad_pcb')):
    pro=q.with_suffix('.kicad_pro')
    if not pro.exists() or q.stat().st_size>25e6: continue
    d=Path('/tmp/w')/q.stem; d.mkdir(parents=True); shutil.copy(q,d); shutil.copy(pro,d); os.system(f'chmod -R u+rw {d}')
    b=app.load(str(d/q.name)); app.save(b,str(d/q.name)); print('H',q.name,hashlib.sha1((d/pro.name).read_bytes()).hexdigest()[:12],hashlib.sha1((d/q.name).read_bytes()).hexdigest()[:12])
d=Path('/tmp/w/m'); r=project.create_project(str(d),'t'); app.forget(); s=app.pcbnew.GetSettingsManager(); s.UnloadProject(s.GetProject(r['project']),False); Path(r['project']).write_text('{"meta":{"filename":"t.kicad_pro","version":1}}'); app.save(app.load(r['board']),r['board']); print('H minimal',hashlib.sha1(Path(r['project']).read_bytes()).hexdigest()[:12])
