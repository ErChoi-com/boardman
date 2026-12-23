import sys,re,glob; sys.path[:0]=['/a/scripts']
src=open('/a/scripts/r6.py').read().replace('/a/wt4','/a/wt5'); exec(src)
from kicad_mcp.design_check import check_design,worst_case
def de(name,parts,nets,it=None):
    n[0]+=1
    try:
        sch=V.schematic(W/str(n[0]),parts,nets); r=check_design(sch,it)
        print('##',name,'|',r['status'],'|',(r.get('why') or '')[:450],'\n   ',[(f['check'],f['part'],f['ok'],f.get('stated'),f['formula'][:70]) for f in r['findings']],flush=True)
    except Exception as e: print('##',name,'EXC',type(e).__name__,str(e)[:300],flush=True)
mcu=("MCU_ST_STM32F1:STM32F103C8Tx","STM32F103C8T6"); a=("Connector:USB_A","USB_A"); c=("Connector:USB_C_Receptacle_USB2.0_16P","USB_C")
h={"usb":{"pullup":"host"}}

SK2=[x for x in SK if x!='design']
def bd(name,parts,nets,it):
    n[0]+=1
    try:
        b=check_board(V.schematic(W/str(n[0]),parts,nets),intent=it,skip=SK2); d=b['sections']['design']; print('BD',name,d['status'],(d.get('why') or '')[:300],d.get('failures'),flush=True)
    except Exception as e: print('BD',name,'EXC',type(e).__name__,str(e)[:300],flush=True)
R5={"rails":{"+5V":5}}
A={"J1":a,"R3":"1k","D1":("Device:LED","RED"),"R1":"200"}
bd('DCP 200R + LED',A,{"+5V":["J1.1","R3.1"],"P":["J1.3","R1.1"],"M":["J1.2","R1.2"],"GND":["J1.4","D1.1"],"L":["R3.2","D1.2"]},R5)
bd('same, usb host stated',A,{"+5V":["J1.1","R3.1"],"P":["J1.3","R1.1"],"M":["J1.2","R1.2"],"GND":["J1.4","D1.1"],"L":["R3.2","D1.2"]},{**R5,**h})
C={"J1":c,"U1":mcu,"R1":"56k","R2":"56k"}
bd('Type-C host, two 56k Rp to 5V',C,{"+5V":["J1.A4","R1.1","R2.1"],"GND":["J1.A1","U1.8"],"CC1":["J1.A5","R1.2"],"CC2":["J1.B5","R2.2"],"DP":["J1.A6","J1.B6","U1.33"],"DM":["J1.A7","J1.B7","U1.32"]},{**R5,**h})
xt=("Device:Crystal","8MHz")
for v in("20p","22","TBD","0"):
    de('crystal cap '+v,{"U1":mcu,"Y1":xt,"C1":v,"C2":"20p"},{"I":["U1.5","Y1.1","C1.1"],"O":["U1.6","Y1.2","C2.1"],"GND":["U1.8","C1.2","C2.2"],"+3V3":["U1.1"]},{"rails":{"+3V3":3.3},"crystals":{"Y1":{"load_pf":13,"stray_pf":3}}})
I={"mode":"fast","cb_pf":100}
for v in("4.7k","TBD","0","4k7 0603"): de('i2c pullup '+v,{"U1":mcu,"R1":("Device:R",v),"R2":"2.2k"},{"SDA1":["U1.43","R1.1"],"SCL1":["U1.42","R2.1"],"+3V3":["U1.1","R1.2","R2.2"],"GND":["U1.8"]},{"rails":{"+3V3":3.3},"i2c":{"SDA1":I,"SCL1":I}})
r=("+12V",)
for L in("33u","33","TBD"):
  for f in (check_stress,):
    n[0]+=1
    try:
      sch=V.schematic(W/str(n[0]),{"U1":("Regulator_Switching:LM2596S-5","LM2596S-5"),"L1":L,"D1":("Device:D_Schottky","SS34"),"C1":"100u 50V"},{"+12V":["U1.1","C1.1"],"SW":["U1.2","L1.1","D1.1"],"+5V":["L1.2","U1.4"],"GND":["U1.3","U1.5","D1.2","C1.2"]})
      x=f(sch,{"rails":{"+12V":12,"+5V":5},"loads":{"+5V":1}}); print('buck L',L,x['status'],[(q['check'],q['part'],q['value'],q['ok']) for q in x['findings']],[(q['check'],q['part'],q['why'][:90]) for q in x['needs']],flush=True)
    except Exception as e: print('buck L',L,'EXC',type(e).__name__,str(e)[:200])
