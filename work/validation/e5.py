import sys; sys.argv=['x','none']
from e1 import *
from f1 import BASE,T
def cd(t,s,it={}):
    try: r=check_design(s,it); print('==',t,r['passed']); J([(f['check'],f['part'],f['formula'][:130],f['value'],f['range'],f['ok']) for f in r['findings']],900); J(r['needs'],500)
    except Exception as e: print('==',t,repr(e)[:300])
P=lib('Regulator_Switching:LMR16006YQ')[1]; print([(p['number'],p['name']) for p in P]); n={p['name']:p['number'] for p in P}
fb=n.get('FB') or n.get('VSENSE')
for rt,rb in (('56k','10k'),('52.3k','10k'),('55.0k','9.9k')):
    s=q({'U1':('Regulator_Switching:LMR16006YQ','LMR16006Y'),'R1':rt,'R2':rb},{'+5V':['R1.1'],'FB':['R1.2','R2.1','U1.'+fb],'GND':['R2.2','U1.'+n['GND']]}); cd(f'LMR16006 {rt}/{rb}; true 0.765*(1+..)={.765*(1+float(rt[:-1])/float(rb[:-1])):.3f}',s)
# LDO dropout + heat, crystal, i2c via stress on base handled in f3
s,d=from_net(BASE); it=dict(d.get('intent') or {}); it.update(T.INTENT_ADD); r=check_stress(s,it)
J([(f['check'],f['part'],f['value'],f['limit'],f['formula'][:140]) for f in r['findings'] if f['check'] in('linear_heat','ldo_dropout','reg_current','resistor_power')],3000)
r=check_design(s,it); J([(f['check'],f['part'],f['formula'][:140],f['value'],f['range'],f['ok']) for f in r['findings']],3000)
