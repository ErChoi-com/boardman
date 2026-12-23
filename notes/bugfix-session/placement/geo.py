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
must=['PinHeader_2x05_P1.27mm_Vertical','USB_C_Receptacle_XKB_U262-16XN-4BVC11','USB_C_Receptacle_HRO_TYPE-C-31-M-12','MountingHole_3.2mm_M3','TO-252-2','SOT-23','SOT-223-3_TabPin2','R_0603_1608Metric']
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
txt=sx.fps(pcb)
bad=0;mx=0
left={r for x in res['left_out'] for r in x['refs']}
assert set(rows)|left==set(txt) and not set(rows)&left
for r,row in rows.items():
    w=sx.middle(txt[r],offs.get(r,(0,0)));d=math.dist(w,(float(row['Mid X']),float(row['Mid Y'])));mx=max(mx,d)
    if d>.0005 or row['Layer']!=('Bottom' if txt[r]['bottom'] else 'Top'): bad+=1;print('BAD',r,txt[r]['lib'],txt[r]['at'],w,row)
print('rows',len(rows),'bottom',sum(txt[r]['bottom'] for r in rows),'npth-only/no pads',sum(not[1 for t,_,_ in txt[r]['pads'] if t!='np_thru_hole'] for r in rows),'offsets',len(offs),'max err',mx,'bad',bad)
# library frame vs stored frame for bottom parts
def lib(f):
    l,n=f['lib'].split(':');t=sx.parse(open(FOOTPRINT_DIR/f'{l}.pretty/{n}.kicad_mod').read())
    return [[float(v) for v in sx.get(p,'at')[1:3]] for p in t if isinstance(p,list) and p[0]=='pad']
e=0
for r in rows:
    f=txt[r]
    A=sorted((round(x,3),round(y,3)+0.0) for x,y in lib(f));B=sorted((round(u,3),round(-v if f['bottom'] else v,3)+0.0) for _,(u,v),_ in f['pads'])
    e=max([e]+[max(abs(p[0]-q[0]),abs(p[1]-q[1])) for p,q in zip(A,B)])
    if len(A)!=len(B):print('len',r)
print('library vs stored pad frame (bottom=y mirrored) max diff',e)
# Gerber X2 pads, own export
subprocess.run([str(KICAD_CLI),'pcb','export','gerbers','-o','/tmp/geo/gx','-l','F.Cu,B.Cu','--precision','6',pcb],check=True,capture_output=True)
fl={}
for g in glob.glob('/tmp/geo/gx/*Cu*'):
    ref=None
    for ln in open(g):
        if m:=re.match(r'%TO\.P,([^,]+),([^,*]*)',ln):ref=m[1]
        elif ln.startswith('%TD'):ref=None
        elif ref and (m:=re.match(r'X(-?\d+)Y(-?\d+)D03',ln)):fl.setdefault(ref,[]).append((int(m[1])/1e6,int(m[2])/1e6))
n=0;gm=0;big=[]
for r in rows:
    f=txt[r]; ps=[p for t,p,_ in f['pads'] if t!='np_thru_hole']
    if r not in fl or r in offs: continue
    a=math.radians(f['at'][2]);c,s=math.cos(a),math.sin(a)
    q=[(x*c+y*s,-x*s+y*c) for x,y in fl[r]]
    m=[(min(v)+max(v))/2 for v in zip(*q)]
    X,Y=float(rows[r]['Mid X']),float(rows[r]['Mid Y']);d=math.dist(m,(X*c+Y*s,-X*s+Y*c));n+=1
    if d>.001:big.append((round(d,3),r,f['lib']))
print('gerber flashes compared',n,'over 1um',len(big),sorted(big,reverse=True)[:15])
# angles old vs new
sys.argv=['x'];spec=importlib.util.spec_from_file_location('kicad_mcp.fab_old','/s/aud_fab/old/kicad_mcp/fab.py')
src=open('/s/aud_fab/old/kicad_mcp/fab.py').read().replace('@mcp.tool()','')
open('/w/kicad_mcp/fab_old.py','w').write(src)
from kicad_mcp import fab_old as O
import shutil;Path('/tmp/od').mkdir(exist_ok=True);shutil.copy('/s/aud_fab/old/kicad_mcp/data/jlc_rotations.json','/tmp/od/');O.DATA=Path('/tmp/od')
b=load(pcb)
for prof in('jlcpcb','generic'):
    ro,rn=O._rules(Path(pcb).parent),F._rules(Path(pcb).parent)
    diff=[fp.GetReference() for fp in b.GetFootprints() if O._placement(fp,ro,O.PROFILES[prof])['rotation']!=F._placement(fp,rn,F.PROFILES[prof])['rotation']]
    print(prof,'angle changes',diff)
# all library names: correction old vs new vs upstream
up=[(re.compile(r[0]),int(r[1])) for r in list(csv.reader(open('/s/aud_fab/up/cpl_rotations_db.csv')))[1:]]
def first(rs,n): return next((float(r.get('rotation',0)) for r in rs if r['_re'].search(n)),0.)
names=sorted({Path(f).stem for f in files}); 
print('names',len(names),'old!=new',[n for n in names if first(ro,n)!=first(rn,n)])
du=[]
for n in names:
    u=0
    for p,v in up:
        if p.match(n):u=v
    if (u-first(rn,n))%360:du.append((n,u,first(rn,n)))
print('ours != upstream',len(du),du[:25])
