from raw import *
from kicad_mcp.simulate import simulate
from kicad_mcp.schematic import set_symbol_field
import math
# RLC series: V-R-L-out-C
s=raw({'V1':('V','0'),'R1':('R','10'),'L1':('L','10u'),'C1':('C','100n')},{'IN':['V1.1','R1.1'],'A':['R1.2','L1.1'],'OUT':['L1.2','C1.1'],'GND':['V1.2','C1.2']})
import re
t=open(s).read(); print(re.findall(r'\(property "Sim[^\n]*',t)[:20])
set_symbol_field(s,'V1','Sim.Params','dc=0 ampl=1 f=1k ac=1')
r=simulate(s,'ac',{'variation':'dec','points':200,'fstart':'1k','fstop':'10meg'},['OUT'],2000)
print('\n'.join(r['netlist']))
x=r['x']['values'];y=r['vectors']['OUT'];ph=r['phase_deg']['OUT']
w0=1/math.sqrt(10e-6*100e-9)
def H(f): w=2*math.pi*f; return 1/complex(1-w*w*1e-12,w*10*100e-9)
import cmath
print('max err dB',max(abs(b-20*math.log10(abs(H(a)))) for a,b in zip(x,y)),'max phase err',max(abs(b-math.degrees(cmath.phase(H(a)))) for a,b in zip(x,ph)))
pk=max(y);print('peak',pk,x[y.index(pk)])
for v in ['100 nF','100nF','0.1µF','0.1uF']:
    s=raw({'V1':('VDC','1'),'R1':('R','1M'),'R2':('R','1 M'),'C1':('C',v)},{'IN':['V1.1','R1.1'],'OUT':['R1.2','C1.1','R2.1'],'GND':['V1.2','C1.2','R2.2']})
    try: r=simulate(s,'op'); print(repr(v),[l for l in r['netlist'] if l[:1] in 'RC'],r['nodes'])
    except Exception as e: print(repr(v),'EXC',str(e)[:400])
