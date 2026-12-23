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
go('good divider',RR,div,expect=E)
FET=("Transistor_FET:2N7002","2N7002")
go('fet on OUT, gate pulled, dnp',{**RR,"Q1":FET},d(OUT=["Q1.3"],GND=["Q1.2"],**{"+5V":["Q1.1"]}),{"Q1":D},expect=E)
go('fet excluded from sim on OUT',{**RR,"Q1":FET},d(OUT=["Q1.3"],GND=["Q1.2"],**{"+5V":["Q1.1"]}),{"Q1":X},expect=E)
go('resistor excluded from sim (R3 1k OUT-GND)',{**RR,"R3":"1k"},d(OUT=["R3.1"],GND=["R3.2"]),{"R3":X},expect=E)
go('connector excluded from sim on OUT, no expect',{**RR,"J1":V.HEADER2,"C1":"100n 16V"},d(OUT=["J1.1","C1.1"],GND=["J1.2","C1.2"]),{"J1":X})
go('connector normal on OUT, no expect',{**RR,"J1":V.HEADER2,"C1":"100n 16V"},d(OUT=["J1.1","C1.1"],GND=["J1.2","C1.2"]))
go('unreadable R2',{"R1":"10k","R2":"TBD"},div,expect=E)
go('R2 1M vs SPICE',{"R1":"1M","R2":"1M"},div,expect=E)
go('R comma/tol',{"R1":"1,5k 1%","R2":"1k5 ±1%"},div,expect=E)
go('R 1,000',{"R1":"1,000","R2":"1k"},div,expect=E)
go('fuse dnp',{**RR,"F1":"500mA"},{"+5V":["F1.1"],"V":["F1.2","R1.1"],"OUT":["R1.2","R2.1"],"GND":["R2.2"]},{"F1":D},expect=E)
go('fuse ok',{**RR,"F1":"500mA"},{"+5V":["F1.1"],"V":["F1.2","R1.1"],"OUT":["R1.2","R2.1"],"GND":["R2.2"]},expect=E)
go('fuse excluded',{**RR,"F1":"500mA"},{"+5V":["F1.1"],"V":["F1.2","R1.1"],"OUT":["R1.2","R2.1"],"GND":["R2.2"]},{"F1":X},expect=E)
go('ferrite dnp',{**RR,"FB1":"600R"},{"+5V":["FB1.1"],"V":["FB1.2","R1.1"],"OUT":["R1.2","R2.1"],"GND":["R2.2"]},{"FB1":D},expect=E)
go('ferrite as L1 value 600R@100MHz',{**RR,"L1":"600R@100MHz"},{"+5V":["L1.1"],"V":["L1.2","R1.1"],"OUT":["R1.2","R2.1"],"GND":["R2.2"]},expect=E)
go('dnp cap over rating',{**RR,"C1":"100n 4V"},{**div,"+5V":["R1.1","C1.1"],"GND":["R2.2","C1.2"]},{"C1":D})
go('fitted cap over rating',{**RR,"C1":"100n 4V"},{**div,"+5V":["R1.1","C1.1"],"GND":["R2.2","C1.2"]})
go('dnp chip',{**RR,"U1":("Sensor:BME280","BME280")},d(OUT=["U1.3"],GND=["U1.1","U1.7"],**{"+5V":["U1.8","U1.6"]}),{"U1":D},expect=E)
go('zener clamp on OUT',{**RR,"D1":("Device:D_Zener","BZX84C2V4")},d(OUT=["D1.1"],GND=["D1.2"]),expect=E)
go('opamp output through R to OUT',{**RR,"R3":"1k","U1":("Amplifier_Operational:MCP6001-OT","MCP6001")},d(OUT=["R3.1"],GND=["U1.2"],A=["R3.2","U1.1"],**{"+5V":["U1.5"]}),expect=E)
go('chip input pin (bidirectional GPIO)',{**RR,"U1":("MCU_ST_STM32F1:STM32F103C8Tx","STM32")},d(OUT=["U1.10"],GND=["U1.8"]),expect=E)
go('relay/switch SW on OUT',{**RR,"SW1":("Switch:SW_Push","SW")},d(OUT=["SW1.1"],GND=["SW1.2"]),expect=E)
go('jumper solder JP',{**RR,"JP1":("Jumper:SolderJumper_2_Bridged","JP")},d(OUT=["JP1.1"],GND=["JP1.2"]),expect=E)
go('pot RV1',{**RR,"RV1":("Device:R_Potentiometer","10k")},d(OUT=["RV1.2"],GND=["RV1.3"],**{"+5V":["RV1.1"]}),expect=E)
go('thermistor TH1',{**RR,"TH1":("Device:Thermistor_NTC","10k")},d(OUT=["TH1.1"],GND=["TH1.2"]),expect=E)
go('inductor to rail',{**RR,"L1":"10uH"},{"+5V":["L1.1"],"V":["L1.2","R1.1"],"OUT":["R1.2","R2.1"],"GND":["R2.2"]},expect=E)
go('BSS138 pmos with GND?',{**RR,"D1":"red","R3":"330"},d(**{"+5V":["R3.1"]},K=["D1.1"],GND=["D1.2"]) if 0 else d(**{"+5V":["R3.1"]},A=["R3.2","D1.2"],GND=["D1.1"]),expect=E)
go('LDO no model, 3V3 net label',{"U1":("Regulator_Linear:AMS1117-3.3","AMS1117"),"R1":"10k","R2":"10k"},{"+5V":["U1.3"],"GND":["U1.1","R2.2"],"VREG":["U1.2","R1.1"],"OUT":["R1.2","R2.1"]},expect={"OUT":[1.6,1.7]})
print('--- elements')
for ls in (["M1 d g s mymos",".model mymos VDMOS(Rg=3)"],["M1 d g s b mymos",".model mymos NMOS"],["M1 d g s b mymos W=1u L=1u"],["M1 d g s mymos m=2"],["M1 d g s mymos off"],["M1 d g s mymos area = 2"],["M1 d g s mymos",".MODEL MYMOS VDMOS"],["M1 d g s b nm W = 1u L = 2u"],["M1 d g mymos b mymos",".model mymos NMOS"],["M1 d g s mymos IC=1,2"],["M1 d g s mymos IC=1, 2"],["M1 d g s mymos 2"],["M1 d g s b",".subckt x"],["M1 d g s mymos",".model mymos","+ VDMOS"]):
    print(ls,_elements(ls))
