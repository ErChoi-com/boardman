import sys,tempfile,json,os,faulthandler,resource,signal
faulthandler.enable()
sys.path.insert(0,'/repo')
from pathlib import Path
import kicad_mcp.app as app, pcbnew
from kicad_mcp import project
sm=pcbnew.GetSettingsManager()
def new():
    d=Path(tempfile.mkdtemp()); r=project.create_project(str(d),'a'); return d,r['board'],Path(r['project'])
def rule(p): return json.loads(p.read_text())['board']['design_settings']['rules']['min_track_width']
def child(fn):
    pid=os.fork()
    if pid==0:
        try: fn()
        except BaseException as e: print(repr(e))
        sys.stdout.flush(); os._exit(0)
    os.waitpid(pid,0)
for how in ('board','boardthenproject','project','unmodified','dirt'):
    d,bp,pro=new()
    def f():
        b=app.load(bp)
        if how!='unmodified': b.GetDesignSettings().m_TrackMinWidth=app.iu(0.44)
        signal.signal(signal.SIGXFSZ,signal.SIG_IGN); resource.setrlimit(resource.RLIMIT_FSIZE,(8000,-1))
        if how!='project': print(how,'SaveBoard',pcbnew.SaveBoard(bp,b), rule(pro))
        if how!='board': print(how,'SaveProject',sm.SaveProject(str(pro)), rule(pro)); print('2nd SaveProject',sm.SaveProject(str(pro)), rule(pro))
        resource.setrlimit(resource.RLIMIT_FSIZE,(-1,-1))
        print('limit off: SaveProject',sm.SaveProject(str(pro)), rule(pro))
        print('limit off: SaveBoard',pcbnew.SaveBoard(bp,b), rule(pro))
        print(sorted(os.listdir(d)))
    sys.stdout.flush(); child(f)
# is the file rewritten when nothing changed, and when the file was edited outside?
d,bp,pro=new(); b=app.load(bp); i=pro.stat().st_ino; print('unchanged rewrite', pcbnew.SaveBoard(bp,b), pro.stat().st_ino!=i)
j=json.loads(pro.read_text()); j['text_variables']={'EXT':'1'}; pro.write_text(json.dumps(j)); i=pro.stat().st_ino
pcbnew.SaveBoard(bp,b); print('after outside edit: rewritten',pro.stat().st_ino!=i,'EXT' in pro.read_text())
b.GetDesignSettings().m_TrackMinWidth=app.iu(0.44); pcbnew.SaveBoard(bp,b); print('after a setting: rewritten',pro.stat().st_ino!=i,'EXT' in pro.read_text())
# non root, read-only files
os.chmod(d,0o777)
for f in d.iterdir(): os.chmod(f,0o666)
def g():
    os.setuid(1000); os.chmod
    b.GetDesignSettings().m_TrackMinWidth=app.iu(0.55); print('uid1000 ro pro', pcbnew.SaveBoard(bp,b), rule(pro))
os.chmod(pro,0o444); sys.stdout.flush(); child(g)
os.chmod(pro,0o666); os.chmod(bp,0o444); child(g); print(oct(os.stat(bp).st_mode))
