import sys,os,json,shutil,re,traceback
from pathlib import Path
root=sys.argv[1]
sys.path.insert(0,root); sys.path.insert(0,'/o')
import kicad_mcp, pcbnew
from val import good_board
from kicad_mcp import fab as F, rules as RU, design_check as D
from kicad_mcp.app import forget
from kicad_mcp.pcb_models_stackup import set_stackup
W=Path('/tmp/f'); shutil.rmtree(W,ignore_errors=True)
pcb=good_board(W/'p'); P=pcb.parent; os.chdir(W)
def ls(d): return sorted(str(x.relative_to(d)) for x in Path(d).rglob('*')) if Path(d).is_dir() else 'no dir'
def go(n,out,pre=None,show=None,**k):
    k.setdefault('waive',['all'])
    try:
        if pre: pre()
        r=F.fab_package(str(k.pop('board',pcb)),out_dir=out,**k); print('##',n,'OK' if r['ok'] else ('REFUSED',[b['code'] for b in r['blocked_by']],r.get('old_packages')), r.get('dir'),end=' ')
    except Exception as e: print('##',n,'EXC',type(e).__name__,str(e)[:230],end=' ')
    if show: print('LEFT',[x for x in ls(show) if 'gerbers/t-' not in x][:12],end='')
    print(flush=True)
w=lambda p,t='x':(Path(p).parent.mkdir(parents=True,exist_ok=True),Path(p).write_text(t))
go('default first',None); d=P/'fab/jlcpcb'
go('default again',None)
for os_f in ('.DS_Store','Thumbs.db','desktop.ini','._t-JLCPCB.zip'):
    go('OS file '+os_f,None,lambda:w(d/os_f),d); (d/os_f).unlink(missing_ok=True)
go('OS file in gerbers',None,lambda:w(d/'gerbers/.DS_Store'),d)
go('user file in gerbers',None,lambda:w(d/'gerbers/mine.txt'),d)
go('unzipped folder',None,lambda:w(d/'t-JLCPCB/a.gbr'),d)
shutil.rmtree(d/'t-JLCPCB',ignore_errors=True)
go('no manifest',None,lambda:(d/'fab-manifest.json').unlink(missing_ok=True),d)
go('.zip only',None,lambda:[shutil.rmtree(d/'gerbers',ignore_errors=True),(d/'fab-manifest.json').unlink(missing_ok=True)],d); shutil.rmtree(d,ignore_errors=True)
go('relative','order'); go('relative again','order'); go('relative ./','./order/'); go('relative ..','order/../order')
(W/'real').mkdir(); os.symlink(W/'real',W/'lnk'); go('symlink empty','lnk'); os.symlink(W/'order',W/'lnk2'); go('symlink to pkg','lnk2',None,W/'order')
os.symlink(W/'nowhere',W/'lnk3'); go('dangling','lnk3')
w(W/'file','hi'); go('a file','file',None); print((W/'file').read_text() if (W/'file').is_file() else 'GONE')
go('project folder',str(P),None,P); go('dot','.'); 
go('other fab same dir','order',None,W/'order',fab='generic')
pcb2=W/'p2/other.kicad_pcb'; pcb2.parent.mkdir(); shutil.copy(pcb,pcb2); shutil.copy(pcb.with_suffix('.kicad_pro'),pcb2.with_suffix('.kicad_pro'))
go('other board same dir','order',None,W/'order',board=pcb2)
go('kicad own gerbers folder','mine',lambda:(w(W/'mine/gerbers/my-F_Cu.gbr','HANDMADE'),w(W/'mine/panel-ORDER.zip','user zip')),W/'mine')
go('parent of gerbers w/ user docs','mine2',lambda:w(W/'mine2/gerbers/notes/deep.txt','HANDMADE'),W/'mine2')
go('home-like','docs',lambda:w(W/'docs/x-BOM-ABC.csv'),W/'docs')
go('blocked + junk default',None,lambda:w(d/'notes.txt'),d,waive=[]) ; 
go('out inside pkg',str(d/'gerbers'),None)
shutil.rmtree(d)
print('--- check_board after .DS_Store'); 
go('fresh',None); w(d/'.DS_Store')
r=D.check_board(str(pcb)); print(r['status'],r['failures'][:5])
go('real order .DS_Store',None,None,d,waive=[])
