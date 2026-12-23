import sys,re,time,shutil,subprocess,zipfile,os,glob,tempfile;sys.path[:0]=['/w','/w/tests']
from pathlib import Path
import pcbnew,test_exports as T
from kicad_mcp.app import KICAD_CLI
W=Path('/tmp/c');W.mkdir()
def ex(p,k,tag,sh=True):
    o=W/f'{tag}.{"zip" if k=="odb" else "xml"}'
    e={**os.environ,**({'LD_PRELOAD':'/s/aud_fab/shuf.so'} if sh else {})}
    r=subprocess.run([str(KICAD_CLI),'pcb','export',k,'-o',str(o),str(p)],capture_output=True,text=True,env=e)
    if not o.exists(): raise SystemExit(f'{k} {tag}: {r.returncode} {r.stdout[-300:]} {r.stderr[-300:]}')
    if k=='odb':
        with zipfile.ZipFile(o) as z:x={n:T._norm(z.read(n).decode('utf-8','replace')) for n in z.namelist()}
    else: x=T._norm(o.read_text(encoding='utf-8'))
    o.unlink();return x
def dig(k,x): return sorted(T._odb(x).items()) if k=='odb' else T._ipc2581(x)
raw=lambda x:repr(sorted(x.items())) if isinstance(x,dict) else x
def boards():
    d=W/'nx';shutil.copytree('/w/examples/NodeX-F407/NodeX-F407',d);p=d/'NodeX-F407.kicad_pcb'
    b=pcbnew.LoadBoard(str(p))
    for i,f in enumerate(sorted(b.GetFootprints(),key=lambda f:f.GetReference())):
        if i%3==0: f.Flip(f.GetPosition(),pcbnew.FLIP_DIRECTION_TOP_BOTTOM)
        if i%7==0: f.SetOrientationDegrees(33)
    t=pcbnew.PCB_TEXT(b);t.SetText('KNOCK');t.SetIsKnockout(True);t.SetLayer(pcbnew.F_Cu);t.SetPosition(pcbnew.VECTOR2I_MM(150,120));b.Add(t)
    pcbnew.SaveBoard(str(p),b);yield 'NodeX, a third on the back',p
    D='/usr/share/kicad/demos/'
    for n in('stickhub/StickHub.kicad_pcb','multichannel/multichannel_mixer.kicad_pcb','video/video.kicad_pcb','complex_hierarchy/complex_hierarchy.kicad_pcb'):
        g=glob.glob(D+'**/'+Path(n).name,recursive=True)
        if g: yield Path(n).stem,g[0]
        else: print('no',n)
import tempfile
D_=T._design(Path(tempfile.mkdtemp()));first=D_['board']
base={k:dig(k,ex(first,k,'b')) for k in('ipc2581',)}
V=pcbnew.VECTOR2I_MM
def E(fn):
    b=pcbnew.LoadBoard(str(first));fn(b);q=Path(first).with_name('edit.kicad_pcb');pcbnew.SaveBoard(str(q),b);shutil.copy(Path(first).with_suffix('.kicad_pro'),q.with_suffix('.kicad_pro'));return q
def R(b):return b.FindFootprintByReference('R1')
def pad(b):return [p for p in R(b).Pads()][0]
def other(b):n=pad(b).GetNetname();return next(p.GetNet() for f in b.GetFootprints() for p in f.Pads() if p.GetNetname() not in('',n))
def nm(q,t): # the file name goes into the export
    return t
ed={'nothing (name only)':lambda b:0,'R1 moved 0.01':lambda b:R(b).Move(V(.01,0)),'pad on another net':lambda b:pad(b).SetNet(other(b)),
'pad wider 0.05':lambda b:pad(b).SetSize(pad(b).GetSize()+V(.05,0)),'track on another layer':lambda b:next(t for t in b.GetTracks() if t.Type()==pcbnew.PCB_TRACE_T and t.GetLayer()==pcbnew.F_Cu).SetLayer(pcbnew.B_Cu),
'via moved .01':lambda b:next(t for t in b.GetTracks() if t.Type()==pcbnew.PCB_VIA_T).Move(V(.01,0)),'via drill':lambda b:next(t for t in b.GetTracks() if t.Type()==pcbnew.PCB_VIA_T).SetDrill(250000),
'R1 turned 180':lambda b:R(b).SetOrientationDegrees(R(b).GetOrientationDegrees()+180),'zone outline':lambda b:[z.SetNet(next(p.GetNet() for f in b.GetFootprints() for p in f.Pads() if p.GetNetname() not in ('',z.GetNetname()))) for z in b.Zones()][:0]}
B2={}
for n,f in ed.items():
    q=E(f)
    for k in base:
        x=ex(q,k,'e');x=({kk.replace('edit','demo'):re.sub(r'\bedit\b','demo',v) for kk,v in x.items()} if isinstance(x,dict) else re.sub(r'\bedit\b','demo',x))
        d=dig(k,x)
        if n.startswith('nothing'): B2[k]=d;print('  resaved copy same as the original:',k,d==base[k])
        else: print('  ',n,k,'noticed' if d!=B2[k] else 'NOT NOTICED',flush=True)

x=ex(first,'ipc2581','p');print('ipc polarity',{v:x.count(f'polarity="{v}"') for v in set(re.findall(r'polarity="(\w+)"',x))})
