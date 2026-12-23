import sys,json,re;sys.path[:0]=['/w'];from pathlib import Path
import kicad_mcp;from kicad_mcp import design_check as D,schematic as SC
from kicad_mcp.project import create_project
G=1.27
def go(name,sym,conn):
    p=create_project('/tmp/t_'+name,'b');s=p['schematic'];SC.add_symbol(s,sym,40*G,40*G,ref='Q1',value='X')
    for i in(1,2):
        SC.add_symbol(s,'Device:R',(10+10*i)*G,24*G,ref=f'R{i}',value='10k')
    SC.label_pin(s,'R1.1','IN');SC.label_pin(s,'R1.2','B');SC.label_pin(s,'R2.1','+5V');SC.label_pin(s,'R2.2','OUT')
    for a,n in conn.items(): SC.label_pin(s,'Q1.'+a,n)
    f=getattr(D.check_board,'fn',D.check_board);r=f(p['project'],{},skip=[x for x in D._SECTIONS if x!='analog'])['sections']['analog']
    print('==',name,r['status']);why=r.get('why','');print('  ',why[:620])
    for m in re.findall(r'\{"analog".*?\}\}\}\}',why):
        try: D.load_intent(json.loads(m),s);print('   accepted',m)
        except Exception as e: print('   REFUSED',type(e).__name__,str(e)[:200],'|',m)
def T(*a):
    try: go(*a)
    except Exception as e: print('==',a[0],'ERR',type(e).__name__,str(e)[:250])
T('bjt','Transistor_BJT:MMBT3904',{'1':'B','3':'OUT','2':'GND'})
T('bjt_unconnected','Transistor_BJT:MMBT3904',{'2':'GND'})
T('bjt_c_open','Transistor_BJT:MMBT3904',{'1':'B','2':'GND'})
T('fet','Transistor_FET:2N7002',{'1':'B','3':'OUT','2':'GND'})
T('fet_diode','Transistor_FET:2N7002',{'1':'OUT','3':'OUT','2':'GND'})
T('follower','Transistor_FET:2N7002',{'1':'B','3':'+5V','2':'OUT'})
T('pfet_gate_gnd','Transistor_FET:AO3401A',{'1':'GND','3':'OUT','2':'+5V'})
T('dual','Transistor_FET:2N7002DW',{'1':'GND','2':'B','6':'OUT'})
T('device_q','Device:Q_NPN',{'1':'B'})
T('multi_same','Transistor_FET:BSS138',{'1':'B','2':'GND','3':'OUT'})
