from r6 import *
mcu=("MCU_ST_STM32F1:STM32F103C8Tx","STM32F103C8T6")
P={"+3V3":["U1.1","U1.9","U1.24","U1.36","U1.48"],"GND":["U1.8","U1.23","U1.35","U1.47"]}
def pw(**k): return {a:b+k.get(a,[]) for a,b in P.items()}|{a:b for a,b in k.items() if a not in P}
it={"rails":{"+3V3":3.3},"loads":{"+3V3":0.05}}
D1=("Device:D","1N4148")
go('GPIO charge pump doubler, C2 rated 4V (real about 5.4 V)',{"U1":mcu,"C1":"100n 16V","C2":"1u 4V","D1":D1,"D2":D1},pw(P=["U1.10","C1.1"],A=["C1.2","D1.1","D2.2"],VDBL=["D2.1","C2.1"],GND=["C2.2"],**{"+3V3":["D1.2"]}),it)
go('discrete boost, C2 rated 10V',{"U1":mcu,"L1":("Device:L","10u"),"Q1":("Transistor_FET:2N7002","2N7002"),"D1":D1,"C2":"1u 10V"},pw(G=["U1.10","Q1.1"],SWX=["L1.2","Q1.3","D1.2"],HV=["D1.1","C2.1"],GND=["Q1.2","C2.2"],**{"+3V3":["L1.1"]}),it)
