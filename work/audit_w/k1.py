import sys,os,json,subprocess,time
sys.path[:0]=['/repo','/repo/tests']
import kicad_mcp; from kicad_mcp import board as B, project as PR
from kicad_mcp.project import create_project
from kicad_mcp.batch import pcb_apply
os.makedirs('/tmp/x'); pr=create_project('/tmp/x','t'); b=pr['board']
FP="Resistor_SMD:R_0603_1608Metric"
for i,(x,y) in enumerate(((110,120),(113,130),(140,170))): B.place_footprint(b,FP,f'R{i+1}','1k',x,y)
def t(f,*a,**k):
    try: r=f(*a,**k); return 'OK '+str(r)[:200]
    except BaseException as e: return f'{type(e).__name__}: {e}'[:250]
pos=lambda:[(f['ref'],f['x_mm'],f['y_mm']) for f in B.list_footprints(b)]
print(t(B.distribute_footprints,b,['R1','R1','R1'],'x'))
print(t(B.distribute_footprints,b,('R1','R2','R3'),'y')); print(pos())
print(t(B.distribute_footprints,b,['R1','R1'],'x',start_mm=1,end_mm=2))
print(t(B.arrange_grid,b,[],100,100,5,5,2)); print(t(B.arrange_grid,b,['R1','R2','R3'],100,100,5,5,2)); print(pos())
print('apply grid dup',t(pcb_apply,b,[{'op':'grid','refs':['R1','R1'],'origin_x_mm':1,'origin_y_mm':1,'pitch_x_mm':1,'pitch_y_mm':1,'columns':2}])); 
print('apply dist X',t(pcb_apply,b,[{'op':'distribute_footprints','refs':['R1','R2'],'axis':'X'}])); print(pos())
print('--- gui'); print('exe',t(PR.gui_exe,b))
print('no display',t(PR.open_in_kicad,b))
for d in (':99','nosuch:0',''):
    os.environ['DISPLAY']=d; print('DISPLAY',repr(d),t(PR.open_in_kicad,b))
    if PR._OPENED: time.sleep(12); print('   exit code after 12 s',PR._OPENED[-1].poll())
os.environ['DISPLAY']=':99'
print('missing file',t(PR.open_in_kicad,'/tmp/x/nope.kicad_pcb'))
print('a folder',t(PR.open_in_kicad,'/tmp/x'))
print('upper',t(PR.gui_exe,'A.KICAD_PCB'))
