# who makes the lock, when; what it holds; how KiCad treats an empty one; does the lock go away
import os,sys,tempfile,json; sys.path.insert(0,'/repo')
from pathlib import Path
from kicad_mcp import project,app,board,rules
import pcbnew
sm=pcbnew.GetSettingsManager()
def ls(d): return {p.name:p.stat().st_size for p in sorted(d.iterdir())}
def new(root='/tmp'):
    d=Path(tempfile.mkdtemp(dir=root)); r=project.create_project(str(d),'p'); return d,r['board'],r['project']
d,b,pro=new(); board.add_text(b,'x',5,5); print('after add_text',ls(d))
sm.LoadProject(pro,False); print('LoadProject on loaded',ls(d))
sm.SaveProjectAs('/tmp/zz.kicad_pro',sm.GetProject(pro)); print('renamed away',ls(d), sorted(p for p in os.listdir('/tmp') if 'zz' in p))
sm.LoadProject(pro,False); print('LoadProject fresh',ls(d)); l=[p for p in d.iterdir() if p.name.startswith('~')]
if l: print(l[0].read_text())
sm.SaveProjectAs('/tmp/zy.kicad_pro',sm.GetProject(pro)); print('renamed away again',ls(d))
x=pcbnew.LoadBoard(b); print('LoadBoard',ls(d))
for body in ('','{"hostname":"other","username":"u"}'):
    d,b,pro=new(); board.add_text(b,'x',5,5); app.drop_boards([b]); (d/'~p.kicad_pro.lck').write_text(body)
    for how in ('LoadBoard',):
        x=app.load(b); print(repr(body),'readonly',sm.GetProject(pro).IsReadOnly() if hasattr(sm.GetProject(pro),'IsReadOnly') else '?')
        try: print(rules.set_net_class(b,'N',track_width_mm=.5) and 'saved')
        except Exception as e: print(str(e)[:250])
        print(ls(d),(d/'~p.kicad_pro.lck').read_text()[:100] if (d/'~p.kicad_pro.lck').exists() else 'gone')
