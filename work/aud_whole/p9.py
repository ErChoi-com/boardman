import sys; which=sys.argv[1]; sys.argv=['x','new']
exec(open('/w/p7.py').read().split('# supply select')[0])
from kicad_mcp import simulate as SIM
import tempfile
s=V.schematic(fold('z'+which),{'R1':'0','R3':'100','J1':V.HEADER2},{'+3V3':['R1.1','J1.1'],'GND':['J1.2','R3.2'],'VSEL':['R1.2','R3.1']})
with tempfile.TemporaryDirectory() as t: print('\n'.join(SIM._netlist(s,Path(t),[])))
x=CV.check_voltages(s); print(x.get('status',x['passed']),x['nets'],x['unknown'],x['violations'])
