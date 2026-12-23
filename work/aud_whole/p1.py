import sys, json, shutil, re
from pathlib import Path
sys.path[:0]=['/repo','/w']
import val as V
from kicad_mcp import design_check as D, stress as ST, check_voltages as CV
which=sys.argv[1]
def fold(n):
    d=Path('/tmp/pl')/(which+n); shutil.rmtree(d,ignore_errors=True); d.mkdir(parents=True); return d
def dnp(sch,ref):
    t=Path(sch).read_text(); i=t.index(f'"Reference" "{ref}"'); j=t.rfind('(dnp no)',0,i); assert j>0
    Path(sch).write_text(t[:j]+'(dnp yes)'+t[j+8:])
def pr(t,x): print(t,json.dumps(x,default=str)[:1800],flush=True)
if which=='A':
    for n,mid in (('direct',None),('fuse',('Device:Fuse','1A')),('bead',('Device:FerriteBead','600R'))):
        parts={'R1':'100','D1':'Red','J1':V.HEADER2}
        nets={'GND':['D1.1','J1.2'],'LA':['R1.2','D1.2']}
        if mid: parts['F1']=mid; nets['+5V']=['F1.1','J1.1']; nets['VF']=['F1.2','R1.1']
        else: nets['+5V']=['R1.1','J1.1']
        s=V.schematic(fold(n),parts,nets)
        it={'parts':{'D1':{'if_max':'5mA'},'J1':{'i_pin':1}},'loads':{'+5V':0.03}}
        try:
            r=ST.check_stress(s,it)
            pr(n,{k:r.get(k) for k in ('passed','status')}|{'f':[(f['check'],f['part'],f['value'],f['limit'],f['ok']) for f in r['findings']],'dc':r.get('dc_currents',{}).get('checks'),'cur':r.get('dc_currents',{}).get('currents'),'needs':[(x['check'],x['part'],x['why'][:80]) for x in r['needs']]})
        except Exception as e: pr(n,repr(e))
        v=CV.check_voltages(s); pr('  cv',{k:v.get(k) for k in('nets','currents','unknown')})
        try: r=D.check_design(s,{}); pr('  des',[(f['check'],f['value'],f['ok']) for f in r['findings']]+[n for n in r['needs']])
        except Exception as e: pr('  des',repr(e))
        c=D.check_board(s,it); pr('  cb',{'st':(c['passed'],c.get('status')),'stress':{k:v for k,v in c['sections']['stress'].items() if k!='power'},'f':c['failures']})
if which=='A2':
    parts={'U1':('74xGxx:74LVC1G04','74LVC1G04'),'R1':'100','D1':'Red','R2':'10k','J1':V.HEADER2}
    nets={'+3V3':['U1.5','J1.1','R2.1'],'GND':['U1.3','J1.2','D1.1'],'IN':['U1.2','R2.2'],'OUT':['U1.4','R1.1'],'LA':['R1.2','D1.2']}
    s=V.schematic(fold(''),parts,nets)
    it={'parts':{'D1':{'if_max':'5mA'},'J1':{'i_pin':1}},'loads':{'+3V3':0.03}}
    r=ST.check_stress(s,it)
    pr('gpio led',{'p':r.get('status',r['passed']),'f':[(f['check'],f['part'],f['value'],f['limit'],f['ok']) for f in r['findings']],'dc':r.get('dc_currents')})
    v=CV.check_voltages(s); pr('  cv',{k:v.get(k) for k in('nets','currents','unknown')})
if which=='B':
    s=V.schematic(fold('led'),{'R1':'1k','R2':'100','D1':'Red','J1':V.HEADER2},{'+3V3':['R1.1','J1.1','R2.1'],'GND':['J1.2','D1.1'],'LA':['R1.2','R2.2','D1.2']})
    pr('no dnp',D.check_design(s,{}))
    dnp(s,'R2'); pr('R2 dnp',D.check_design(s,{})); v=CV.check_voltages(s); pr('cv',{k:v.get(k) for k in('nets','currents','unknown','violations')})
    # LED not fitted
    s=V.schematic(fold('leddnp'),{'R1':'10','D1':'Red','J1':V.HEADER2},{'+5V':['R1.1','J1.1'],'GND':['J1.2','D1.1'],'LA':['R1.2','D1.2']}); dnp(s,'D1')
    pr('D1 dnp 10R',D.check_design(s,{})); 
    # regulator divider with an unfitted trim resistor
    parts={'U1':('Regulator_Switching:LM2596S-ADJ','LM2596S-ADJ'),'R1':'3k','R2':'1k','R3':'1k','J1':V.HEADER2,'L1':'33u','D2':('Device:D_Schottky','SS54')}
    nets={'+12V':['U1.1','J1.1'],'GND':['U1.3','U1.5','J1.2','R2.2','R3.2','D2.2'],'SW':['U1.2','L1.1','D2.1'],'+5V':['L1.2','R1.1'],'FB':['U1.4','R1.2','R2.1','R3.1']}
    s=V.schematic(fold('reg'),parts,nets)
    pr('reg fitted',D.check_design(s,{})); dnp(s,'R3'); pr('reg R3 dnp',D.check_design(s,{}))
