from r6 import *
H=V.HEADER2
import r6
# own library header H1/X1: rename the library after writing
_s=V.schematic
def own(*a,**k):
    p=_s(*a,**k); t=Path(p).read_text(); Path(p).write_text(t.replace(H[0] if isinstance(H,tuple) else 'Connector','MyParts:HDR-1x2')); return p
print('HEADER2',H)
P={"C1":"100n 4V","R1":"10k","C2":"100n 16V"}
it={"rails":{"+3V3":3.3},"loads":{"+3V3":0}}
V.schematic=own
for r in("H1","X1","S1"):
  go('own-library header '+r+' (SENSE, 3V3)',{r:H,**P},{"SENSE":[r+".1","C1.1","R1.1"],"GND":["R1.2","C1.2","C2.2"],"+3V3":["C2.1",r+".2"]},it)
V.schematic=_s
for v,rail,pin in (("R-78E5.0-0.5",24,None),("R-7812-0.5",24,None),("OKI-78SR-5_1.5-W36-C",24,None)):
  go(v,{"U1":("Converter_DCDC:"+v if v!="OKI-78SR-5_1.5-W36-C" else "Converter_DCDC:"+v,v),"C1":"100n 2V","C2":"100n 100V"},{"+24V":["U1.1","C2.1"],"GND":["U1.2","C1.2","C2.2"],"VREG":["U1.3","C1.1"]},{"rails":{"+24V":24},"loads":{"VREG":0.1,"+24V":0}},board=False)
r12={"rails":{"+12V":12,"+3V3":3.3},"loads":{"+12V":0,"+3V3":0}}
go('LTC4365 gate cap 25V (real 12+8.4=20.4 V)',{"U1":("Power_Management:LTC4365TS8","LTC4365"),"C1":"10n 25V","C2":"100n 50V"},{"+12V":["U1.1","C2.1"],"GND":["U1.4","C1.2","C2.2"],"GATE":["U1.8","C1.1"]},r12)
go('LTC4359 gate cap 25V',{"U1":("Power_Management:LTC4359-MS8","LTC4359"),"C1":"10n 25V"},{"+12V":["U1.4"],"GND":["U1.6","C1.2"],"GATE":["U1.1","C1.1"]},r12,board=False)
go('LM5060 gate cap 25V',{"U1":("Power_Management:LM5060","LM5060"),"C1":"10n 25V"},{"+12V":["U1.2"],"GND":["U1.6","C1.2"],"GATE":["U1.10","C1.1"]},r12)
go('LP2985 bypass cap 10n 10V at VIN 12 (real 1.2 V)',{"U1":("Regulator_Linear:LP2985-3.3","LP2985-3.3"),"C1":"10n 10V"},{"+12V":["U1.1"],"GND":["U1.2","C1.2"],"+3V3":["U1.5"],"BYP":["U1.4","C1.1"]},r12)
mcu=("MCU_ST_STM32F1:STM32F103C8Tx","STM32F103C8T6")
pw={"+3V3":["U1.1","U1.9","U1.24","U1.36","U1.48","U2.20"],"GND":["U1.8","U1.23","U1.35","U1.47","C1.2","U2.3","U2.9","U2.18"],"+12V":["U2.13","U2.14","U2.24"],"STBY":["U1.10","U2.19","C1.1"]}
go('MCU -> TB6612 STBY, 100n 10V (real 3.3 V)',{"U1":mcu,"U2":("Driver_Motor:TB6612FNG","TB6612FNG"),"C1":"100n 10V"},pw,r12)
go('LM386 bypass 100n 10V at 12V supply',{"U1":("Amplifier_Audio:LM386","LM386"),"C1":"100n 10V"},{"+12V":["U1.6"],"GND":["U1.4","C1.2"],"BYP":["U1.7","C1.1"]},r12,board=False)
go('TXB0104 A side cap 10V? 3.3/12',{"U1":("Logic_LevelTranslator:TXB0104PW","TXB0104"),"C1":"10p 4V"},{"+3V3":["U1.1"],"+5V":["U1.14"],"GND":["U1.7","C1.2"],"A":["U1.2","C1.1"]},{"rails":{"+3V3":3.3,"+5V":5},"loads":{"+3V3":0,"+5V":0}},board=False)
# good boards: reset button RC, LED, buzzer, MCU
pw2={"+3V3":["U1.1","U1.9","U1.24","U1.36","U1.48","R1.1","C2.1"],"GND":["U1.8","U1.23","U1.35","U1.47","C1.2","SW1.2","D1.1","BZ1.2","C2.2"],"NRST":["U1.7","R1.2","C1.1","SW1.1"],"LED":["U1.10","R2.1"],"LA":["R2.2","D1.2"],"BZ":["U1.11","R3.1"],"BA":["R3.2","BZ1.1"]}
F="Resistor_SMD:R_0603_1608Metric"
go('MCU with reset, LED, buzzer via R',{"U1":mcu,"C1":"100n 16V","C2":"100n 16V","R1":("Device:R","10k",F),"R2":("Device:R","1k",F),"R3":("Device:R","1k",F),"SW1":("Switch:SW_Push","SW"),"D1":("Device:LED","RED"),"BZ1":("Device:Buzzer","BZ")},pw2,{"rails":{"+3V3":3.3},"loads":{"+3V3":0.05}})
# open drain pulled to 12
go('open drain pulled to 12, cap 16V',{"U1":("Power_Management:LTC4365TS8","x"),"R1":"10k","C1":"100n 6.3V"},{"+3V3":["U1.1"],"+12V":["R1.1"],"GND":["U1.4","C1.2"],"F":["U1.6","R1.2","C1.1"]},r12,board=False)
# inductor behind series resistor on a boost
go('TPS61220-type boost L snubber through R',{"U1":("Regulator_Switching:TPS61200DRC","TPS61200"),"L1":("Device:L","2u2"),"R1":"10","C1":"1n 10V"},{"+3V3":["L1.1","U1.5"],"SWN":["L1.2","U1.3","R1.1"],"SN":["R1.2","C1.1"],"GND":["C1.2"]},it,board=False)
