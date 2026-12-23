import sys,tempfile; sys.path.insert(0,'/repo')
from pathlib import Path
from kicad_mcp import project,schematic as SC,sync,schematic_extra as SX
def run(name,f):
    for x in (99.695,100.0125,1003.4567):
        d=tempfile.mkdtemp(); sch=project.create_project(d,'t')['schematic']
        SC.add_symbol(sch,'Device:R',25.4,50.8,ref='R1'); t=Path(sch).read_text(); Path(sch).write_text(t.replace('(at 25.4 50.8 0)',f'(at {x} 50.8 0)'))
        try: f(sch,x); r={n['name']:n['nodes'] for n in sync._read_netlist(sch)[1]}; r='SIG' in ' '.join(r)
        except Exception as e: r=repr(e)[:150]
        print(name,x,'connected' if r is True else r,flush=True)
def y(sch): return SC.get_symbol_pins(sch,'R1')[0]['y_mm']
run('add_label',lambda s,x: SC.add_label(s,'SIG',x,y(s),kind='global'))
if hasattr(SC,'connect_pin'): run('connect_pin',lambda s,x: SC.connect_pin(s,'R1.1','SIG'))
if hasattr(SC,'label_pin'): run('label_pin',lambda s,x: SC.label_pin(s,'R1.1','SIG'))
