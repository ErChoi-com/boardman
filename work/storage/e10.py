import sys,tempfile,json,shutil,os; sys.path.insert(0,'/repo')
from pathlib import Path
from kicad_mcp import project,app
import pcbnew
sm=pcbnew.GetSettingsManager()
def paths(a,b,p=''):
    if isinstance(a,dict) and isinstance(b,dict):
        return [x for k in sorted(set(a)|set(b)) for x in (paths(a[k],b[k],p+'/'+k) if k in a and k in b else [p+'/'+k+(' only file' if k in a else ' only memory')])]
    return [] if a==b else [p]
def report(name,b,bp,pro,before):
    ok=pcbnew.SaveBoard(bp,b); f=pro.read_bytes(); x=Path(tempfile.mkdtemp())/pro.name; sm.SaveProjectCopy(str(x),sm.GetProject(str(pro))); cp=x.read_bytes()
    if f!=cp or name[0]=='*': print(name,'| untouched',f==before,'| bytes same',f==cp,'| values differ:',paths(json.loads(f),json.loads(cp))[:6])
n=0
for q in list(Path('/usr/share/kicad/demos').rglob('*.kicad_pcb'))+list(Path('/repo/examples').rglob('*.kicad_pcb')):
    pro=q.with_suffix('.kicad_pro')
    if not pro.exists() or q.stat().st_size>25e6: continue
    d=Path(tempfile.mkdtemp()); shutil.copy(q,d); shutil.copy(pro,d); os.system(f'chmod -R u+rw {d}'); p=d/pro.name; bf=p.read_bytes(); b=pcbnew.LoadBoard(str(d/q.name)); n+=1
    report(q.name,b,str(d/q.name),p,bf)
print('projects',n)
base=Path(tempfile.mkdtemp()); r=project.create_project(str(base),'t'); j0=json.loads(Path(r['project']).read_text())
def case(name,make,after=None):
    d=Path(tempfile.mkdtemp()); shutil.copy(r['board'],d); pro=d/'t.kicad_pro'; j=json.loads(json.dumps(j0)); j=make(j) or j; pro.write_text(json.dumps(j,indent=1)); b=pcbnew.LoadBoard(str(d/'t.kicad_pcb'))
    if after: j=json.loads(pro.read_text()); after(j); pro.write_text(json.dumps(j,indent=1))
    report('*'+name,b,str(d/'t.kicad_pcb'),pro,pro.read_bytes())
S=lambda *kv: (lambda j: j['net_settings'].__setitem__(*kv))
case('formatting only',lambda j:None); case('minimal',lambda j:{"meta":{"filename":"t.kicad_pro","version":1}}); case('empty',lambda j:{})
case('hex colour',S('net_colors',{'/A':'#FF0000'})); case('unknown keys',lambda j:j.__setitem__('zz',{'a':1}))
case('missing defaults',lambda j:j['board']['design_settings'].pop('rules') and None); case('odd number',lambda j:j['board']['design_settings']['rules'].__setitem__('min_track_width',0.1234567891))
case('outside edit, text var',lambda j:None,lambda j:j.__setitem__('text_variables',{'A':'1'})); case('outside edit, rule',lambda j:None,lambda j:j['board']['design_settings']['rules'].__setitem__('min_track_width',0.9))
