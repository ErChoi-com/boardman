import sys, json, shutil
from pathlib import Path
sys.path[:0]=['/repo','/w']
import val as V
from kicad_mcp import design_check as D, stress as ST, check_voltages as CV
v=sys.argv[1]
def fold(n):
    d=Path('/tmp/p6')/n; shutil.rmtree(d,ignore_errors=True); d.mkdir(parents=True); return d
def sh(n,parts,nets,it):
    s=V.schematic(fold(n),parts,nets)
    try: r=ST.check_stress(s,it); print(v,n,r.get('status',r['passed']),[(f['check'],f['part'],f['value'],f['limit'],f['ok']) for f in r['findings']],[(x['check'],x['part'],x['why'][:90]) for x in r['needs']],r.get('dc_currents',{}).get('checks'),flush=True)
    except Exception as e: print(v,n,repr(e)[:300],flush=True)
    return s
sh('shunt',{'R1':'0.0001','R2':'1','J1':V.HEADER2},{'+48V':['R1.1','J1.1'],'A':['R1.2','R2.1'],'GND':['R2.2','J1.2']},{'loads':{'+48V':50}})
sh('shunt2',{'R1':'1m','R2':'1M','R3':'1k','J1':V.HEADER2},{'+48V':['R1.1','J1.1'],'A':['R1.2','R2.1','R3.1'],'GND':['R2.2','J1.2','R3.2']},{'loads':{'+48V':1}})
# series diode with a table rating behind a fuse
s=sh('diode',{'F1':('Device:Fuse','1A'),'D1':('Diode:1N4148W','1N4148W'),'R1':'10','J1':V.HEADER2},{'+5V':['F1.1','J1.1'],'VF':['F1.2','D1.2'],'VD':['D1.1','R1.1'],'GND':['R1.2','J1.2']},{'loads':{'+5V':0.4},'parts':{'D1':{'if_avg':'150mA','vrrm':75}}})
r=D.check_board(s,{'loads':{'+5V':0.4},'parts':{'D1':{'if_avg':'150mA','vrrm':75}}}); print(v,'cb',r['passed'],r.get('status'),{k:x for k,x in r['sections']['stress'].items() if k!='power'},r['failures'])
print(CV.check_voltages(s))
