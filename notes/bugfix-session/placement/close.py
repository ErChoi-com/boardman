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
first=None
for name,p in boards():
    if first is None:first=p
    b=pcbnew.LoadBoard(str(p));fs=b.GetFootprints()
    print(f'== {name}: parts {len(fs)}, back {sum(f.IsFlipped() for f in fs)}, vias {sum(t.Type()==pcbnew.PCB_VIA_T for t in b.GetTracks())}, zones {len(b.Zones())}, layers {b.GetCopperLayerCount()}',flush=True)
    for k in('ipc2581','odb'):
        t=time.time();xs=[ex(p,k,'a') for _ in range(4)]
        ds=[]
        for x in xs:
            try: ds.append(dig(k,x))
            except Exception as e: print('  ',k,'CRASH',type(e).__name__,str(e)[:300])
        ds0=ds[0] if ds else None
        diff=[T._first_difference(ds0,d) for d in ds[1:]]
        print('  ',k,'texts',len({raw(x) for x in xs}),'of 4; contents',len({repr(d) for d in ds}),f'{time.time()-t:.0f}s',flush=True)
        for x in [d for d in diff if d][:1]: print('     ',x[:900])
        if not any(diff) and ds and k=='odb': print('      dark/clear groups per layer',{n.split('/')[-2]:[g[0]+str(len(g[1])) for g in v[1]][:6] for n,v in ds0 if n.endswith('/features') and len(v[1])>1})
# real edits on the first board
base={k:dig(k,ex(first,k,'b')) for k in('ipc2581','odb')}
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
        x=ex(q,k,'e');x=({kk.replace('edit','NodeX-F407'):re.sub(r'\bedit\b','NodeX-F407',v) for kk,v in x.items()} if isinstance(x,dict) else re.sub(r'\bedit\b','NodeX-F407',x))
        d=dig(k,x)
        if n.startswith('nothing'): B2[k]=d;print('  resaved copy same as the original:',k,d==base[k])
        else: print('  ',n,k,'noticed' if d!=B2[k] else 'NOT NOTICED',flush=True)
# order of dark and clear by hand
x=ex(first,'ipc2581','p');print('ipc polarity attributes',{v:x.count(f'polarity="{v}"') for v in set(re.findall(r'polarity="(\w+)"',x))})
sets=list(re.finditer(r'[ \t]*<Set [^>]*>.*?</Set>\n',x,re.S))
o=ex(first,'odb','p')
for n,t in o.items():
    if n.endswith('f.cu/features'):
        L=t.splitlines();i=next(i for i,l in enumerate(L) if l.startswith('P '));j=[i for i,l in enumerate(L) if l.startswith('P ')][-1];f=L[i].split(' ');f[4]='N';M=L[:];M[i]=' '.join(f);A=M[:];l=A.pop(i);A.insert(j,l)
        nf={kk:v for kk,v in o.items() if not kk.endswith('eda/data')}
        print('odb: a clear pad drawn first or last tells apart',T._odb({**nf,n:'\n'.join(M)})!=T._odb({**nf,n:'\n'.join(A)}))
