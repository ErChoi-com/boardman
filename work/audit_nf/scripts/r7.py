import sys,re,glob; sys.path[:0]=['/a/scripts']
src=open('/a/scripts/r6.py').read().replace('/a/wt6','/a/wt5'); exec(src)
from kicad_mcp.design_check import check_design,worst_case
def de(name,parts,nets,it=None):
    n[0]+=1
    try:
        sch=V.schematic(W/str(n[0]),parts,nets); r=check_design(sch,it)
        print('##',name,'|',r['status'],'|',(r.get('why') or '')[:450],'\n   ',[(f['check'],f['part'],f['ok'],f.get('stated'),f['formula'][:70]) for f in r['findings']],flush=True)
    except Exception as e: print('##',name,'EXC',type(e).__name__,str(e)[:300],flush=True)
mcu=("MCU_ST_STM32F1:STM32F103C8Tx","STM32F103C8T6"); a=("Connector:USB_A","USB_A"); c=("Connector:USB_C_Receptacle_USB2.0_16P","USB_C")
h={"usb":{"pullup":"host"}}
de('port good',{"J1":a,"U1":mcu},{"DP":["J1.3","U1.33"],"DM":["J1.2","U1.32"],"GND":["J1.4","U1.8"]},h)
de('port swapped',{"J1":a,"U1":mcu},{"DP":["J1.3","U1.32"],"DM":["J1.2","U1.33"],"GND":["J1.4","U1.8"]},h)
de('D+ to chip, D- to nothing but R to ground',{"J1":a,"U1":mcu,"R1":"15k"},{"DP":["J1.3","U1.33"],"DM":["J1.2","R1.1"],"GND":["J1.4","U1.8","R1.2"]},h)
de('swapped behind a 4-pin choke L1',{"J1":a,"U1":mcu,"L1":("Device:L_Coupled","90R")},{"DP":["J1.3","L1.1"],"DM":["J1.2","L1.3"],"A":["L1.2","U1.32"],"B":["L1.4","U1.33"],"GND":["J1.4","U1.8"]},h)
de('swapped behind R TBD',{"J1":a,"U1":mcu,"R1":"TBD","R2":"22"},{"DP":["J1.3","R1.1"],"DM":["J1.2","R2.1"],"A":["R1.2","U1.32"],"B":["R2.2","U1.33"],"GND":["J1.4","U1.8"]},h)
de('DCP 200R',{"J1":a,"R1":"200"},{"P":["J1.3","R1.1"],"M":["J1.2","R1.2"],"GND":["J1.4"]},h)
de('charger + LED board',{"J1":a,"R3":"1k","D1":("Device:LED","RED")},{"+5V":["J1.1","R3.1"],"P":["J1.3","J1.2"],"GND":["J1.4","D1.1"],"L":["R3.2","D1.2"]},{"rails":{"+5V":5}})
xt=("Device:Crystal","8MHz")
P=lambda c1:({"U1":mcu,"Y1":xt,"C1":c1,"C2":"20p"},{"I":["U1.5","Y1.1","C1.1"],"O":["U1.6","Y1.2","C2.1"],"GND":["U1.8","C1.2","C2.2"],"+3V3":["U1.1"]})
for v in("20p","22","TBD","0"): de('crystal cap '+v,*P(v),{"rails":{"+3V3":3.3}})
for v in("4.7k","TBD","0","4k7 0603"): de('i2c pullup '+v,{"U1":mcu,"R1":("Device:R",v),"R2":"4.7k"},{"SDA1":["U1.43","R1.1"],"SCL1":["U1.42","R2.1"],"+3V3":["U1.1","R1.2","R2.2"],"GND":["U1.8"]},{"rails":{"+3V3":3.3}})
for v in("330","TBD"): de('led R '+v,{"R1":v,"D1":("Device:LED","RED")},{"+3V3":["R1.1"],"L":["R1.2","D1.2"],"GND":["D1.1"]},{"rails":{"+3V3":3.3}})
def full(name,parts,nets,it):
    n[0]+=1; sch=V.schematic(W/str(n[0]),parts,nets)
    for f in(check_design,worst_case,check_stress):
        try: r=f(sch,it); print('  ',name,f.__name__,r['status'],(r.get('why') or '')[:250],r.get('nets'),flush=True)
        except Exception as e: print('  ',name,f.__name__,'EXC',type(e).__name__,str(e)[:250],flush=True)
for r1,c1 in(("10k","104"),("10k","0.1"),("TBD","100n"),("100n","100n"),("10k","100n")):
    full(f'divider {r1} {c1}',{"R1":r1,"R2":"10k","C1":c1},{"+5V":["R1.1"],"MID":["R1.2","R2.1","C1.1"],"GND":["R2.2","C1.2"]},{"rails":{"+5V":5},"nets":{"MID":"2.5±10%"}})
