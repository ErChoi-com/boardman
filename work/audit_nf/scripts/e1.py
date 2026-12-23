from r6 import *
H=V.HEADER2; F="Resistor_SMD:R_0603_1608Metric"; X_=X
mcu=("MCU_ST_STM32F1:STM32F103C8Tx","STM32F103C8T6")
P={"+3V3":["U1.1","U1.9","U1.24","U1.36","U1.48","C9.1"],"GND":["U1.8","U1.23","U1.35","U1.47","C9.2"]}
def pw(**k): return {a:b+k.get(a,[]) for a,b in P.items()}|{a:b for a,b in k.items() if a not in P}
B={"U1":mcu,"C9":"100n 16V"}
it={"rails":{"+3V3":3.3},"loads":{"+3V3":0.05}}
r12={"rails":{"+12V":12},"loads":{"+12V":0}}
_s=V.schematic
def own(*a,**k):
    p=_s(*a,**k); t=Path(p).read_text(); Path(p).write_text(t.replace('Connector_Generic:Conn_01x02','MyParts:HDR2').replace('"Conn_01x02_','"HDR2_')); return p
r100=("Device:R","100",F)
# range used
go('1a SENSE 0..12 100R 0603',{"J1":H,"R1":r100,"C2":"100n 16V"},{"SENSE":["J1.1","R1.1"],"GND":["J1.2","R1.2","C2.2"],"+3V3":["C2.1"]},{"rails":{"+3V3":3.3},"loads":{"+3V3":0},"nets":{"SENSE":[0,12]}})
go('1b 4V cap behind 1k',{"J1":H,"R3":"1k","C1":"100n 4V","R1":"10k"},{"IN":["J1.1","R3.1"],"S":["R3.2","C1.1","R1.1"],"GND":["J1.2","C1.2","R1.2"]},{"nets":{"IN":[0,12]}})
go('1b fuse',{"J1":H,"F1":("Device:Fuse","1A"),"C1":"100n 4V","R1":"10k"},{"IN":["J1.1","F1.1"],"S":["F1.2","C1.1","R1.1"],"GND":["J1.2","C1.2","R1.2"]},{"nets":{"IN":[0,12]}})
go('1b fuse, excluded J',{"J1":H,"F1":("Device:Fuse","1A"),"C1":"100n 4V","R1":"10k"},{"IN":["J1.1","F1.1"],"S":["F1.2","C1.1","R1.1"],"GND":["J1.2","C1.2","R1.2"]},{"nets":{"IN":[0,12]}},{"J1":X_})
go('2 LTC4365',{"U1":("Power_Management:LTC4365TS8","LTC4365"),"C1":"10n 25V","C2":"100n 50V"},{"+12V":["U1.1","C2.1"],"GND":["U1.4","C1.2","C2.2"],"GATE":["U1.8","C1.1"]},r12)
V.schematic=own
for r in("H1","X1"): go('3 own header '+r,{r:H,"C1":"100n 7V","R1":"10k"},{"SENSE":[r+".1","C1.1","R1.1"],"GND":["R1.2","C1.2"],"+3V3":[r+".2"]},{"rails":{"+3V3":3.3},"loads":{"+3V3":0}})
V.schematic=_s
go('4a TPS61200 switch node',{"U1":("Regulator_Switching:TPS61200DRC","TPS61200"),"L1":("Device:L","2u2"),"C1":"1n 10V","C2":"10u 10V"},{"+3V3":["L1.1","U1.5","C2.1"],"SWN":["L1.2","U1.3","C1.1"],"GND":["C1.2","C2.2"]},{"rails":{"+3V3":3.3},"loads":{"+3V3":0}})
D1=("Device:D","1N4148")
go('4b doubler',{**B,"C1":"100n 16V","C2":"1u 4V","D1":D1,"D2":D1},pw(P=["U1.10","C1.1"],A=["C1.2","D1.1","D2.2"],VDBL=["D2.1","C2.1"],GND=["C2.2"],**{"+3V3":["D1.2"]}),it)
go('5 LP2985 bypass',{"U1":("Regulator_Linear:LP2985-3.3","LP2985-3.3"),"C1":"10n 10V"},{"+12V":["U1.1"],"GND":["U1.2","C1.2"],"+3V3":["U1.5"],"BYP":["U1.4","C1.1"]},{"rails":{"+12V":12,"+3V3":3.3},"loads":{"+12V":0,"+3V3":0}})
go('5 TB6612 STBY',{"U1":mcu,"U2":("Driver_Motor:TB6612FNG","TB6612FNG"),"C1":"100n 10V","C9":"100n 16V"},pw(GND=["C1.2","U2.3","U2.9","U2.18"],STBY=["U1.10","U2.19","C1.1"],**{"+3V3":["U2.20"],"+12V":["U2.13","U2.14","U2.24"]}),{"rails":{"+12V":12,"+3V3":3.3},"loads":{"+12V":0,"+3V3":0.05}})
R=("Device:R","22",F)
go('6 USBLC6',{**B,"R1":R,"U2":("Power_Protection:USBLC6-2SC6","USBLC6-2SC6"),"J1":("Connector:USB_B_Micro","USB")},pw(DM=["U1.33","R1.1"],DP=["R1.2","U2.1","U2.6","J1.3"],GND=["U2.2","J1.5"]),it)
go('6 gate+coil, buzzer',{**B,"R1":R,"R3":R,"BZ1":("Device:Buzzer","BZ"),"Q1":("Transistor_FET:2N7002","2N7002"),"K1":("Device:L","coil")},pw(G=["U1.10","R1.1"],GG=["R1.2","Q1.1"],GND=["Q1.2","BZ1.2"],DR=["Q1.3","K1.1"],BZ=["U1.11","R3.1"],BA=["R3.2","BZ1.1"],**{"+3V3":["K1.2"]}),it)
go('7 R-78E5.0-0.5',{"U1":("Converter_DCDC:R-78E5.0-0.5","R-78E5.0-0.5"),"C1":"100n 2V","C2":"100n 100V"},{"+24V":["U1.1","C2.1"],"GND":["U1.2","C1.2","C2.2"],"VREG":["U1.3","C1.1"]},{"rails":{"+24V":24},"loads":{"VREG":0.1,"+24V":0}})
go('8 open drain pulled to 12',{"U1":("Power_Management:LTC4365TS8","x"),"R1":"10k","C1":"100n 6.3V"},{"+12V":["R1.1","U1.1"],"GND":["U1.4","C1.2"],"F":["U1.6","R1.2","C1.1"]},r12)
# new attacks
go('N1 ADC filter: connector SENS and ADC both given 0..3.3, 100R 0603',{**B,"J1":H,"R1":r100,"C1":"100n 16V"},pw(SENS=["J1.1","R1.1"],ADC=["R1.2","C1.1","U1.10"],GND=["J1.2","C1.2"]),{**it,"nets":{"SENS":[0,3.3],"ADC":[0,3.3]}})
buck={"U1":("Regulator_Switching:LM2596S-ADJ","LM2596S-ADJ"),"L1":("Device:L","33u"),"D1":("Device:D_Schottky","SS34"),"C1":"100u 50V","C2":"100u 4V","R1":"3k","R2":"1k"}
bn={"+12V":["U1.1","C1.1"],"SW":["U1.2","L1.1","D1.1"],"VBUCK":["L1.2","C2.1","R1.1"],"FB":["R1.2","R2.1","U1.4"],"GND":["U1.3","U1.5","D1.2","C1.2","C2.2","R2.2"]}
go('N2 buck, output VBUCK no rail name',buck,bn,{"rails":{"+12V":12},"loads":{"VBUCK":1}})
go('N2 rails.SW=5',buck,bn,{"rails":{"+12V":12,"SW":5},"loads":{"VBUCK":1}})
go('N2 rails.VBUCK=5',buck,bn,{"rails":{"+12V":12,"VBUCK":5},"loads":{"VBUCK":1}})
go('N3 LC filter +5V - L - VF, 10V cap',{"L1":("Device:L","10u"),"C1":"10u 10V","C2":"10u 16V","R1":"1k"},{"+5V":["L1.1","C2.1"],"VF":["L1.2","C1.1","R1.1"],"GND":["C1.2","C2.2","R1.2"]},{"rails":{"+5V":5},"loads":{"+5V":0}})
go('N4 J1 VIN, fuse, LDO, no value',{"J1":H,"F1":("Device:Fuse","1A"),"U1":("Regulator_Linear:AMS1117-3.3","AMS1117-3.3"),"C1":"10u 10V","C2":"10u 10V"},{"IN":["J1.1","F1.1"],"INF":["F1.2","U1.3","C1.1"],"GND":["J1.2","U1.1","C1.2","C2.2"],"+3V3":["U1.2","C2.1"]},{"rails":{"+3V3":3.3},"loads":{"+3V3":0.1}})
go('N4 same, rails.IN=5',{"J1":H,"F1":("Device:Fuse","1A"),"U1":("Regulator_Linear:AMS1117-3.3","AMS1117-3.3"),"C1":"10u 10V","C2":"10u 10V"},{"IN":["J1.1","F1.1"],"INF":["F1.2","U1.3","C1.1"],"GND":["J1.2","U1.1","C1.2","C2.2"],"+3V3":["U1.2","C2.1"]},{"rails":{"+3V3":3.3,"IN":5},"loads":{"+3V3":0.1}})
