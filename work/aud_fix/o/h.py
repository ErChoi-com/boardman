# hierarchical / names vs KiCad netlist
import sys,subprocess,shutil
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import kicad_mcp
from kicad_mcp import schematic as SC, sch_project_more as M, sexpr as S, sch_units_buses as U
from kicad_mcp import hierarchy as H
from kicad_mcp.project import create_project
W=Path('/tmp/h1'); shutil.rmtree(W,ignore_errors=True)
def nl(sch):
    out=Path('/tmp/x.net'); r=subprocess.run(['kicad-cli','sch','export','netlist','-o',str(out),str(sch)],capture_output=True,text=True)
    return {S.first(n,'name')[1]:{f"{S.first(d,'ref')[1]}.{S.first(d,'pin')[1]}" for d in S.find(n,'node')} for n in S.find(S.first(S.parse(out.read_text()),'nets'),'net')}
def check(name,root,sheets):
    nets=nl(root); want={p:frozenset(v) for v in nets.values() for p in v}
    bad=[]
    for f in sheets:
        sch=M._sch(str(f)); ps=[p for _,_,t in sch.placed() if not M._is_power(sch,t) for p in SC._pin_positions(sch,t)]
        local={p['pin'] for p in ps}
        for p in ps:
            g=M.schematic_connections_at(str(f),p['x_mm'],p['y_mm'])
            w=want.get(p['pin'],frozenset())
            if set(g['pins'])!=w&local or set(g['net_pins'])!=set(w): bad.append((p['pin'],g['net'],g['pins'],sorted(w)))
    print('##',name,'BAD' if bad else 'ok',bad[:4],{k:sorted(v) for k,v in nets.items() if len(v)>1},flush=True)
def R(sch,ref,x,y=50.8): return SC.add_symbol(sch,'Device:R',x,y,ref=ref)
def lab(sch,pin,n,k): SC.label_pin(sch,pin,n,kind=k)
import inspect
from kicad_mcp import project
fn=[n for n in dir(H)+dir(M) if 'sheet' in n.lower()]; print(fn)
def proj(n): return create_project(str(W/n),n)['schematic']
def pair(name,a,b,n1='SIG',n2=None):
    s=proj(name); R(s,'R1',50.8);R(s,'R2',101.6)
    for ref,k in (('R1',a),('R2',b)):
        if k=='power': 
            p=[q for q in SC.get_symbol_pins(s,ref) if q['pin'].endswith('.1')][0]; SC.add_symbol(s,'power:'+n1,p['x_mm'],p['y_mm'])
        else: lab(s,ref+'.1',n1 if ref=='R1' else (n2 or n1),k)
    check(name,s,[s])
pair('loc_glob','local','global'); pair('loc_hier','local','hierarchical'); pair('glob_hier','global','hierarchical')
pair('glob_pwr','global','power','+5V'); pair('loc_pwr','local','power','+5V'); pair('hier_pwr','hierarchical','power','+5V'); pair('case','local','local','SIG','sig'); pair('case_g','global','local','VCC','vcc')
for n,fn in (('pwrflag_renamed',0),):
    s=proj(n); R(s,'R1',50.8); R(s,'R2',101.6)
    for r,v in (('R1','+5V'),('R2','GND')):
        p=[q for q in SC.get_symbol_pins(s,r) if q['pin'].endswith('.1')][0]
        SC.add_symbol(s,'power:PWR_FLAG',p['x_mm'],p['y_mm']); SC.label_pin(s,r+'.2','N'+r)
    check(n,s,[s])
def two(n,la,lb,kind,twice=False,top=None):
    s=proj(n); d=Path(s).parent
    H.add_sheet(s,'A',file='a.kicad_sch',x_mm=150,y_mm=50); H.add_sheet(s,'B',file='a.kicad_sch' if twice else 'b.kicad_sch',x_mm=150,y_mm=120)
    subs=['a.kicad_sch']+([] if twice else ['b.kicad_sch'])
    for i,f in enumerate(subs):
        f=str(d/f); R(f,f'R{10*(i+1)+1}',50.8); R(f,f'R{10*(i+1)+2}',101.6)
        lab(f,f'R{10*(i+1)+1}.1',la if i==0 else lb,kind); lab(f,f'R{10*(i+1)+2}.1',la if i==0 else lb,kind)
    R(s,'R1',50.8); 
    if top: lab(s,'R1.1',*top)
    check(n,s,[s]+[str(d/f) for f in subs])
two('two_same_local','SIG','SIG','local',top=('SIG','local'))
two('two_same_global','SIG','SIG','global',top=('SIG','local'))
two('hier_unlinked','SIG','SIG','hierarchical',top=('SIG','global'))
two('local_vs_pwrname','GND','GND','local',top=('GND','global'))
#two('twice_local','SIG','SIG','local',twice=True,top=('SIG','local'))
s=proj('tw'); d=Path(s).parent
R(s,'R1',50.8); lab(s,'R1.1','SIG','local')
H.add_sheet(s,'A',file='a.kicad_sch',x_mm=150,y_mm=50); f=str(d/'a.kicad_sch'); R(f,'R11',50.8); R(f,'R12',101.6); lab(f,'R11.1','SIG','local'); lab(f,'R12.1','SIG','local')
H.add_sheet(s,'B',file='a.kicad_sch',x_mm=150,y_mm=120)
check('twice',s,[s,f])
s=proj('bus')
U.add_bus(s,[[101.6,50.8],[101.6,101.6]]); U.add_bus_label(s,'D[0..1]',101.6,50.8)
R(s,'R1',127,60.96);R(s,'R2',150,60.96);R(s,'R3',170,60.96); lab(s,'R1.1','D0','local');lab(s,'R2.1','D0','global');lab(s,'R3.1','D1','local')
check('bus_names',s,[s])
