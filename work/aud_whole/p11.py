import sys
v=sys.argv[1]
src=open('/w/p6.py').read().split("sh('shunt'")[0]; exec(src)
# only diode_forward can object: 10 mA drawn, 5 mA allowed by the intent, resistor within its rating
P={'R1':('Device:R','330','Resistor_SMD:R_1206_3216Metric'),'D1':('Device:LED','RED'),'J1':V.HEADER2}
try:
  for n,f in (('nofuse',0),('fuse',1),('bead',2)):
    p=dict(P); nets={'+5V':['J1.1','R1.1'],'A':['R1.2','D1.2'],'GND':['D1.1','J1.2']}
    if f:
        p['F1']=('Device:Fuse','1A') if f==1 else ('Device:FerriteBead','600R')
        nets={'+5V':['J1.1','F1.1'],'VF':['F1.2','R1.1'],'A':['R1.2','D1.2'],'GND':['D1.1','J1.2']}
    s=sh(n,p,nets,{'loads':{'+5V':0.03},'parts':{'D1':{'if_max':'5mA'}}})
    print(v,n,'cv currents',CV.check_voltages(s).get('currents'),flush=True)
except Exception as e: print(v,repr(e)[:400])
