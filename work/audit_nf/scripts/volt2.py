import sys,tempfile
from pathlib import Path
sys.path[:0]=['/a/wt','/a/wt/tests']
import _validation as V
from kicad_mcp.check_voltages import check_voltages, _elements
W=Path(tempfile.mkdtemp()); n=[0]
def go(name,parts,nets,edit=None,**k):
    n[0]+=1
    try:
        sch=V.schematic(W/str(n[0]),parts,nets)
        if edit:
            t=Path(sch).read_text()
            for ref,(old,new) in edit.items():
                i=t.index('(property "Reference" "%s"'%ref); j=t.rindex(old,0,i); t=t[:j]+new+t[j+len(old):]
            Path(sch).write_text(t)
        r=check_voltages(sch,**k)
    except Exception as e: print('##',name,'EXC',type(e).__name__,str(e)[:300],flush=True);return
    print('##',name,'| passed',r['passed'],r['status'],'|',r['nets'],'\n     unknown',{a:b[:90] for a,b in r['unknown'].items()},'\n     viol',r['violations'],'warn',[str(w)[:160] for w in r['warnings']],'skipped',r['skipped'],'cur',r['currents'],flush=True)
D=('(dnp no)','(dnp yes)'); X=('(exclude_from_sim no)','(exclude_from_sim yes)')
div={"+5V":["R1.1"],"OUT":["R1.2","R2.1"],"GND":["R2.2"]}
def d(**x): return {k:v+x.get(k,[]) for k,v in div.items()}|{k:v for k,v in x.items() if k not in div}
RR={"R1":"10k","R2":"10k"}; E={"OUT":[2.4,2.6]}
J={"J1":V.HEADER2}
go('4 V cap on a net fed by a connector, 16 V cap on +5V',{**RR,**J,"C1":"100n 4V","C2":"100n 16V"},{"+5V":["R1.1","C2.1"],"OUT":["R1.2","R2.1"],"VIN":["J1.1","C1.1"],"GND":["R2.2","J1.2","C1.2","C2.2"]})
go('same, connector excluded from sim, VIN through R3 to GND',{**J,"C1":"100n 4V","R3":"10k"},{"+5V":["R3.1"],"VIN":["J1.1","C1.1","R3.2"],"GND":["J1.2","C1.2"]},{"J1":X})
go('4 V cap on LDO out',{"U1":("Regulator_Linear:AMS1117-3.3","AMS1117"),"C1":"100n 2V","C2":"100n 16V"},{"+5V":["U1.3","C2.1"],"GND":["U1.1","C1.2","C2.2"],"VREG":["U1.2","C1.1"]})
go('1N5822 on Device:D',{"D1":("Device:D","1N5822"),"R1":"1k"},{"+5V":["D1.2"],"OUT":["D1.1","R1.1"],"GND":["R1.2"]},expect={"OUT":[4.2,4.4]})
go('unreadable cap/ind',{"L1":"10k","R1":"1k"},{"+5V":["L1.1"],"OUT":["L1.2","R1.1"],"GND":["R1.2"]},expect={"OUT":[4.9,5.1]})
go('R with 0 and 1/4W',{"R1":"0","R2":"1/4W"},{"+5V":["R1.1"],"OUT":["R1.2","R2.1"],"GND":["R2.2"]},expect={"OUT":[4.9,5.1]})
