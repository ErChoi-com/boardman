import sys; sys.path.insert(0,"/n/snap/old")
import sys,tempfile; sys.path.insert(0,"/n/snap/old/tests")
from pathlib import Path
from kicad_mcp import netlist_design as ND, stress, check_voltages as CV
t = ("U1 Comparator:LM393 LM393 SOIC8\nU2 Reference_Voltage:TL432DBZ CJ431 SOT23\n"
 "R1 R 2.7k 0603\nR2 R 3.3k 0603\nR3 R 1k 0603\nC1 C \"10n 50V\" 0603\n"
 "+12V: U1.V+ R1.1 R3.1\nGND: U1.V- U2.A C1.2\nREF: R1.2 U2.REF U2.K U1.3 U1.5\n"
 "OUT: U1.1 R2.1\nFB: U1.2 U1.6 C1.1\n+5V: R2.2 R3.2\nNC: U1.7\n")
sch=ND.design_from_netlist(str(Path(tempfile.mkdtemp())/"d"),"d",t,pcb=False)["sch"]
R=lambda v:{"min":v*.95,"nom":v,"max":v*1.05}
o=CV.check_voltages(sch); print({k:o[k] for k in("nets","unknown","currents")})
r=stress.check_stress(sch,{"rails":{"+12V":R(12),"+5V":R(5)},"sources":["+12V"],"loads":{"+5V":.01,"+12V":0}})
print([f for f in r["findings"] if "R1" in str(f)]); print(r["needs"])
