import sys; sys.argv=['x','none']
from e1 import *
from kicad_mcp import simulate as SIM
for val in ('red','LED','1N4148'):
    s=q({'R1':'330','D1':('Device:LED' if val!='1N4148' else 'Diode:1N4148',val),'R2':'1k'},{'+3V3':['R1.1','R2.1'],'A':['R1.2','D1.2'],'GND':['D1.1','R2.2']})
    r=check_voltages(s); J(r)
    print([l for l in SIM._netlist(s,ROOT) if l[:1] in 'DR.'])
s=q({'R1':'330','D1':('Device:LED','red'),'R2':'150','D2':('Device:LED','blue'),'J1':('Connector_Generic:Conn_01x02','p')},{'+3V3':['R1.1','J1.2'],'A':['R1.2','D1.2'],'GND':['D1.1','R2.2','J1.1'],'+5V':['D2.2'],'K':['D2.1','R2.1']})
J(check_voltages(s)); J(check_design(s))
