exec(open('/a/scripts/e1.py').read().split("# range used")[0])
def P2(cv,rng,n_=0): return ({**B,"J1":H,"F1":("Device:Fuse","1A"),"C1":cv,"R1":"10k"},pw(IN=["J1.1","F1.1"],S=["F1.2","C1.1","R1.1"],GND=["J1.2","C1.2","R1.2"]),{**it,"nets":{"IN":rng}})
go('fused IN 0..12, 16V cap (derated limit 8)',*P2("10u 16V",[0,12]))
go('direct IN 0..12, 16V cap',{**B,"J1":H,"C1":"10u 16V","R1":"10k"},pw(IN=["J1.1","C1.1","R1.1"],GND=["J1.2","C1.2","R1.2"]),{**it,"nets":{"IN":[0,12]}})
go('ferrite IN 0..12, 16V cap',{**B,"J1":H,"FB1":("Device:FerriteBead","600R"),"C1":"10u 16V","R1":"10k"},pw(IN=["J1.1","FB1.1"],S=["FB1.2","C1.1","R1.1"],GND=["J1.2","C1.2","R1.2"]),{**it,"nets":{"IN":[0,12]}})
go('N1b both ranges, 1k 0603',{**B,"J1":H,"R1":("Device:R","1k",F),"C1":"100n 16V"},pw(SENS=["J1.1","R1.1"],ADC=["R1.2","C1.1","U1.10"],GND=["J1.2","C1.2"]),{**it,"nets":{"SENS":[0,3.3],"ADC":[0,3.3]}})
go('N1c only SENS given',{**B,"J1":H,"R1":r100,"C1":"100n 16V"},pw(SENS=["J1.1","R1.1"],ADC=["R1.2","C1.1","U1.10"],GND=["J1.2","C1.2"]),{**it,"nets":{"SENS":[0,3.3]}})
go('N1d op-amp style: SENS computed end, divider into ADC given',{**B,"J1":H,"R1":("Device:R","47",F),"C1":"100n 16V"},pw(D=["J1.1","R1.1"],E=["R1.2","U1.10"],GND=["J1.2","C1.2"],**{"+3V3":["C1.1"]}),{**it,"nets":{"D":[0,3.3],"E":[0,3.3]}})
import time
t=time.time(); k=6
go('six ranged connector nets',{"J1":("Connector_Generic:Conn_01x08","IO"),**{f"R{i}":("Device:R","100",F) for i in range(1,k+1)}},{**{f"S{i}":[f"J1.{i}",f"R{i}.1"] for i in range(1,k+1)},"GND":["J1.8"]+[f"R{i}.2" for i in range(1,k+1)]},{"nets":{f"S{i}":[0,12] for i in range(1,k+1)}}); print('time',time.time()-t)
go('six ranged, behind 10R',{"J1":("Connector_Generic:Conn_01x08","IO"),**{f"R{i}":"10" for i in range(1,k+1)},**{f"C{i}":"1u 4V" for i in range(1,k+1)}},{**{f"S{i}":[f"J1.{i}",f"R{i}.1"] for i in range(1,k+1)},**{f"T{i}":[f"C{i}.1",f"R{i}.2"] for i in range(1,k+1)},"GND":["J1.8"]+[f"C{i}.2" for i in range(1,k+1)]},{"nets":{f"S{i}":[0,12] for i in range(1,k+1)}})
