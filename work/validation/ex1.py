from h import *
import pcbnew,csv,re,math,subprocess
from collections import Counter
from kicad_mcp.fab import fab_package
MM=1000000
V2=lambda x,y: pcbnew.VECTOR2I(round(x*MM),round(y*MM))
FPD='/usr/share/kicad/footprints/'
def mkboard(path,layers=2):
    b=pcbnew.NewBoard(str(path)); b.SetCopperLayerCount(layers)
    for a,c in (((100,50),(150,50)),((150,50),(150,90)),((150,90),(100,90)),((100,90),(100,50))):
        g=pcbnew.PCB_SHAPE(b); g.SetShape(pcbnew.SHAPE_T_SEGMENT); g.SetStart(V2(*a)); g.SetEnd(V2(*c)); g.SetLayer(pcbnew.Edge_Cuts); g.SetWidth(100000); b.Add(g)
    return b
def put(b,lib,name,ref,val,x,y,rot=0,bottom=False,**f):
    fp=pcbnew.FootprintLoad(FPD+lib+'.pretty',name); fp.SetFPID(pcbnew.LIB_ID(lib,name)); fp.SetReference(ref); fp.SetValue(val); b.Add(fp); fp.SetPosition(V2(x,y))
    if bottom: fp.Flip(fp.GetPosition(),pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
    fp.SetOrientationDegrees(rot)
    for k,v in f.items(): fp.SetField(k,v)
    return fp
if __name__=='__main__':
    p=ROOT/'x.kicad_pcb'; b=mkboard(p)
    R,RN='Resistor_SMD','R_0603_1608Metric'
    put(b,R,RN,'R1','10k',110,60,0,LCSC='C1'); put(b,R,RN,'R2','10k',110,65,90,LCSC='C1'); put(b,R,RN,'R3','10k',120,60,30,True,LCSC='C1'); put(b,R,RN,'R4','4k7',120,65,90,True)
    put(b,'Package_TO_SOT_SMD','SOT-23','Q1','AO3400',130,60,45); put(b,'Package_TO_SOT_SMD','SOT-23','Q2','AO3400',130,68,0,True)
    put(b,'LED_SMD','LED_0603_1608Metric','HL1','red',140,60,0); put(b,'Connector_PinHeader_2.54mm','PinHeader_1x04_P2.54mm_Vertical','H1','hdr',140,70,90)
    x=put(b,R,RN,'R9','DNP',145,85); x.SetDNP(True)
    put(b,'Capacitor_SMD','C_0603_1608Metric','C1','100nF',112,75); put(b,'Capacitor_SMD','C_0603_1608Metric','C2','0.1uF',112,80)
    v=pcbnew.PCB_VIA(b); v.SetPosition(V2(105,55)); v.SetWidth(600000); v.SetDrill(300000); b.Add(v)
    t=pcbnew.PCB_TRACK(b); t.SetStart(V2(103,70)); t.SetEnd(V2(108,70)); t.SetWidth(250000); t.SetLayer(pcbnew.F_Cu); b.Add(t)
    pcbnew.SaveBoard(str(p),b)
    r=fab_package(str(p),waive=['all']); J({k:v for k,v in r.items() if k!='gerber_files'}); J(r.get('gerber_files'))
    print(open(r['bom']).read()); print(open(r['cpl']).read())
    subprocess.run(['kicad-cli','pcb','export','pos','--format','csv','--units','mm','-o','/tmp/pos.csv',str(p)],capture_output=True); print(open('/tmp/pos.csv').read())
    d=Path(r['dir'])/'gerbers'
    for f in d.glob('*.drl'): print(f.name,f.read_text()[:700])
    g=next(d.glob('*F_Cu*')).read_text(); print(g[:600]); print(re.findall(r'X\d+Y-?\d+D0[123]',g)[:60])
