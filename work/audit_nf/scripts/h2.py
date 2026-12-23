import sys,json,tempfile
sys.path[:0]=['/a/wt9','/a/wt9/tests']
from pathlib import Path
import test_check_board as T
from kicad_mcp import schematic as SC, hierarchy as HI
from kicad_mcp.design_check import check_board
G=2.54; W=Path(tempfile.mkdtemp())
only=[s for s in T.SECTIONS if s!='erc']
def show(n,p):
    r=check_board(p['project'],T.INTENT,skip=only)['sections']['erc']
    print('##',n,'| passed',r['passed'],'\n   F',[f[:260] for f in r['failures']],'\n   W',[w[:420] for w in r['warnings'] if 'link_issues' not in w and 'symbol_issues' not in w],flush=True)
def case(n,f):
    p=T._clean(W)
    try: f(p); show(n,p)
    except Exception as e: print('##',n,'EXC',type(e).__name__,str(e)[:300],flush=True)
    return p
S_=lambda p:p['schematic']
case('clean',lambda p:None)
case('power +5V plus local label VIN',lambda p:SC.label_pin(S_(p),'R1.1','VIN'))
case('power +5V plus label +5V',lambda p:SC.label_pin(S_(p),'R1.1','+5V'))
case('GND plus AGND power symbols',lambda p:SC.connect_power(S_(p),'R2.2','AGND') if 0 else SC.connect_power(S_(p),'D1.1','GNDA'))
case('global and local same name',lambda p:SC.label_pin(S_(p),'R1.2','MID',kind='global'))
case('global and local, other name',lambda p:SC.label_pin(S_(p),'R1.2','ADC_IN',kind='global'))
def sheet(p,pinname,inside,parent,power=None):
    s=S_(p); HI.add_sheet(s,'sub',150,150); 
    c=next(Path(s).parent.glob('sub*.kicad_sch'),None) or [q for q in Path(s).parent.glob('*.kicad_sch') if q!=Path(s)][0]
    c=str(c)
    SC.add_symbol(c,'Device:R',24*G,24*G,ref='R20',value='10k',footprint=T._RFP); SC.add_symbol(c,'Device:R',40*G,24*G,ref='R21',value='10k',footprint=T._RFP)
    SC.label_pin(c,'R20.1',pinname,kind='hierarchical')
    if inside: SC.label_pin(c,'R20.1',inside); SC.label_pin(c,'R21.1',inside)
    else: SC.connect_pins(c,'R20.1','R21.1')
    if power: SC.connect_power(c,'R20.1',power)
    SC.connect_power(c,'R20.2','GND'); SC.connect_power(c,'R21.2','GND')
    HI.add_sheet_pin(s,'sub',pinname); 
    xy=HI.sheet_pin_xy(s,'sub.'+pinname) or {}
    print('   sheet pin',xy)
    SC.label_pin(s,'sub.'+pinname,parent)
case('sheet pin SIG, parent net MID',lambda p:sheet(p,'SIG',None,'MID'))
case('sheet pin SIG, parent MID, child local label ADC0',lambda p:sheet(p,'SIG','ADC0','MID'))
case('sheet pin VCC, child +5V power symbol, parent label VIN',lambda p:sheet(p,'VCC',None,'VIN',power='+5V'))
def psheet(p):
    sheet(p,'VCC',None,'+5V')
case('sheet pin VCC, parent label +5V',psheet)
def nt(p):
    s=S_(p); SC.add_symbol(s,'Device:NetTie_2',60*G,24*G,ref='NT1',value='NetTie_2',footprint='NetTie:NetTie-2_SMD_Pad0.5mm')
    SC.connect_power(s,'NT1.1','GND'); SC.connect_power(s,'NT1.2','GNDA'); SC.add_power_flag(s,'NT1.2')
case('net tie GND GNDA',nt)
case('two hierarchical on one net',lambda p:(sheet(p,'SIG',None,'MID'),SC.label_pin(str([q for q in Path(S_(p)).parent.glob('*.kicad_sch') if q!=Path(S_(p))][0]),'R20.1','SIG2',kind='hierarchical')))
case('two globals',lambda p:(SC.label_pin(S_(p),'R3.2','GA',kind='global'),SC.label_pin(S_(p),'R3.2','GB',kind='global')))
print('END')
