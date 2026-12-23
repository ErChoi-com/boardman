import sys,random,math,csv,subprocess,glob,re,json
sys.path.insert(0,'/w'); sys.path.insert(0,'/s/aud_fab')
import pcbnew, kicad_mcp
from pathlib import Path
from kicad_mcp import fab as F
from kicad_mcp.app import FOOTPRINT_DIR, KICAD_CLI, load, save
from kicad_mcp.project import create_project
from kicad_mcp.board import set_board_outline
import sx, importlib.util
random.seed(int(sys.argv[1]));N=int(sys.argv[2])
W=Path('/tmp/geo');W.mkdir(exist_ok=True)
pcb=create_project(str(W/'g'),'g')['board'];set_board_outline(pcb,0,0,900,900)
b=load(pcb)
files=glob.glob(str(FOOTPRINT_DIR)+'/*.pretty/*.kicad_mod')
must=['PinHeader_2x05_P1.27mm_Vertical','USB_C_Receptacle_XKB_U262-16XN-4BVC11','USB_C_Receptacle_HRO_TYPE-C-31-M-12','MountingHole_3.2mm_M3','TO-252-2','SOT-23','SOT-89-3','D_Powermite3','D_PowerDI-5','TO-50-3_LongPad-NoHole_Housing','Texas_NDY0011A','SOT-89-3_Handsoldering','SOT-223-3_TabPin2','R_0603_1608Metric']
pick=[f for f in files for m in must if Path(f).stem==m]*3+random.sample(files,N)
offs={}
for i,f in enumerate(pick):
    p=Path(f);fp=pcbnew.FootprintLoad(str(p.parent),p.stem)
    if fp is None:continue
    fp.SetFPID(pcbnew.LIB_ID(p.parent.stem,p.stem))
    r=f'X{i}';fp.SetReference(r);b.Add(fp)
    fp.SetPosition(pcbnew.VECTOR2I_MM(20+45*(i%19)+random.random(),20+45*(i//19%19)+random.random()))
    if random.random()<.5: fp.Flip(fp.GetPosition(),random.choice([pcbnew.FLIP_DIRECTION_TOP_BOTTOM,pcbnew.FLIP_DIRECTION_LEFT_RIGHT]))
    fp.SetOrientationDegrees(random.choice([0,90,180,270,-90,30,45,12.34,-137.7,359.9,random.uniform(-180,180)]))
    fp.SetAttributes(fp.GetAttributes()&~(pcbnew.FP_EXCLUDE_FROM_BOM|pcbnew.FP_EXCLUDE_FROM_POS_FILES|pcbnew.FP_BOARD_ONLY))
    if random.random()<.4:
        o=(round(random.uniform(-3,3),3),round(random.uniform(-3,3),3));offs[r]=o;fp.SetField('JLC Position Offset',f'{o[0]}, {o[1]}')
    if random.random()<.1: fp.SetField('JLC Rotation Offset','-37.5')
save(b,pcb)
res=F.fab_package.fn(pcb,waive=['all']) if hasattr(F.fab_package,'fn') else F.fab_package(pcb,waive=['all'])
assert res['ok'],res
rows={r['Designator']:r for r in csv.DictReader(open(res['cpl']))}
txt=sx.fps(pcb);rawp=sx.rawpads(pcb);nc=0;big=[]
bad=0;mx=0
left={r for x in res['left_out'] for r in x['refs']}
assert set(rows)|left==set(txt) and not set(rows)&left
for r,row in rows.items():
    wx=sx.copper_middle(txt[r],rawp[r],offs.get(r,(0,0)));nc+=wx[2];w=wx[:2];d=math.dist(w,(float(row['Mid X']),float(row['Mid Y'])));mx=max(mx,d)
    if d>.0005 or row['Layer']!=('Bottom' if txt[r]['bottom'] else 'Top'): bad+=1;big.append((round(d,4),txt[r]['lib'],round(txt[r]['at'][2],1),wx[2]))
print('rows',len(rows),'bottom',sum(txt[r]['bottom'] for r in rows),'npth-only/no pads',sum(not[1 for t,_,_ in txt[r]['pads'] if t!='np_thru_hole'] for r in rows),'offsets',len(offs),'max err',mx,'bad',bad)

print('with custom pads',nc,'over 0.5 um',len(big),sorted(big,reverse=True)[:12])
