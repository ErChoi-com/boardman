from h import *
from h import _n
from kicad_mcp import schematic as SC
from kicad_mcp.project import create_project
FPS={'R':"Resistor_SMD:R_0603_1608Metric",'C':"Capacitor_SMD:C_0603_1608Metric",'L':"Inductor_SMD:L_0603_1608Metric",'LED':"LED_SMD:LED_0603_1608Metric",'D':'Diode_SMD:D_SMA'}
SY={'R':'Device:R','C':'Device:C','L':'Device:L','LED':'Device:LED','D':'Device:D','V':'Simulation_SPICE:VSIN','VDC':'Simulation_SPICE:VDC','VP':'Simulation_SPICE:VPULSE'}
def raw(parts,nets,power=('GND',)):
    """parts {ref:(sym,value[,fp])}; nets {name:[pins]}"""
    d=ROOT/f'r{next(_n)}'
    sch=create_project(str(d),'t')['schematic']
    for i,(r,p) in enumerate(parts.items()):
        s,v,*f=p; 
        SC.add_symbol(sch,SY.get(s,s),50.8+ (i%6)*50.8,50.8+(i//6)*50.8,ref=r,value=v,footprint=f[0] if f else FPS.get(s,''))
    for n,ps in nets.items():
        for p in ps:
            if n in power or n[0] in '+': SC.connect_power(sch,p,n)
            else: SC.label_pin(sch,p,n)
    return sch
