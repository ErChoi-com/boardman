import sys,time,json,os,itertools
sys.path[:0]=['/repo','/repo/tests']
from pathlib import Path
import kicad_mcp
from kicad_mcp.netlist_design import design_from_netlist
_n=itertools.count()
import tempfile
ROOT=Path(tempfile.mkdtemp(prefix='val_'))
def mk(net,intent=None):
    d=ROOT/f'p{next(_n)}'
    if intent is not None: net=net.rstrip()+"\nintent "+json.dumps(intent)+"\n"
    t=time.time()
    r=design_from_netlist(str(d),'t',net)
    if not r.get('ok'): print('BUILD',json.dumps(r)[:1500])
    return str(d/'t.kicad_sch')
def J(x,n=3000): print(json.dumps(x,default=str,ensure_ascii=False)[:n],flush=True)
