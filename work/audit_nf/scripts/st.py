import sys,tempfile,re
from pathlib import Path
sys.path[:0]=['/a/wt3','/a/wt3/tests']
import _validation as V
from kicad_mcp.stress import check_stress
W=Path(tempfile.mkdtemp())
for i,(name,lib,val,desc,fp) in enumerate((('tant in Description','Device:C_Polarized','10u 16V','Tantalum capacitor 10uF 16V 1206',''),('tant fp, own library name','Device:C','10u 16V','','MyLib:CP_EIA-3216-18_Kemet-A'),('ceramic, maker library','Device:C','10u 16V','','Samsung_Elec:CL10'),('control','Device:C_Polarized','10u 16V tantalum','',''))):
    s=V.schematic(W/str(i),{"C1":(lib,val,fp),"R1":"10k"},{"+12V":["C1.1","R1.1"],"GND":["C1.2","R1.2"]})
    if desc:
        t=Path(s).read_text(); a=t.index('(property "Reference" "C1"'); b=t.index('(property "Description" "',a); t=t[:b]+re.sub(r'"Description" "[^"]*"','"Description" "%s"'%desc,t[b:],count=1); Path(s).write_text(t)
    r=check_stress(s); print(name,r['passed'],[(f['check'],f['value'],f['limit'],f['ok'],f['formula'][-30:]) for f in r['findings'] if f['part']=='C1'])
