s=open('/a/scripts/r7.py').read().replace('/a/wt5','/a/wt7'); exec(s[:s.index("de('port good'")])
P={"J1":a,"J2":a,"U1":mcu}
Nn={"DP":["J1.3","U1.33"],"DM":["J1.2","U1.32"],"D":["J2.2","J2.3"],"GND":["J1.4","U1.8","J2.4"],"+5V":["J1.1","J2.1"],"+3V3":["U1.1"]}
for v in("internal","charger","device",None): de(f'device port J1 without pull-up + charging port J2, usb.pullup {v}',P,Nn,{"rails":{"+5V":5,"+3V3":3.3},**({"usb":{"pullup":v}} if v else {})})
