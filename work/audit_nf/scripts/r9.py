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

P={"J1":a,"U1":mcu,"U2":("Power_Protection:USBLC6-2SC6","USBLC6-2SC6")}
N=lambda x,y:{"DP":["J1.3","U2.1","U2.6",x],"DM":["J1.2","U2.3","U2.4",y],"GND":["J1.4","U1.8","U2.2"],"+5V":["J1.1","U2.5"]}
de('port + USBLC6',P,N("U1.33","U1.32"),h)
de('port + USBLC6 swapped',P,N("U1.32","U1.33"),h)
D={"J1":a,"U1":mcu,"R1":"22","R2":"22"}
de('D+ and D- shorted between R and chip',D,{"DP":["J1.3","R1.1"],"DM":["J1.2","R2.1"],"X":["R1.2","R2.2","U1.33"],"GND":["J1.4","U1.8"]},h)
de('stacked, both good',{"J1":("Connector:USB_A_Stacked","U"),"U1":("Interface_USB:USB2514B_Bi","USB2514B")},{"A":["J1.3","U1.2"],"B":["J1.2","U1.1"],"C":["J1.7","U1.4"],"D":["J1.6","U1.3"],"GND":["J1.4","J1.8","U1.37"]},h)
de('stacked, port 2 unwired',{"J1":("Connector:USB_A_Stacked","U"),"U1":mcu},{"A":["J1.3","U1.33"],"B":["J1.2","U1.32"],"GND":["J1.4","J1.8","U1.8"]},h)
for x in("CH334F",): print(__import__('subprocess').run(['python3','/a/scripts/show.py',x,'USB2514B_Bi'],capture_output=True,text=True).stdout[:3000])
sys.exit()
