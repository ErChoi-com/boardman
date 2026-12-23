import sys,re,math,csv,subprocess,glob;sys.path[:0]=['/w','/s/aud_fab']
import pcbnew,kicad_mcp,sx;from pathlib import Path
from kicad_mcp import fab as F
from kicad_mcp.app import load,save,forget,KICAD_CLI,FOOTPRINT_DIR,load_footprint
from kicad_mcp.routing import _fill
from kicad_mcp.project import create_project
from kicad_mcp.board import set_board_outline
fp_=getattr(F.fab_package,'fn',F.fab_package);V=pcbnew.VECTOR2I_MM
pcb=create_project('/tmp/m/m','m')['board'];set_board_outline(pcb,0,0,300,300);b=load(pcb)
H='Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12';X='Connector_USB:USB_C_Receptacle_XKB_U262-16XN-4BVC11'
def put(l,r,x,y,a=0,bot=0,flip=pcbnew.FLIP_DIRECTION_TOP_BOTTOM,**f):
    fp=load_footprint(l);fp.SetReference(r);b.Add(fp);fp.SetPosition(V(x,y))
    if bot:fp.Flip(fp.GetPosition(),flip)
    fp.SetOrientationDegrees(a)
    for k,v in f.items():fp.SetField(k.replace('_',' '),v)
    return fp
