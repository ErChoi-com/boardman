import sys,tempfile; sys.path.insert(0,"tests")
from pathlib import Path
import _validation as V
from kicad_mcp import stress, check_voltages as CV
sch=V.schematic(Path(tempfile.mkdtemp())/"b",{"R1":"47","D1":("Device:LED","red"),"U1":("Comparator:LM393","LM393")},
 {"+5V":["R1.1"],"A":["R1.2","D1.2"],"K":["D1.1","U1.1"],"GND":["U1.2"],"REF":["U1.3"]})
o=CV.check_voltages(sch); print(o["nets"],o["unknown"],o["currents"])
r=stress.check_stress(sch,{"parts":{"D1":{"if_max":0.02}},"rails":{"+5V":5},"sources":["+5V"],"loads":{"+5V":0}})
print(r["dc_currents"]); print([f for f in r["findings"] if f["part"]=="D1"])
