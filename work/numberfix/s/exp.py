import sys,tempfile
from pathlib import Path
import _validation as V
from kicad_mcp import simulate as SIM, check_voltages as CV
from kicad_mcp.app import cli
w=Path(tempfile.mkdtemp())
vals=["1M","10 k","100 nF","10µF","10μF","1,5k","1.5k","3,300u","3,3u","0,100u","1,000","4k7","4K7","4k02","4R7","R47","0R47","47R","0","0R","10k 1%","100n 16V","10kΩ","2.2MΩ","10 kΩ","10m","1Meg","1meg","10E","4E7","10F","1F","100F","1f","1mF","100","1 000","10 0603","10ohm","10 ohm","10 Ohms","10kohm","22uF 25V X5R","1e3","1e-7","10K","1G","100nf","4n7","4u7","4µ7","DNP","","1M 5%","2,2","10MF","1k 5","10 5"]
parts={}
for i,v in enumerate(vals): parts[f"R{i+1}"]=("Device:R",v)
nets={}
for i in range(len(vals)): nets.setdefault("GND",[]).append(f"R{i+1}.2"); nets.setdefault("+5V",[]).append(f"R{i+1}.1")
sch=V.schematic(w/'a',parts,nets)
o=w/'o.cir'; cli("sch","export","netlist","--format","spice","-o",str(o),sch)
L={l.split()[0]:l for l in o.read_text().splitlines() if l.strip()}
for i,v in enumerate(vals): print(repr(v),'->',L.get(f"R{i+1}"))
P={"C1":"10F","C2":"1F","C3":"1mF","L1":"10uH 2A","L2":"10 uH","F1":"500mA","FB1":"600R","D1":("Device:D_Schottky","SS34"),"D2":("Device:D_Zener","5V1"),"D3":("Device:D_Zener","BZT52C5V1"),"D4":("Device:LED","PWR"),"D5":("Diode:1N4148","1N4148"),"D6":("Device:D","1N4007"),"Q1":("Transistor_FET:2N7002","2N7002"),"Q2":("Device:Q_NPN","MMBT3904"),"U1":("Regulator_Linear:AMS1117-3.3","AMS1117-3.3"),"SW1":("Switch:SW_Push","SW"),"Y1":("Device:Crystal","8M"),"TP1":("Connector:TestPoint","TP"),"RV1":("Device:R_Potentiometer","10k"),"JP1":("Jumper:SolderJumper_2_Open","J"),"LED1":("Device:LED","red"),"RN1":("Device:R_Pack04","10k"),"U2":("Power_Protection:USBLC6-2SC6","USBLC6-2SC6"),"D7":("Diode:SS34","SS34"),"D8":("Diode:BZT52Bxx","BZT52B5V1")}
sch=V.schematic(w/'b',P,{"A":[r+".1" for r in P],"B":[r+".2" for r in P if r!="TP1"]})
cli("sch","export","netlist","--format","spice","-o",str(o),sch); print(o.read_text())
d=w/'n';d.mkdir();pp,k=CV._kicad_netlist(sch,d)
for r in ("Q1","Q2","U1","U2","SW1","D2"): print(r,pp[r]["lib"],{a:(b["name"],b["type"]) for a,b in pp[r]["pins"].items()})
from kicad_mcp import schematic as SC
import re
t=Path(sch).read_text(); 
for ref in ("F1","R9"): pass
t2=re.sub(r'\(dnp no\)','(dnp yes)',t); Path(sch).write_text(t2); cli("sch","export","netlist","--format","spice","-o",str(o),sch); print("DNP all:",o.read_text())
t2=re.sub(r'\(exclude_from_sim no\)','(exclude_from_sim yes)',t); Path(sch).write_text(t2); cli("sch","export","netlist","--format","spice","-o",str(o),sch); print("EXCL all:",o.read_text())
