import sys,json,shutil
from pathlib import Path
sys.path.insert(0,sys.argv[1]); sys.path.insert(0,'/o')
import kicad_mcp,pcbnew
from val import good_board,part,xy
from kicad_mcp import fab as F, design_check as D, edge_check as E
from kicad_mcp.app import forget
W=Path('/tmp/k'); shutil.rmtree(W,ignore_errors=True)
def show(n,f):
    try: r=f()
    except Exception as e: r=f'EXC {type(e).__name__} {str(e)[:250]}'
    print('##',n,json.dumps(r,default=str)[-900:],flush=True)
pcb=good_board(W/'p'); sch=str(pcb.with_suffix('.kicad_sch')); d=pcb.parent/'fab/jlcpcb'
it={'loads':{'+3V3':{'R1':0.05,'C1':0.01}},'copper':{'feeds':{'+3V3':'J1','GND':'J1'}}}
show('order',lambda:F.fab_package(str(pcb))['ok']); (d/'.DS_Store').write_text('x'); show('order w .DS_Store',lambda:F.fab_package(str(pcb))['ok'])
shutil.rmtree(d,ignore_errors=True)
o=W/'mine'; (o/'gerbers').mkdir(parents=True); (o/'gerbers/README.txt').write_text('my own'); (o/'gerbers/src').mkdir(); (o/'gerbers/src/rev1.gbr').write_text('hand made')
show('hand-made gerbers folder',lambda:(F.fab_package(str(pcb),out_dir=str(o))['ok'],sorted(str(p.relative_to(o)) for p in o.rglob('*') if p.name in('README.txt','rev1.gbr'))))
c=lambda s,i:D.check_board(s,i)['sections'].get('copper',{})
def lite(x): return {k:x.get(k) for k in('status','failures','why')}
show('copper fitted',lambda:lite(c(sch,it)))
p=Path(sch);t=p.read_text();at=t.index('"Reference" "R1"');h=t.rindex('(dnp no)',0,at);p.write_text(t[:h]+'(dnp yes)'+t[h+8:])
show('copper R1 DNP named in loads',lambda:lite(c(sch,it))); p.write_text(t)
b=pcbnew.LoadBoard(str(pcb)); part(b,'Connector_BarrelJack','BarrelJack_Horizontal','J9','JACK',115,75); part(b,'Connector_USB','USB_C_Receptacle_GCT_USB4115-03-C','J8','USB',115,85); pcbnew.SaveBoard(str(pcb),b); forget(str(pcb))
show('edge',lambda:E.check_edge_connectors(str(pcb)))
r=D.check_board(sch,{}); show('pcb sec',lambda:(r['sections']['pcb'].get('why'),r['not_checked'][-3:]))
show('fab says',lambda:F.fab_package(str(pcb),waive=['all'])['check_board'])
