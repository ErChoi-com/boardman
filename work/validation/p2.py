import sys; sys.path[:0]=['/repo','/repo/tests','/v']; sys.argv=['x']
from h import *
import time,shutil,pcbnew,traceback,_validation as T
import p1
from p1 import kdrc,V2,MM
from kicad_mcp.design_check import check_board
from kicad_mcp.fab import fab_package
from kicad_mcp.sync import sync_pcb_from_schematic
def good(d):
    H=T.HEADER2
    sch=T.schematic(d,{'J1':H,'J2':H,'R1':'10k','R2':'1k','C1':'100n','C2':'100n'},{'+3V3':['J1.1','R1.1','C1.1','C2.1'],'GND':['J1.2','J2.2','C1.2','C2.2','R2.2'],'SIG':['J2.1','R1.2','R2.1']})
    SC=T.SC; SC.add_power_flag(sch,'J1.1'); SC.add_power_flag(sch,'J1.2')
    (Path(sch).parent/'intent.json').write_text(json.dumps({'rails':{'+3V3':3.3},'loads':{'+3V3':0.01},'copper':{'feeds':{'+3V3':'J1','GND':'J1'}}}))
    p=Path(sch).with_suffix('.kicad_pcb'); sync_pcb_from_schematic(sch,str(p)); b=pcbnew.LoadBoard(str(p)); T.outline(b,100,50,130,70)
    for r,x,y,a in (('J1',104,58,0),('J2',126,58,0),('R1',115,58,0),('R2',115,62,0),('C1',109,56,0),('C2',109,64,0)):
        f=b.FindFootprintByReference(r); f.SetPosition(T.xy(x,y)); f.SetOrientationDegrees(a)
        f.Reference().SetPosition(T.xy(x,y-(2.4 if r[0]=='J' else 1.5))); f.Value().SetVisible(False)
    pos=lambda r,n:(lambda q:(q.x/MM,q.y/MM))(b.FindFootprintByReference(r).FindPadByNumber(n).GetPosition())
    F=pcbnew.F_Cu
    def run(net,*pts,w=.3):
        for a,c in zip(pts,pts[1:]): T.track(b,net,F,a,c,w)
    j=pos('J1','1'); c1=pos('C1','1'); r1=pos('R1','1'); c2=pos('C2','1')
    run('+3V3',j,(106,58),(106,56),c1); run('+3V3',(106,58),r1); run('+3V3',(106,58),(106,64),c2)
    j2=pos('J2','1'); run('SIG',pos('R1','2'),j2); run('SIG',pos('R2','1'),(pos('R2','1')[0],60),(120,60),(120,58))
    for r,n in (('C1','2'),('C2','2'),('R2','2')):
        q=pos(r,n); e=(q[0]+1.2,q[1]); run('GND',q,e); T.via(b,'GND',e)
    z=pcbnew.ZONE(b); z.SetLayer(pcbnew.B_Cu); z.SetNet(b.FindNet('GND')); o=z.Outline(); o.NewOutline()
    for q in ((100.6,50.6),(129.4,50.6),(129.4,69.4),(100.6,69.4)): o.Append(T.xy(*q))
    b.Add(z); pcbnew.ZONE_FILLER(b).Fill(b.Zones()); pcbnew.SaveBoard(str(p),b); return Path(sch).parent
def gndpin(b):
    f=b.FindFootprintByReference('C2')
    for t in [t for t in b.GetTracks() if t.GetNetname()=='GND' and abs(t.GetStart().y-V2(0,64).y)<10]: b.Delete(t)
def staletrack(b): T.track(b,'SIG',pcbnew.B_Cu,(126,58),(112,58),.3)
def movedpart(b): b.FindFootprintByReference('J2').SetPosition(T.xy(131.5,58))
def reversedconn(b): b.FindFootprintByReference('J1').SetOrientationDegrees(180)
def mount(b):
    v=pcbnew.PCB_VIA(b); v.SetPosition(T.xy(109+.775,56)); v.SetWidth(600000); v.SetDrill(300000); v.SetNet(b.FindNet('GND')); b.Add(v)
M={**{k:p1.M[k] for k in 'none unroute silk edge narrow nozone unfilled missing extra openoutline smallvia tinysilk wrongval wrongfp flip offboard overlap'.split()},'gndpin':gndpin,'staletrack':staletrack,'movedpart':movedpart,'reversedconn':reversedconn,'via_in_pad':mount}
def swap(b):
    f=b.FindFootprintByReference('R2'); a,c=f.FindPadByNumber('1'),f.FindPadByNumber('2'); x,y=a.GetNet(),c.GetNet(); a.SetNet(y); c.SetNet(x)
M['swapnets']=swap
def one(n,src):
    d=ROOT/('b_'+n); shutil.copytree(src,d); p=next(d.glob('*.kicad_pcb')); b=pcbnew.LoadBoard(str(p)); M[n](b); pcbnew.SaveBoard(str(p),b)
    c=check_board(str(d),skip=['erc','voltages','design','worst_case','stress','signals','analog','drawing']); g=fab_package(str(p))
    return {'f':c['failures'],'w':[w for s in c['sections'].values() for w in s['warnings']],'fab':[x['code']+': '+x['why'] for x in g.get('blocked_by',[])] or ['OK'],'kd':kdrc(p)}
if __name__=='__main__':
    src=good(ROOT/'src'); base=one('none',src); J(base,3000)
    for n in M:
        if n=='none': continue
        try: r=one(n,src)
        except Exception: print('=====',n,traceback.format_exc()[-500:],flush=True); continue
        print('=====',n)
        for k in 'fw':
            for x in r[k]:
                if x not in base[k]: print('  +'+k,x[:200])
        print('  fab',[x[:160] for x in r['fab']])
        for k in r['kd']:
            dd={a:v for a,v in r['kd'][k].items() if base['kd'][k].get(a)!=v}
            if dd: print('  kicad',k,dd)
        sys.stdout.flush()
