import sys, json, shutil
from pathlib import Path
sys.path[:0]=['/repo','/w']
import val as V
from kicad_mcp import design_check as D, stress as ST, check_voltages as CV, signals as SG, circuit_props as CP
v=sys.argv[1]
def fold(n):
    d=Path('/tmp/p7')/n; shutil.rmtree(d,ignore_errors=True); d.mkdir(parents=True); return d
def dnp(sch,ref):
    t=Path(sch).read_text(); i=t.index(f'"Reference" "{ref}"'); j=t.rfind('(dnp no)',0,i); assert j>0
    Path(sch).write_text(t[:j]+'(dnp yes)'+t[j+8:])
# supply select: only one of two 0-ohm links fitted. IC runs from 3V3, R2 (5 V) not fitted
s=V.schematic(fold('sel'),{'R1':'0','R2':'0','C1':'10u 6.3V','C2':'10u 6.3V','R3':'100','J1':('Connector_Generic:Conn_01x03','IN','Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical')},
 {'+3V3':['R1.1','J1.1'],'+12V':['R2.1','J1.2'],'GND':['J1.3','C1.2','C2.2','R3.2'],'VSEL':['R1.2','R2.2','C1.1','C2.1','R3.1']})
dnp(s,'R2')
it={'loads':{'+3V3':0.05,'+12V':0}}
def j(x): return json.dumps(x,default=str)[:1600]
x=CV.check_voltages(s); print(v,'cv',j({k:x.get(k) for k in('status','passed','nets','violations','unknown')}))
r=ST.check_stress(s,it); print(v,'stress',r.get('status',r['passed']),[(f['check'],f['part'],f['value'],f['limit'],f['ok']) for f in r['findings']],[(q['check'],q['part'],q['why'][:100]) for q in r['needs']])
# unfitted I2C pull-ups
s=V.schematic(fold('i2c'),{'U1':('Memory_EEPROM:24LC02','24LC02'),'R1':'4k7','R2':'4k7','J1':('Connector_Generic:Conn_01x04','IN','')},
 {'+3V3':['U1.8','J1.1','R1.1','R2.1'],'GND':['U1.4','U1.1','U1.2','U1.3','U1.7','J1.2'],'SDA':['U1.5','R1.2','J1.3'],'SCL':['U1.6','R2.2','J1.4']})
for q in (0,1):
    if q: dnp(s,'R1'); dnp(s,'R2')
    a=D.check_design(s,{}); b=SG.check_signals(s,{}); print(v,'dnp pullups' if q else 'fitted',j(a.get('needs')),'| signals',b.get('status',b['passed']),j(b['warnings']))
