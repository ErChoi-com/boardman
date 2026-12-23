import json,re,sys
nl=re.search(r"nl='''(.*?)'''",open('/tmp/claude-0/s/507577342354/scratchpad/partner/bin/nl.py').read(),re.S).group(1)
def r(a,b,n=nl):
    assert a in n,a; return n.replace(a,b)
F={
'cc51k':r('R1 R 5.1k','R1 R 51k'),
'i2cswap':r('U3.SCL R4.2','U3.SDA R4.2').replace('U1.PB7 U3.SDA','U1.PB7 U3.SCL'),
'ledrev':r('D1.K SW1.2','D1.A SW1.2').replace('LED_A: R6.2 D1.A','LED_A: R6.2 D1.K'),
'usbswap':r('D2.6 U1.PA12','D2.6 U1.PA11').replace('D2.4 U1.PA11','D2.4 U1.PA12'),
'en_gnd':r('U2.VIN U2.EN','U2.VIN').replace('GND: ','GND: U2.EN '),
'sens5v':r('U3.VDD U3.6 C8.1 ','').replace('VBUS: ','VBUS: U3.VDD U3.6 C8.1 '),
'ccshared':r('CC1: J1.CC1 R1.1\nCC2: J1.CC2 R2.1','CC1: J1.CC1 J1.CC2 R1.1 R2.1'),
'boot_hi':r('C7.2 R3.2','C7.2').replace('+3V3: ','+3V3: R3.2 '),
'swdswap':r('U1.PA13 J2.2','U1.PA14 J2.2').replace('U1.PA14 J2.4','U1.PA13 J2.4'),
'vdda_open':r('U1.VDDA ','').replace('NC: ','NC: U1.VDDA '),
}
q=[]
for k,n in F.items():
    q+=[{"tool":"design_from_netlist","args":{"directory":"/work/pl_"+k,"name":"x","netlist":n,"pcb":False}},
        {"tool":"check","args":{"board":{"path":"/work/pl_"+k,"skip":["drawing","pcb","copper","analog"]}}}]
json.dump(q,open('/tmp/claude-0/s/507577342354/scratchpad/partner/bin/plant.json','w'))
