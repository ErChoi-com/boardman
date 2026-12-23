s=open('/a/scripts/r7.py').read().replace('/a/wt5','/a/wt7'); exec(s[:s.index("de('port good'")])
P={"J1":a,"U1":mcu,"U2":("Power_Protection:USBLC6-2SC6","USBLC6-2SC6")}
def N(x,y): return {"DP":["J1.3","U2.1"],"DM":["J1.2","U2.3"],"P":["U2.6",x],"M":["U2.4",y],"GND":["J1.4","U1.8","U2.2"],"+5V":["J1.1","U2.5"]}
ch={"usb":{"pullup":"charger"}}
de('1 through USBLC6 right',P,N("U1.33","U1.32"),h)
de('1 through USBLC6 swapped',P,N("U1.32","U1.33"),h)
x=N("U1.33","U1.32"); x["M"]=["U2.6"]; x["P"]=["U2.4","U1.33"]
de('1 swapped at the ESD part itself: D+ in 1, chip D+ on 4',{**P},{"DP":["J1.3","U2.1"],"DM":["J1.2","U2.3"],"P":["U2.4","U1.33"],"M":["U2.6","U1.32"],"GND":["J1.4","U1.8","U2.2"],"+5V":["J1.1","U2.5"]},h)
PR={**P,"R1":"22","R2":"22"}
de('1 USBLC6 then 22R, right',PR,{"DP":["J1.3","U2.1"],"DM":["J1.2","U2.3"],"P":["U2.6","R1.1"],"M":["U2.4","R2.1"],"PP":["R1.2","U1.33"],"MM":["R2.2","U1.32"],"GND":["J1.4","U1.8","U2.2"],"+5V":["J1.1","U2.5"]},h)
de('1 USBLC6 then 22R, swapped',PR,{"DP":["J1.3","U2.1"],"DM":["J1.2","U2.3"],"P":["U2.6","R1.1"],"M":["U2.4","R2.1"],"PP":["R1.2","U1.32"],"MM":["R2.2","U1.33"],"GND":["J1.4","U1.8","U2.2"],"+5V":["J1.1","U2.5"]},h)
J={"+5V":["J1.1"],"D":["J1.2","J1.3"],"GND":["J1.4"]}
de('2 joined, nothing said',{"J1":a},J); de('2 joined, charger',{"J1":a},J,ch); de('2 joined, host said',{"J1":a},J,h); de('2 joined, internal said',{"J1":a},J,{"usb":{"pullup":"internal"}})
de('3 200R charger',{"J1":a,"R1":"200"},{"+5V":["J1.1"],"P":["J1.3","R1.1"],"M":["J1.2","R1.2"],"GND":["J1.4"]},ch)
de('4 charger said, data port to chip, no pull-up',{"J1":a,"U1":mcu},{"DP":["J1.3","U1.33"],"DM":["J1.2","U1.32"],"GND":["J1.4","U1.8"]},ch)
de('4 charger said, only D+ wired',{"J1":a,"R1":"10k"},{"DP":["J1.3","R1.1"],"GND":["J1.4","R1.2"]},ch)
S3={"rails":{"+3V3":3.3}}
B={"J1":a,"U1":mcu,"R1":"22","R2":"22","R3":"1.5k"}
def bp(r,rail="+3V3"): return ({**B,"R3":r},{"DP":["J1.3","R1.1"],"DM":["J1.2","R2.1"],"PP":["R1.2","U1.33","R3.1"],"MM":["R2.2","U1.32"],rail:["R3.2"],"GND":["J1.4","U1.8"]})
for r,rail in(("1.5k","+3V3"),("1.8k","+3V3"),("1.5k","+5V")): de(f'5 pull-up {r} {rail} behind 22R',*bp(r,rail),{"rails":{rail:5 if '5' in rail[1] else 3.3}})
de('6 BluePill-type: 1.5k to a GPIO',{**B},{"DP":["J1.3","R1.1"],"DM":["J1.2","R2.1"],"PP":["R1.2","U1.33","R3.1"],"MM":["R2.2","U1.32"],"DISC":["R3.2","U1.46"],"GND":["J1.4","U1.8"]},{"usb":{"pullup":"internal"}})
de('6 PRTR5V0U2X beside',{"J1":a,"U1":mcu,"U2":("Power_Protection:PRTR5V0U2X","PRTR5V0U2X")},{"DP":["J1.3","U1.33","U2.2"],"DM":["J1.2","U1.32","U2.3"],"GND":["J1.4","U1.8","U2.1"],"+5V":["J1.1","U2.4"]},h)
import re as _r
t=open('/usr/share/kicad/symbols/Power_Protection.kicad_sym').read()
from collections import Counter
for m in _r.split(r'\n\t\(symbol "',t)[1:]:
    pins=_r.findall(r'\(pin (\w+) \w+.*?\(name "([^"]*)".*?\(number "([^"]*)"',m,_r.S)
    d={k:[p for ty,q,p in pins if q==k] for k,v in Counter(q for ty,q,p in pins if ty not in('power_in','no_connect')).items() if v>1 and _r.search(r'\d|D[+-]|D[PMN]',k)}
    if d: print(m.split('"')[0],d)
