s=open('/a/scripts/r7.py').read().replace("'/a/wt5'","'/a/wt4'"); exec(s[:s.index("de('port good'")])
P={"J1":a,"U1":mcu,"U2":("Power_Protection:USBLC6-2SC6","USBLC6-2SC6")}
def N(x,y): return {"DP":["J1.3","U2.1"],"DM":["J1.2","U2.3"],"P":["U2.6",x],"M":["U2.4",y],"GND":["J1.4","U1.8","U2.2"],"+5V":["J1.1","U2.5"]}
de('through USBLC6, right',P,N("U1.33","U1.32"),h)
de('through USBLC6, swapped',P,N("U1.32","U1.33"),h)
