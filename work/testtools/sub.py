import sys,tempfile; sys.path[:0]=['/repo']
import kicad_mcp, pcbnew
from pathlib import Path
from kicad_mcp import calculators as C
b=Path(tempfile.mkdtemp())/'b.kicad_pcb'
b.write_text('''(kicad_pcb (version 20241229) (generator "pcbnew") (general (thickness 1.6)) (paper "A4")
 (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
 (setup (stackup (layer "F.Cu" (type "copper") (thickness 0.035))
  (layer "dielectric 1" (type "prepreg") (thickness 0.1) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02)
    addsublayer (thickness 1.2) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
  (layer "B.Cu" (type "copper") (thickness 0.035)) (copper_finish "None") (dielectric_constraints no))))''')
x=pcbnew.LoadBoard(str(b)); out=b.with_name('c.kicad_pcb'); pcbnew.SaveBoard(str(out),x)
t=out.read_text(); i=t.find('(stackup'); print(t[i:i+900])
print(C.board_stackup(str(out))); print(C.calc_impedance(0.2,board_path=str(out)))
from kicad_mcp.pcb_models_stackup import get_stackup_layers
r=get_stackup_layers(str(out)); print('GET',r)
print('50 ohm width', C.calc_width_for_impedance(50,board_path=str(out))['width_mm'])
