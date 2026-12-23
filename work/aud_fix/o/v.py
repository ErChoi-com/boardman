import sys,shutil,json,os
from pathlib import Path
sys.path.insert(0,'/fix'); sys.path.insert(0,'/o')
import kicad_mcp,pcbnew
from kicad_mcp import fab as F
B={p.parent.name:p for p in Path('/tmp/boards').glob('*/*.kicad_pcb')}
bad=0
def snap(o): return {str(p.relative_to(o)) for p in o.rglob('*')} if o.is_dir() else set()
for tag in ('main','old','fix'):
    for k,b in B.items():
        for asm in ('True','False'):
            o=Path('/tmp/pk')/tag/k/asm
            if not o.is_dir(): print('none',o); continue
            w=lambda:F._foreign(o)
            if w(): bad+=1; print('REFUSED real package',tag,k,asm,w())
            m=o/F.MANIFEST; keep=m.read_text(encoding='utf-8')
            for t in ('','{','[]','null','"x"','{"board":null}','{"board":""}','{"board":5}'):
                m.write_text(t); 
                try: f=w()
                except Exception as e: f=['EXC '+repr(e)]
                if f: bad+=1; print('damaged',repr(t),tag,k,asm,f[:3])
            m.unlink(); f=w()
            if f: bad+=1; print('no manifest',tag,k,asm,f[:3])
            m.write_text(keep,encoding='utf-8')
            # user files
            for u in ('notes.txt','gerbers/notes.txt','gerbers/sub/a.gbr','sub/x','panel-JLCPCB.zip','gerbers/other-F_Cu.gtl','empty/','quote.csv','gerbers/._d/q.txt'):
                p=o/u; 
                if u.endswith('/'): p.mkdir()
                else: p.parent.mkdir(parents=True,exist_ok=True); p.write_text('u')
                if not w(): bad+=1; print('LOST user file',u,tag,k,asm)
                m.unlink()
                if not w(): bad+=1; print('LOST user file (no manifest)',u,tag,k,asm)
                m.write_text(keep,encoding='utf-8')
                if p.is_dir(): p.rmdir()
                else: p.unlink()
                for q in(o/'gerbers/sub',o/'sub',o/'gerbers/._d'):
                    if q.exists(): q.rmdir()
print('recognition done, bad',bad)
# really replace, one per old tag
for tag in('main','old'):
    for k in('uni','four','dots'):
        o=Path('/tmp/pk')/tag/k/'True'; r=F.fab_package(str(B[k]),out_dir=str(o),waive=['all']); print('replace',tag,k,r['ok'],F._foreign(o)); r=F.fab_package(str(B[k]),out_dir=str(o),waive=['all'],assembly=False); print(' again',r['ok'],sorted(p.name for p in o.iterdir()))
b=B['plain']; o=Path('/tmp/x1')
def go(n,**kw):
    try: r=F.fab_package(str(kw.pop('board',b)),out_dir=str(o),waive=kw.pop('waive',['all'])); print('##',n,r['ok'],[x['code'] for x in r.get('blocked_by',[])],sorted(snap(o))[:3] if not r['ok'] else '')
    except BaseException as e: print('##',n,type(e).__name__,str(e)[:260])
go('make'); m=o/F.MANIFEST; good=json.loads(m.read_text())
for v in ([['a']],[{}],[None,5],[],{'a':1},'x',good['files']+['../../etc','/abs'],['gerbers']):
    if not o.exists(): go('make')
    m.write_text(json.dumps(good|{'files':v})); go('files='+str(v)[:40]); 
    if o.exists(): shutil.rmtree(o)
    go('  remake')
# renamed board
r2=Path('/tmp/ren/new name.kicad_pcb'); r2.parent.mkdir()
for e in('.kicad_pcb','.kicad_pro','.kicad_sch'): shutil.copy(b.with_suffix(e),r2.with_suffix(e))
go('renamed board',board=r2)
# break off
real=F.cli
for at in(1,2):
    c=[0]
    def br(*a,**k):
        if 'export' in a and ('gerbers' in a or 'drill' in a):
            c[0]+=1
            if c[0]==at:
                if at==1:
                    real(*a,**k); raise KeyboardInterrupt('broken')
                raise RuntimeError('broken')
        return real(*a,**k)
    F.cli=br; go(f'break at {at}'); F.cli=real; print('   left',sorted(snap(o))[:20]); go('after break')
zf=F.zipfile.ZipFile
def bz(*a,**k): Path(a[0]).write_bytes(b'half'); raise OSError('disk full')
F.zipfile.ZipFile=bz; go('break in zip'); F.zipfile.ZipFile=zf; go('after')
mf=F._placement_sheet
F._placement_sheet=lambda *a:1/0; go('break in csv'); F._placement_sheet=mf; (o/'mine.txt').write_text('u'); go('user file after break'); (o/'mine.txt').unlink(); go('after')
for u in('.DS_Store','Thumbs.db','desktop.ini','gerbers/.DS_Store'): (o/u).write_text('x'); go('OS '+u)
shutil.rmtree(o); (o/'gerbers/src').mkdir(parents=True); (o/'gerbers/README.txt').write_text('my'); (o/'gerbers/src/rev1.gbr').write_text('h'); go('finding 2'); print(sorted(snap(o)))
shutil.rmtree(o); (o/'gerbers').mkdir(parents=True); (o/'gerbers/t-F_Cu.gbr').write_text('hand'); go('hand gerbers same stem'); (o/'t-JLCPCB.zip').write_text('hand zip'); go('hand gerbers + zip named like ours')
o=Path('/tmp/x2'); o.mkdir(); (o/'a.txt').write_text('u'); 
p2=Path('/tmp/un/u.kicad_pcb'); p2.parent.mkdir(); bb=pcbnew.LoadBoard(str(b)); [bb.Delete(t) for t in list(bb.GetTracks())[:6]]; pcbnew.SaveBoard(str(p2),bb)
go('blocked with foreign files',board=p2,waive=[]); print(sorted(snap(o)))