put(H,'J1',20,20,JLC_Position_Offset='0, 0.5');put(X,'J2',50,20,JLC_Rotation_Offset='0');put(X,'J3',80,20);put(H,'J4',110,20)
put('Resistor_SMD:R_0603_1608Metric','R1',140,20,JLC_Position_Offset='1.5mm, 2mm');put('Resistor_SMD:R_0603_1608Metric','R2',160,20,JLC_Rotation_Offset='90deg')
put('Resistor_SMD:R_0603_1608Metric','R3',180,20,JLC_Position_Offset='1;0')
put('Package_TO_SOT_SMD:TO-252-2','Q1',200,20)
i=0
for a in range(0,360,15):
    for fl in(None,pcbnew.FLIP_DIRECTION_TOP_BOTTOM,pcbnew.FLIP_DIRECTION_LEFT_RIGHT):
        put(X if i%2 else H,f'K{i}',15+20*(i%14),60+20*(i//14),a,fl is not None,fl or 0);i+=1
save(b,pcb);r=fp_(pcb,waive=['all'])
sheet=open(Path(r['dir'])/'PLACEMENT.txt').read()
for l in sheet.splitlines():
    if re.match(r'(J\d|R\d|Q1) ',l):print(l[:330])
t=sx.fps(pcb);names=("right","top right","top","top left","left","bottom left","bottom","bottom right");bad=0;n=0
for l in sheet.splitlines():
    m=re.match(r'(K\d+) .*opening must face the ([a-z ]+) of',l)
    if not m:continue
    f=t[m[1]];n+=1;a=math.radians(f['at'][2]);dx,dy=0,(-1 if f['bottom'] else 1)
    ux,uy=dx*math.cos(a)+dy*math.sin(a),-(-dx*math.sin(a)+dy*math.cos(a))
    d=[abs((math.degrees(math.atan2(uy,ux))-45*k+180)%360-180) for k in range(8)]
    if d[names.index(m[2])]>22.6:bad+=1;print('BAD',l,f['at'])
print('faces checked',n,'bad',bad)
for l in(H,X):
    s=open(str(FOOTPRINT_DIR)+'/'+l.replace(':','.pretty/')+'.kicad_mod').read()
    p=sx.parse(s);ys={x[1]:sx.get(x,'at')[1:3] for x in p if isinstance(x,list) and x[0]=='pad'}
    print(l,'A5',ys.get('A5'),'shell',[sx.get(x,'at')[1:3] for x in p if isinstance(x,list) and x[0]=='pad' and x[1] in('SH','S1')],'texts',[(x[2],sx.get(x,'at')) for x in p if isinstance(x,list) and x[0]=='fp_text'],'fab y',sorted({float(sx.get(x,k)[2]) for x in p if isinstance(x,list) and x[0]=='fp_line' and sx.get(x,'layer')[1]=='F.Fab' for k in('start','end')}))
# mask + footprint zone in gerbers
pcb=create_project('/tmp/m/q','q')['board'];set_board_outline(pcb,0,0,50,50);b=load(pcb)
def Z(par,lay,x0,y0,x1,y1,net=None):
    z=pcbnew.ZONE(par);z.SetLayer(lay);o=z.Outline();o.NewOutline()
    for x,y in((x0,y0),(x1,y0),(x1,y1),(x0,y1)):o.Append(V(x,y))
    if net:z.SetNet(net)
    par.Add(z);return z
N=pcbnew.NETINFO_ITEM(b,'GND');b.Add(N)
f=put('Resistor_SMD:R_0603_1608Metric','R1',10,10);Z(f,pcbnew.F_Cu,20,20,24,24,N);Z(b,pcbnew.F_Mask,30,30,34,34);Z(b,pcbnew.B_Cu,1,1,49,49,N)
save(b,pcb)
def g(tag):
    subprocess.run([str(KICAD_CLI),'pcb','export','gerbers','-o','/tmp/gg','-l','F.Cu,B.Cu,F.Mask',pcb],capture_output=True)
    print(tag,{Path(x).name:open(x).read().count('G36') for x in sorted(glob.glob('/tmp/gg/*.g*')) if 'job' not in x},'stale:',F._outdated_zones(pcb))
g('regions in gerbers, never filled');_fill(pcb);forget(pcb);g('after fill_zones')
subprocess.run([str(KICAD_CLI),'pcb','drc','--refill-zones','--save-board','-o','/tmp/x',pcb],capture_output=True);forget(pcb);g('after kicad-cli refill')
import shutil
shutil.copytree('/usr/share/kicad/demos/complex_hierarchy','/tmp/ch');q='/tmp/ch/complex_hierarchy.kicad_pcb'
u=lambda:{z.m_Uuid.AsString() for z in pcbnew.LoadBoard(q).Zones() if z.IsTeardropArea()}
a,b_=u(),u();print('teardrop uuids: two loads of one file equal',a==b_,len(a));txt=open(q).read();print('uuids present in the file text',sum(x in txt for x in a))
_fill(q);c=u();print('after _fill: teardrops',len(c),'uuids kept',len(a&c))
exec(open('/s/aud_fab/zones.py').read().split("p=make('a')")[0])
p=make('a');_fill(p);t=Path(p).read_text()
u=re.findall(r'\(zone\n(?:(?!\n\t\)).)*?\(uuid "([^"]+)"\)',t,flags=re.S)
for x in u[1:]:t=t.replace(x,u[0])
Path(p).write_text(t);forget(p);print('zones',len(load(p).Zones()),'distinct uuids after load',len({z.m_Uuid.AsString() for z in load(p).Zones()}))
chk('same uuid, fresh',p)
def far(b):
    for f in b.GetFootprints(): f.Move(V(0,-10))
q=edit(p,far,'dup2');chk('same uuid, parts moved 10 mm (must be refused)',q)
print('--- middles (x right,y down, from the footprint origin): ours | copper extent | F.Fab body')
W2=Path('/tmp/zz')
for l in('Package_TO_SOT_SMD:SOT-89-3','Package_TO_SOT_SMD:SOT-89-5','Package_TO_SOT_SMD:SOT-223-3_TabPin2','Package_TO_SOT_SMD:TO-252-2','Package_TO_SOT_SMD:TO-263-2','Diode_SMD:D_Powermite3','Diode_SMD:D_PowerDI-5','Package_TO_SOT_SMD:PowerPAK_SO-8_Single','Connector_USB:USB_C_Receptacle_G-Switch_GT-USB-7025','Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal',H,X):
    try: f=load_footprint(l)
    except Exception as e: print(l,e);continue
    def ctr(bs):
        bb=None
        for x in bs:
            if bb is None:bb=pcbnew.BOX2I(x.GetPosition(),x.GetSize())
            else:bb.Merge(x)
        return bb and (round(bb.GetCenter().x/1e6,2),round(bb.GetCenter().y/1e6,2))
    cu=ctr([p.GetBoundingBox() for p in f.Pads() if p.IsOnCopperLayer() and p.GetAttribute()!=pcbnew.PAD_ATTRIB_NPTH])
    fab=ctr([g.GetBoundingBox() for g in f.GraphicalItems() if g.GetLayer()==pcbnew.F_Fab and g.GetClass()=='PCB_SHAPE'])
    print(l,tuple(round(v,2) for v in F._pads_center(f)),'|',cu,'|',fab)
e=0;import glob as G
b=pcbnew.LoadBoard('/tmp/m/m/m.kicad_pcb')
