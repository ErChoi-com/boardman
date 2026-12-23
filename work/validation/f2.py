from raw import *
from h import _n
import re,time
import f1
from f1 import F,BASE,T
from kicad_mcp.netlist_design import parse,check
from kicad_mcp.design_check import check_board
import kicad_mcp.schematic as SC
def fast(text):
    """same netlist, symbols on a grid joined by labels / power symbols"""
    d=parse(text); res,errs=check(d)
    if errs: raise ValueError(' | '.join(errs))
    parts={r:tuple(p[:3]) for r,p in res['parts'].items()} if isinstance(next(iter(res['parts'].values())),(list,tuple)) else res['parts']
    return d,res,parts
def build(text):
    d,res,parts=fast(text)
    dd=ROOT/f'f{next(_n)}'; sch=create_project(str(dd),'t')['schematic']
    x=y=60.96
    for r,p in parts.items():
        big=r[0]=='U' 
        SC.add_symbol(sch,p[0],x,y,ref=r,value=p[1],footprint=p[2] or '')
        x+=101.6
        if x>700: x=60.96; y+=152.4
        for k,v in (d['fields'].get(r) or {}).items(): SC.set_symbol_field(sch,r,k,v)
    flags=set()
    for n,ps in res['nets'].items():
        pw=n.startswith('+') or n in('GND','VBUS')
        for p in ps:
            SC.connect_power(sch,p,n) if pw else SC.label_pin(sch,p,n)
    for p in res.get('nc',d.get('nc',[])):
        try: SC.no_connect_pin(sch,p)
        except AttributeError: SC.add_no_connect(sch,p)
    return sch,d
if __name__=='__main__':
    print([n for n in dir(SC) if 'connect' in n or 'flag' in n.lower()])
    d,res,parts=fast(BASE); print({k:(str(v)[:200]) for k,v in res.items()})
