import sys,tempfile; sys.path[:0]=['/repo']
import kicad_mcp
from kicad_mcp import sexpr as S, schematic as SC, sch_graphics_variants as G
from kicad_mcp.project import create_project
from kicad_mcp.sync import get_netlist
for v in (123.4567,100.0125,1234.5678,101.6254,0.00004,-0.00004): print(v,S.fmt(v))
d=tempfile.mkdtemp(); sch=create_project(d,'t')['schematic']
def nets(): 
    try: return [(n['name'],n['pins']) for n in get_netlist(sch)['nets']]
    except Exception as e: return repr(e)[:300]
SC.add_symbol(sch,'Device:R',100.0125,100.0125,ref='R1')
SC.add_symbol(sch,'Device:R',120.65,100.0125,ref='R2')
print(SC.connect_pins(sch,'R1.1','R2.1')); print(nets())
print([l for l in open(sch) if '100.01' in l][:6])
import inspect
print([n for n in dir(G) if 'text' in n])
sch2=create_project(d+'/b','t')['schematic']
try:
    print(G.add_schematic_text(sch2,'line1\nline2',50,50))
    print([l for l in open(sch2) if 'line' in l])
    from kicad_mcp.cli_tools import run_erc
    print(run_erc(sch2)['violations'])
except Exception as e: print('ERR',repr(e)[:400])
sch3=create_project(d+'/c','t')['schematic']
SC.add_symbol(sch3,'Device:R',50,50,ref='R1')
try:
    print(SC.set_symbol_field(sch3,'R1','Note','a\nb')); sch=sch3; print(nets())
except Exception as e: print('ERR',repr(e)[:400])
# KiCad-escaped newline read and written back
print(repr(S.parse('(x "a\\nb")')), S.q(S.parse('(x "a\\nb")')[1]))
