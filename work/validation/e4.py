import sys; sys.argv=['x','none']
from e1 import *
from kicad_mcp.design_check import check_board
def cd(t,s,it={}):
    try: r=check_design(s,it); print('==',t,r['passed']); J([(f['part'],f['formula'][:110],f['value'],f['range'],f['ok']) for f in r['findings']],900); J(r['needs'],500)
    except Exception as e: print('==',t,repr(e)[:300])
s=q({'R1':'330','D1':('Device:LED','red')},{'+3V3':['R1.1'],'A':['R1.2','D1.1'],'GND':['D1.2']}); cd('LED reversed',s); r=check_voltages(s); J([r['passed'],r['nets'],r['warnings']])
s=q({'D1':('Device:LED','red'),'R1':'1k'},{'+3V3':['D1.2','R1.1'],'GND':['D1.1','R1.2']}); cd('LED across rail, no resistor',s); r=check_voltages(s); J([r['passed'],r['nets'],r['warnings']])
r=check_stress(s,{}); J([r['passed'],r.get('failures'),r['needs'] if 'needs' in r else r.keys()],700)
# buck vref LMR16020: TI 0.75 V
import kicad_mcp.design_check as DC
s=q({'U1':('Regulator_Switching:LMR16020PDDA','LMR16020'),'R1':'56k','R2':'10k','R3':'52.3k','R4':'10k'},{'+5V':['R1.1'],'FB':['R1.2','R2.1','U1.5'],'GND':['R2.2','U1.7'],'X':['R3.1','R4.1'],'Y':['R3.2','R4.2']}) if 0 else None
from kicad_mcp.library import search_symbols
print(str(search_symbols('LMR16020'))[:600])
