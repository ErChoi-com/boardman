import sys,tempfile,json,os,gc,faulthandler,resource,signal,stat
faulthandler.enable()
sys.path.insert(0,'/repo')
from pathlib import Path
import kicad_mcp.app as app, pcbnew
from kicad_mcp import project, rules, batch, board
sm=pcbnew.GetSettingsManager()
def new():
    d=Path(tempfile.mkdtemp()); r=project.create_project(str(d),'a'); return d,r['board'],Path(r['project'])
def ino(d): return {p.name:(p.lstat().st_ino,oct(p.lstat().st_mode),p.lstat().st_size,p.is_symlink()) for p in sorted(d.iterdir())}
# design rule leak
d,bp,pro=new()
try: batch.pcb_apply(bp,[{"op":"rules","min_track_width_mm":0.55},{"op":"move","ref":"NOPE","x_mm":1,"y_mm":1}])
except RuntimeError: pass
print('mem rule after fail', rules.get_design_rules(bp)['min_track_width_mm'])
board.add_text(bp,"hi",5,5); print('pro rule', json.loads(pro.read_text())['board']['design_settings']['rules']['min_track_width'])
# inodes / symlink / mode
d,bp,pro=new(); os.chmod(bp,0o640); os.chmod(pro,0o640); print(ino(d)); rules.set_design_rules(bp,min_track_width_mm=0.33); print(ino(d))
d,bp,pro=new(); r=d/'real'; r.mkdir()
for f in (Path(bp),pro): os.rename(f,r/f.name); f.symlink_to(r/f.name)
app.forget(); rules.set_design_rules(bp,min_track_width_mm=0.33); print('symlinks',ino(d),ino(r))
# failures
for lim in (4000,8000,1000):
    d,bp,pro=new(); ptxt=pro.read_bytes(); btxt=Path(bp).read_bytes(); print('sizes',len(btxt),len(ptxt))
    pid=os.fork()
    if pid==0:
        b=app.load(bp); b.GetDesignSettings().m_TrackMinWidth=app.iu(0.44)
        signal.signal(signal.SIGXFSZ,signal.SIG_IGN); resource.setrlimit(resource.RLIMIT_FSIZE,(lim,lim))
        try: r=pcbnew.SaveBoard(bp,b)
        except BaseException as e: r=repr(e)
        os.write(1,f'lim {lim} SaveBoard {r}\n'.encode()); os._exit(0)
    os.waitpid(pid,0); print(ino(d), 'pro same',pro.read_bytes()==ptxt,'pcb same',Path(bp).read_bytes()==btxt)
# partial functions
d,bp,pro=new(); b=app.load(bp); b.GetDesignSettings().m_TrackMinWidth=app.iu(0.44)
t=d/'tmp.kicad_pcb'; s=pro.read_text(); print('skip',pcbnew.SaveBoard(str(t),b,True), pro.read_text()==s, b.GetFileName(), sorted(os.listdir(d)))
print('SaveProject',sm.SaveProject(str(pro)), pro.read_text()==s, '0.44' in pro.read_text())
x=d/'x'; x.mkdir(); print('copy',sm.SaveProjectCopy(str(x/'a.kicad_pro')), os.listdir(x)); 
try: print('copy2',sm.SaveProjectCopy(str(x/'a.kicad_pro'),sm.GetProject(str(pro))), os.listdir(x), (x/'a.kicad_pro').read_bytes()==pro.read_bytes() if (x/'a.kicad_pro').exists() else None, sm.GetProject(str(pro)), sm.GetProject(str(x/'a.kicad_pro')))
except Exception as e: print(repr(e))
# save elsewhere steals project?
y=d/'y'; y.mkdir(); print('saveas',pcbnew.SaveBoard(str(y/'q.kicad_pcb'),b), os.listdir(y), sm.GetProject(str(pro)), sm.GetProject(str(y/'q.kicad_pro')))
