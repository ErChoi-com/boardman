from r6 import *
import shutil
F="Resistor_SMD:R_0603_1608Metric"; mcu=("MCU_ST_STM32F1:STM32F103C8Tx","STM32F103C8T6")
it={"rails":{"+3V3":3.3},"loads":{"+3V3":0.05}}
P={"+3V3":["U1.1","U1.9","U1.24","U1.36","U1.48","C2.1"],"GND":["U1.8","U1.23","U1.35","U1.47","C2.2"]}
def pw(**k): return {a:b+k.get(a,[]) for a,b in P.items()}|{a:b for a,b in k.items() if a not in P}
B={"U1":mcu,"C2":"100n 16V","R1":("Device:R","22",F)}
go('USB D+ via 22R and USBLC6',{**B,"U2":("Power_Protection:USBLC6-2SC6","USBLC6-2SC6"),"J1":("Connector:USB_B_Micro","USB")},pw(DM=["U1.33","R1.1"],DP=["R1.2","U2.1","U2.6","J1.3"],GND=["U2.2","J1.5"]),it)
go('USB D+ via 22R no ESD part',{**B,"J1":("Connector:USB_B_Micro","USB")},pw(DM=["U1.33","R1.1"],DP=["R1.2","J1.3"],GND=["J1.5"]),it)
go('gate resistor, relay on the drain',{**B,"Q1":("Transistor_FET:2N7002","2N7002"),"K1":("Device:L","relay coil")},pw(G=["U1.10","R1.1"],GG=["R1.2","Q1.1"],GND=["Q1.2"],DR=["Q1.3","K1.1"],**{"+5V":["K1.2"]}),{"rails":{"+3V3":3.3,"+5V":5},"loads":{"+3V3":0.05,"+5V":0}})
shutil.copytree('/a/wt6/examples/gamepad-two-stick',W/'g')
s=W/'g/board/gamepad.kicad_sch'; i=json.loads((s.parent/'intent.json').read_text())
b=check_board(str(s),intent=i,skip=SK)
for k in('voltages','stress'): print(k,json.dumps(b['sections'][k])[:2500])
