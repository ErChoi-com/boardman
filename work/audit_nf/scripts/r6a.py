from r6 import *
H=V.HEADER2
def pins(sym):
    pass
# connectors
J={"SENSE":["J1.1","C1.1","R1.1"],"GND":["J1.2","C1.2","R1.2","C2.2"],"+3V3":["C2.1"]}
P={"J1":H,"C1":"100n 4V","R1":"10k","C2":"100n 16V"}
it={"rails":{"+3V3":3.3},"loads":{"+3V3":0}}
def ren(new): return ({(new if k=="J1" else k):v for k,v in P.items()},{k:[x.replace("J1.",new+".") for x in v] for k,v in J.items()})
for r in ("H1","X1","TB1","K1"):
    a,b=ren(r); go('header called '+r,a,b,it)
a,b=ren("H1"); go('header H1 excluded',a,b,it,{"H1":X})
Q={"J1":H,"R3":"1k","C1":"100n 4V","R1":"10k","C2":"100n 16V"}
N={"IN":["J1.1","R3.1"],"SENSE":["R3.2","C1.1","R1.1"],"GND":["J1.2","C1.2","R1.2","C2.2"],"+3V3":["C2.1"]}
go('behind series R',Q,N,it)
go('behind series R, range given to connector net IN 0..12',Q,N,{**it,"nets":{"IN":[0,12]}})
go('behind series R, IN 0..12, connector excluded',Q,N,{**it,"nets":{"IN":[0,12]}},{"J1":X})
go('range on connector net, resistor 0603 100R (1.44W)',{"J1":H,"R1":("Device:R","100","Resistor_SMD:R_0603_1608Metric"),"C2":"100n 16V"},{"SENSE":["J1.1","R1.1"],"GND":["J1.2","R1.2","C2.2"],"+3V3":["C2.1"]},{**it,"nets":{"SENSE":[0,12]}})
# value suggestion
go('R-78E5.0-0.5 output',{"U1":("Regulator_Switching:R-78E5.0-0.5","R-78E5.0-0.5"),"C1":"100n 2V","C2":"100n 50V"},{"+12V":["U1.1","C2.1"],"GND":["U1.2","C1.2","C2.2"],"VREG":["U1.3","C1.1"]},{"rails":{"+12V":12}})
