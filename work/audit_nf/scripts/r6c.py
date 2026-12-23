from r6 import *
H=V.HEADER2; F="Resistor_SMD:R_0603_1608Metric"
it={"rails":{"+3V3":3.3},"loads":{"+3V3":0}}
r12={"rails":{"+12V":12},"loads":{"+12V":0}}
_s=V.schematic
def own(*a,**k):
    p=_s(*a,**k); t=Path(p).read_text(); Path(p).write_text(t.replace('Connector_Generic:Conn_01x02','MyParts:HDR2').replace('"Conn_01x02_','"HDR2_')); return p
V.schematic=own
for r in("H1","X1","S1","CON1"):
  go('own-library header '+r+' (SENSE, 3V3)',{r:H,"C1":"100n 7V","R1":"10k"},{"SENSE":[r+".1","C1.1","R1.1"],"GND":["R1.2","C1.2"],"+3V3":[r+".2"]},it)
V.schematic=_s
go('LTC4365 gate cap 25V (real 20.4 V)',{"U1":("Power_Management:LTC4365TS8","LTC4365"),"C1":"10n 25V","C2":"100n 50V"},{"+12V":["U1.1","C2.1"],"GND":["U1.4","C1.2","C2.2"],"GATE":["U1.8","C1.1"]},r12)
go('LTC4359 gate cap 25V',{"U1":("Power_Management:LTC4359-MS8","LTC4359"),"C1":"10n 25V"},{"+12V":["U1.4"],"GND":["U1.6","C1.2"],"GATE":["U1.1","C1.1"]},r12,board=False)
go('LM5060 gate cap 25V',{"U1":("Power_Management:LM5060","LM5060"),"C1":"10n 25V"},{"+12V":["U1.2"],"GND":["U1.6","C1.2"],"GATE":["U1.10","C1.1"]},r12)
go('LM386 bypass 100n 10V at 12V supply',{"U1":("Amplifier_Audio:LM386","LM386"),"C1":"100n 10V"},{"+12V":["U1.6"],"GND":["U1.4","C1.2"],"BYP":["U1.7","C1.1"]},r12,board=False)
go('boost to 12 V, cap 6.3 V on the switch node',{"U1":("Regulator_Switching:TPS61200DRC","TPS61200"),"L1":("Device:L","2u2"),"C1":"1n 10V","C2":"10u 10V"},{"+3V3":["L1.1","U1.5","C2.1"],"SWN":["L1.2","U1.3","C1.1"],"GND":["C1.2","C2.2"]},it)
go('connector net with range, 100R 0603, no footprint issue',{"J1":H,"R1":("Device:R","100",F),"C2":"100n 16V"},{"SENSE":["J1.1","R1.1"],"GND":["J1.2","R1.2","C2.2"],"+3V3":["C2.1"]},{**it,"nets":{"SENSE":[0,12]}},{"J1":X})
go('same, rails.SENSE=12',{"J1":H,"R1":("Device:R","100",F),"C2":"100n 16V"},{"SENSE":["J1.1","R1.1"],"GND":["J1.2","R1.2","C2.2"],"+3V3":["C2.1"]},{"rails":{"+3V3":3.3,"SENSE":12},"loads":{"+3V3":0,"SENSE":0}})
go('connector net range, C behind fuse',{"J1":H,"F1":("Device:Fuse","1A"),"C1":"100n 4V","R1":"10k"},{"IN":["J1.1","F1.1"],"S":["F1.2","C1.1","R1.1"],"GND":["J1.2","C1.2","R1.2"]},{"nets":{"IN":[0,12]}})
go('only U1 pins drive, connector power J only',{"J1":H,"C1":"100n 16V","R1":("Device:R","10k",F)},{"+3V3":["J1.1","C1.1","R1.1"],"GND":["J1.2","C1.2"],"N":["R1.2"]},it)
