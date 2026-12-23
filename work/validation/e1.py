"""tool numbers vs hand-written ngspice netlists (ngspice CLI) and closed forms"""
from quick import *
from h import _n
import subprocess,math
from kicad_mcp.design_check import check_design,worst_case
from kicad_mcp.analog_check import check_analog
from kicad_mcp.stress import check_stress
from kicad_mcp.check_voltages import check_voltages
FP={'R':'Resistor_SMD:R_0603_1608Metric','C':'Capacitor_SMD:C_0603_1608Metric'}
def q(parts,nets,it=None,nc=(),fields={}):
    s=create_project(str(ROOT/f'e{next(_n)}'),'t')['schematic']
    P={}
    for r,v in parts.items():
        if isinstance(v,str): v=({'R':'Device:R','C':'Device:C','L':'Device:L','D':'Device:LED'}[r[0]],v)
        P[r]=(v[0],v[1],v[2] if len(v)>2 else FP.get(r[0],''))
    write(s,P,fields,nets,set(nc)); return s
def ng(body,meas):
    f=ROOT/'x.cir'; f.write_text('t\n'+body+'\n.control\nset ngbehavior=ps\n'+meas+'\n.endc\n.end\n'); r=subprocess.run(['ngspice','-b',str(f)],capture_output=True,text=True,timeout=60).stdout
    return [l for l in r.splitlines() if '=' in l and 'Doing' not in l and 'TEMP' not in l]
import sys
W=sys.argv[1:] 
def on(k): return not W or k in W
if on('wc'):
    # bridge / loaded divider two rails: worst-case, brute force corners by hand
    s=q({'R1':'10k','R2':'22k 5%','R3':'47k','R4':'1k'},{'+5V':['R1.1'],'+3V3':['R3.1'],'MID':['R1.2','R2.1','R3.2','R4.1'],'O':['R4.2'],'GND':['R2.2']} )
    r=worst_case(s,{'rails':{'+5V':{'nom':5,'min':4.75,'max':5.25},'+3V3':{'nom':3.3,'min':3.2,'max':3.4}},'nets':{'MID':[3,4]}})
    import itertools
    f=lambda a,b,c,v,w:(v/a+w/c)/(1/a+1/b+1/c)
    vs=[f(10e3*(1+a),22e3*(1+b),47e3*(1+c),v,w) for a in(-.01,.01) for b in(-.05,.05) for c in(-.01,.01) for v in(4.75,5.25) for w in(3.2,3.4)]
    J(r['nets']); print('hand',f(10e3,22e3,47e3,5,3.3),min(vs),max(vs))
if on('ac'):
    s=q({'R1':'1k','C1':'100n','R2':'10k','C2':'10n','L1':'100u','C3':'10u','R3':'0.5','C4':'1u'},{'IN':['R1.1'],'M':['R1.2','C1.1','R2.1'],'OUT':['R2.2','C2.1'],'+5V':['L1.1','C4.1'],'X':['L1.2','R3.1'],'FILT':['R3.2','C3.1'],'GND':['C1.2','C2.2','C3.2','C4.2']})
    r=check_analog(s,{'tolerance':{'R':'0%','C':'0%','L':'0%'},'analog':{'ac':{'IN':{'in':'IN','out':'OUT','f3db':'1k±90%','gain_db':'0±0.1','atten_db':{'10k':1,'100k':1},'phase_deg':{'1k':[-180,0]}},'LC':{'in':'+5V','out':'FILT','peak_db':50,'f3db':'5k±90%','atten_db':{'100k':1}}},'noise':{'N':{'in':'IN','out':'OUT','band':[1,'100k'],'max_uv':50}}}})
    J([(f['check'],f['item'],f['what'],f['value'],f['unit']) for f in r['findings']]);J(r['needs'])
    b='V1 IN 0 AC 1\nR1 IN M 1k\nC1 M 0 100n\nR2 M OUT 10k\nC2 OUT 0 10n'
    print(ng(b,'ac dec 1000 1 1meg\nmeas ac f3 when vdb(OUT)=-3.0103 fall=1\nmeas ac g find vdb(OUT) at=1\nmeas ac a1 find vdb(OUT) at=10k\nmeas ac a2 find vdb(OUT) at=100k\nmeas ac p find vp(OUT) at=1k\nnoise v(OUT) V1 dec 200 1 100k\nsetplot noise2\nprint onoise_total'))
    b='V1 A 0 AC 1\nL1 A X 100u\nR3 X F 0.5\nC3 F 0 10u'
    print(ng(b,'ac dec 1000 10 1meg\nmeas ac pk max vdb(F)\nmeas ac f3 when vdb(F)=-3.0103 fall=1\nmeas ac a find vdb(F) at=100k'))
if on('led'):
    s=q({'R1':'330','D1':('Device:LED','red'),'R2':'150','D2':('Device:LED','blue'),'R3':'1k 10%','D3':('Device:LED','green')},{'+3V3':['R1.1'],'A':['R1.2','D1.2'],'GND':['D1.1','R2.2','D3.1'],'+5V':['D2.2','R3.1'],'K':['D2.1','R2.1'],'B':['R3.2','D3.2']})
    r=check_design(s,{}); J([(f['part'],f['formula'],f['value'],f['range'],f['ok']) for f in r['findings']]); J(r['needs'])
    print('hand',(3.3-2)/330*1e3,(5-3)/150*1e3,(5-2.2)/1e3*1e3)
    J(check_voltages(s)['nets']); print(ng('V1 A 0 3.3\nR1 A B 330\nD1 B 0 m\n.model m D(IS=1e-19 N=2 RS=5)','op\nprint v(b)'))
if on('reg'):
    for v,vr in (('LMR16020',.75),('LMR16006',.765),('LM317',1.25)):
        pass
