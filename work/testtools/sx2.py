import sys,tempfile; sys.path[:0]=['/repo']
import kicad_mcp, re
from pathlib import Path
from kicad_mcp import sexpr as S, schematic as SC
from kicad_mcp.project import create_project
from kicad_mcp.sync import get_netlist
d=tempfile.mkdtemp()
def nets(sch): 
    try: return [(n['name'],n['pins']) for n in get_netlist(sch)['nets']]
    except Exception as e: return repr(e)[:300]
# 2: newline in a field
sch=create_project(d+'/a','t')['schematic']
SC.add_symbol(sch,'Device:R',50,50,ref='R1'); print('before',nets(sch))
SC.set_symbol_field(sch,'R1','Note','line 1\nline 2'); print('after',nets(sch))
# KiCad's own multi-line field, value read and set back
sch=create_project(d+'/a2','t')['schematic']
SC.add_symbol(sch,'Device:R',50,50,ref='R1',value='X'); p=Path(sch)
p.write_text(p.read_text().replace('"Value" "X"','"Value" "10k\\n1%"')); 
v=[s for s in SC.list_schematic_symbols(sch) if s['ref']=='R1'][0]['value']; print('read',repr(v))
SC.set_symbol_field(sch,'R1','Value',v); print(re.findall(r'"Value" "10k.*',p.read_text()))
# 3: a pin at 12.5 mil grid past 100 mm
for x in (99.695,100.0125):
    sch=create_project(d+f'/b{x}','t')['schematic']; p=Path(sch)
    SC.add_symbol(sch,'Device:R',50.8,50.8,ref='R1')
    SC.add_symbol(sch,'Device:R',76.2,76.2,ref='R2')
    t=p.read_text(); a,b=t.count('(at 50.8 50.8'),0
    t=t.replace('(at 50.8 50.8',f'(at {x} 50.8'); p.write_text(t)
    print(x,SC.label_pin(sch,'R1.1','SIG'),SC.label_pin(sch,'R2.1','SIG'))
    print([l.strip() for l in p.read_text().splitlines() if '(xy' in l or 'label' in l]); print(nets(sch))
