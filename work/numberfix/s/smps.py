import sys; sys.path.insert(0,'/n/fzw')
import collections
from kicad_mcp import schematic as SC, sexpr as S, sch_project_more as M
D='/usr/share/kicad/demos/'
s=SC.Sch(D+'simulation/power_supplies/boost/smps-com.kicad_sch')
print(collections.Counter((SC._prop(t,'Reference'),SC._sym_summary(t)['unit'],SC._lib_key(t)) for _,_,t in s.placed()))
c=M._Conn(s); 
for p,n,pw in c.pins: print(p['pin'],p['x_mm'],p['y_mm'],p['type'],str(c.find(n))[:40])
for f,rs in (('IO',('R601','SW601')),('PCIe-M2',('TP701',))):
    s=SC.Sch(D+f'cm5_minima/{f}.kicad_sch')
    for _,_,t in s.placed():
        if SC._prop(t,'Reference') in rs: print(SC._prop(t,'Reference'),[S.first(t,k) for k in('on_board','in_bom','dnp','exclude_from_sim','uuid')],SC._pin_positions(s,t), S.first(t,'instances'))
