s=open('/a/scripts/r7.py').read().replace('/a/wt5','/a/wt8').replace('/a/wt6','/a/wt8'); exec(s[:s.index("de('port good'")].replace("replace('/a/wt8','/a/wt8')","replace('/a/wt8','/a/wt8')"))
P={"J1":a,"J2":a,"U1":mcu}
Nn={"DP":["J1.3","U1.33"],"DM":["J1.2","U1.32"],"D":["J2.2","J2.3"],"GND":["J1.4","U1.8","J2.4"],"+5V":["J1.1","J2.1"],"+3V3":["U1.1"]}
for v in("internal","charger"): de(f'device + charging port, {v}',P,Nn,{"rails":{"+5V":5,"+3V3":3.3},"usb":{"pullup":v}})
de('charger only, joined',{"J1":a},{"+5V":["J1.1"],"D":["J1.2","J1.3"],"GND":["J1.4"]},{"usb":{"pullup":"charger"}})
de('charger said, one data port',{"J1":a,"U1":mcu},{"DP":["J1.3","U1.33"],"DM":["J1.2","U1.32"],"GND":["J1.4","U1.8"]},{"usb":{"pullup":"charger"}})
